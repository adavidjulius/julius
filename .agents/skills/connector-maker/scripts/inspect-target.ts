import * as crypto from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { execFileSync } from "node:child_process";

type ConnectorKindGuess = "provider" | "mcp" | "bundle" | "skill";
type ConnectorRuntime = "none" | "node" | "python" | "binary";

interface ParsedGitHubTarget {
  cloneUrl: string;
  repoUrl: string;
  slug: string;
  branch: string | null;
  subpath: string | null;
}

const SKIP_DIRS = new Set([
  ".git",
  "node_modules",
  ".venv",
  "venv",
  "__pycache__",
  "dist",
  "build",
  "target",
  ".next",
  ".pytest_cache",
]);

const CODE_EXTENSIONS = new Set([
  ".ts",
  ".tsx",
  ".js",
  ".mjs",
  ".cjs",
  ".py",
  ".go",
  ".rs",
  ".sh",
]);

function sanitizeSlug(raw: string): string {
  let clean = raw
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "-")
    .replace(/^[-_]+|[-_]+$/g, "");
  if (clean.length < 2) {
    clean = `${clean || "conn"}-tool`;
  }
  return clean.slice(0, 48);
}

function expandHome(inputPath: string): string {
  if (inputPath === "~") return os.homedir();
  if (inputPath.startsWith("~/") || inputPath.startsWith("~\\")) {
    return path.join(os.homedir(), inputPath.slice(2));
  }
  return inputPath;
}

function parseGitHubUrl(raw: string): ParsedGitHubTarget | null {
  const match = raw.match(
    /^https?:\/\/(?:www\.)?github\.com\/([^/\s]+)\/([^/\s?#]+)(?:\/(?:tree|blob)\/([^/\s]+)(?:\/([^\s?#]+))?)?(?:[/?#].*)?$/i,
  );
  if (!match) return null;
  const owner = match[1];
  const repo = match[2].replace(/\.git$/i, "");
  const rawBranch = match[3] ? decodeURIComponent(match[3]) : null;
  const branch =
    rawBranch && !rawBranch.startsWith("-") && /^[A-Za-z0-9._/-]+$/.test(rawBranch)
      ? rawBranch
      : null;
  const subpath = match[4] ? decodeURIComponent(match[4]).replace(/\/+$/, "") : null;
  const repoUrl = `https://github.com/${owner}/${repo}`;
  return {
    cloneUrl: `${repoUrl}.git`,
    repoUrl,
    slug: sanitizeSlug(repo),
    branch,
    subpath,
  };
}

function readSafe(filePath: string, maxChars = 16000): string {
  try {
    if (!fs.existsSync(filePath) || !fs.statSync(filePath).isFile()) return "";
    return fs.readFileSync(filePath, "utf8").slice(0, maxChars);
  } catch {
    return "";
  }
}

function parseJsonSafe(raw: string): Record<string, unknown> | null {
  if (!raw.trim()) return null;
  try {
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

function collectSourceFiles(
  rootDir: string,
  maxDepth = 4,
  maxFiles = 120,
): string[] {
  const collected: string[] = [];
  const priorityDirs = new Set(["src", "server", "app", "lib", "api", "routes", "handlers", "bin"]);
  const lowPriorityDirs = new Set(["public", "docs", "test", "tests", "examples", "fixtures", "assets", "scripts"]);

  const queue: Array<{ dir: string; depth: number }> = [{ dir: rootDir, depth: 0 }];
  while (queue.length > 0 && collected.length < maxFiles) {
    const item = queue.shift()!;
    if (item.depth > maxDepth) continue;
    let entries: fs.Dirent[];
    try {
      entries = fs.readdirSync(item.dir, { withFileTypes: true });
    } catch {
      continue;
    }

    const dirs: string[] = [];
    entries.sort((a, b) => a.name.localeCompare(b.name));
    for (const entry of entries) {
      if (collected.length >= maxFiles) break;
      if (SKIP_DIRS.has(entry.name)) continue;
      const fullPath = path.join(item.dir, entry.name);
      if (entry.isFile() && entry.name === ".env.example") {
        collected.push(fullPath);
        continue;
      }
      if (entry.name.startsWith(".")) continue;
      if (entry.isDirectory()) {
        dirs.push(entry.name);
      } else if (entry.isFile()) {
        const ext = path.extname(entry.name).toLowerCase();
        if (CODE_EXTENSIONS.has(ext) || entry.name === "Dockerfile") {
          collected.push(fullPath);
        }
      }
    }

    dirs.sort((a, b) => {
      const pa = priorityDirs.has(a) ? 0 : lowPriorityDirs.has(a) ? 2 : 1;
      const pb = priorityDirs.has(b) ? 0 : lowPriorityDirs.has(b) ? 2 : 1;
      return pa !== pb ? pa - pb : a.localeCompare(b);
    });
    for (const d of dirs) {
      queue.push({ dir: path.join(item.dir, d), depth: item.depth + 1 });
    }
  }

  return collected;
}

function extractEnvVars(text: string): string[] {
  const matches =
    text.match(
      /\b[A-Z][A-Z0-9_]{2,38}(?:KEY|TOKEN|SECRET|URL|URI|PORT|HOST|BASE_URL|ENDPOINT|MODEL|API_KEY)\b/g,
    ) ?? [];
  const ignored = new Set(["NODE_ENV", "HTTP_URL", "BASE_URL"]);
  const out: string[] = [];
  for (const m of matches) {
    if (!ignored.has(m) && !out.includes(m)) out.push(m);
    if (out.length >= 20) break;
  }
  return out;
}

function extractCliFlags(text: string): string[] {
  const matches = text.match(/(?:^|[\s'"`(])(--[a-zA-Z][a-zA-Z0-9_-]{1,32}|-[a-zA-Z]\b)/gm) ?? [];
  const unique = new Set<string>();
  for (const m of matches) {
    const cleaned = m.trim().replace(/^['"`(]+/, "");
    if (cleaned && cleaned !== "--" && !cleaned.startsWith("---")) {
      unique.add(cleaned);
    }
    if (unique.size >= 25) break;
  }
  return Array.from(unique);
}

function extractReadmeDescription(readme: string): string | null {
  if (!readme) return null;
  const lines = readme.split(/\r?\n/);
  for (const rawLine of lines) {
    const line = rawLine.trim();
    if (
      !line ||
      line.startsWith("#") ||
      line.startsWith("![") ||
      line.startsWith("[![") ||
      line.startsWith("<") ||
      line.startsWith("```") ||
      line.startsWith(">") ||
      line.length < 20
    ) {
      continue;
    }
    return line.replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").slice(0, 220);
  }
  return null;
}

function extractWarnings(readme: string): string[] {
  if (!readme) return [];
  const seen = new Set<string>();
  const out: string[] = [];
  for (const rawLine of readme.split(/\r?\n/)) {
    const line = rawLine
      .trim()
      .replace(/^[-*>\s#]+/, "")
      .replace(/\*\*/g, "")
      .trim();
    if (!line || line.length < 12) continue;
    if (
      /(warning|disclaimer|terms of service|\btos\b|risk|ban\b|suspend|unofficial|use at your own risk|rate limit|violation)/i.test(
        line,
      )
    ) {
      const clipped = line.slice(0, 240);
      if (!seen.has(clipped)) {
        seen.add(clipped);
        out.push(clipped);
      }
      if (out.length >= 10) break;
    }
  }
  return out;
}

function detectLanguage(
  singleFile: string | null,
  pkg: Record<string, unknown> | null,
  hasPyproject: boolean,
  hasRequirements: boolean,
  hasCargo: boolean,
  hasGoMod: boolean,
  sourceFiles: string[],
  singleContent: string,
): { runtime: ConnectorRuntime; language: string } {
  if (singleFile) {
    const ext = path.extname(singleFile).toLowerCase();
    const firstLine = singleContent.split(/\r?\n/, 1)[0] ?? "";
    if (ext === ".ts" || ext === ".tsx") return { runtime: "node", language: "typescript" };
    if (ext === ".js" || ext === ".mjs" || ext === ".cjs") return { runtime: "node", language: "javascript" };
    if (ext === ".py") return { runtime: "python", language: "python" };
    if (ext === ".sh" || ext === ".bash") return { runtime: "binary", language: "shell" };
    if (ext === ".md" || ext === ".txt") return { runtime: "none", language: "markdown" };
    if (/python/i.test(firstLine)) return { runtime: "python", language: "python" };
    if (/node|bun|tsx/i.test(firstLine)) return { runtime: "node", language: "javascript" };
    if (/sh|bash|zsh/i.test(firstLine)) return { runtime: "binary", language: "shell" };
    return { runtime: "binary", language: "unknown" };
  }

  if (pkg) {
    const hasTs = sourceFiles.some((f) => f.endsWith(".ts") || f.endsWith(".tsx"));
    return { runtime: "node", language: hasTs ? "typescript" : "javascript" };
  }
  if (hasPyproject || hasRequirements) {
    return { runtime: "python", language: "python" };
  }
  if (hasGoMod) return { runtime: "binary", language: "go" };
  if (hasCargo) return { runtime: "binary", language: "rust" };
  if (sourceFiles.some((f) => f.endsWith(".py"))) return { runtime: "python", language: "python" };
  if (sourceFiles.some((f) => f.endsWith(".ts") || f.endsWith(".js"))) {
    return { runtime: "node", language: "typescript" };
  }
  return { runtime: "none", language: "markdown" };
}

function main(): void {
  const target = process.argv[2]?.trim();
  if (!target) {
    console.error("Usage: inspect-target.ts <github-url-or-local-path>");
    process.exit(2);
  }

  const ghTarget = parseGitHubUrl(target);
  let sourceType: "github" | "directory" | "file" = "directory";
  let inspectDir = "";
  let singleFile: string | null = null;
  let slug = "";

  if (ghTarget) {
    sourceType = "github";
    slug = ghTarget.slug;
    const baseTmp = process.platform === "win32" ? os.tmpdir() : "/tmp";
    const cloneRoot = path.join(
      baseTmp,
      "julius-connector-build",
      `${slug}-${crypto.randomBytes(4).toString("hex")}`,
    );
    fs.mkdirSync(path.dirname(cloneRoot), { recursive: true });
    const cloneArgs = ["clone", "--depth", "1"];
    if (ghTarget.branch) {
      cloneArgs.push("--branch", ghTarget.branch);
    }
    cloneArgs.push(ghTarget.cloneUrl, cloneRoot);
    execFileSync("git", cloneArgs, {
      stdio: "pipe",
      timeout: 45_000,
      env: { ...process.env, GIT_TERMINAL_PROMPT: "0" },
    });
    const cloneRootReal = fs.realpathSync(cloneRoot);
    if (ghTarget.subpath) {
      const subTarget = path.resolve(cloneRoot, ghTarget.subpath);
      if (
        subTarget !== cloneRoot &&
        !subTarget.startsWith(`${cloneRoot}${path.sep}`)
      ) {
        console.error(`Unsafe GitHub subpath escapes repository root: ${ghTarget.subpath}`);
        process.exit(1);
      }
      if (fs.existsSync(subTarget)) {
        const subTargetReal = fs.realpathSync(subTarget);
        if (
          subTargetReal !== cloneRootReal &&
          !subTargetReal.startsWith(`${cloneRootReal}${path.sep}`)
        ) {
          console.error(`Symlinked GitHub subpath escapes repository root: ${ghTarget.subpath}`);
          process.exit(1);
        }
        if (fs.statSync(subTarget).isFile()) {
          singleFile = subTarget;
          inspectDir = path.dirname(subTarget);
          slug = sanitizeSlug(path.basename(subTarget, path.extname(subTarget)));
        } else {
          inspectDir = subTarget;
          slug = sanitizeSlug(path.basename(subTarget));
        }
      } else {
        inspectDir = cloneRoot;
      }
    } else {
      inspectDir = cloneRoot;
    }
  } else {
    const resolved = path.resolve(expandHome(target));
    if (!fs.existsSync(resolved)) {
      console.error(`Path not found: ${resolved}`);
      process.exit(1);
    }
    const stat = fs.statSync(resolved);
    if (stat.isFile()) {
      sourceType = "file";
      singleFile = resolved;
      inspectDir = path.dirname(resolved);
      slug = sanitizeSlug(path.basename(resolved, path.extname(resolved)));
    } else {
      sourceType = "directory";
      inspectDir = resolved;
      slug = sanitizeSlug(path.basename(resolved));
    }
  }

  const pkgRaw = singleFile ? "" : readSafe(path.join(inspectDir, "package.json"), 24000);
  const pkg = parseJsonSafe(pkgRaw);
  const pyproj = singleFile ? "" : readSafe(path.join(inspectDir, "pyproject.toml"), 16000);
  const reqTxt = singleFile ? "" : readSafe(path.join(inspectDir, "requirements.txt"), 8000);
  const cargoToml = singleFile ? "" : readSafe(path.join(inspectDir, "Cargo.toml"), 12000);
  const goMod = singleFile ? "" : readSafe(path.join(inspectDir, "go.mod"), 8000);
  const readme = singleFile
    ? ""
    : readSafe(path.join(inspectDir, "README.md"), 24000) ||
      readSafe(path.join(inspectDir, "readme.md"), 24000);
  const envExample = singleFile ? "" : readSafe(path.join(inspectDir, ".env.example"), 8000);
  const licenseFile = singleFile ? "" : readSafe(path.join(inspectDir, "LICENSE"), 1200);
  const singleContent = singleFile ? readSafe(singleFile, 24000) : "";

  const sourceFiles = singleFile ? [singleFile] : collectSourceFiles(inspectDir);
  const sourceSnippets = singleFile
    ? [singleContent]
    : sourceFiles.slice(0, 30).map((f) => readSafe(f, 8000));

  const codeCorpus = [pkgRaw, pyproj, reqTxt, cargoToml, goMod, envExample, ...sourceSnippets].join("\n");
  const fullCorpus = `${codeCorpus}\n${readme}`;

  // Detect HTTP endpoints / routes
  const candidateRoutes = [
    "/v1/messages",
    "/v1/chat/completions",
    "/v1/completions",
    "/v1/models",
    "/api/chat",
    "/api/generate",
    "/api/tags",
    "/health",
    "/healthz",
    "/sse",
    "/mcp",
  ];
  const httpRoutes = candidateRoutes.filter((route) => fullCorpus.includes(route));
  const codeRoutes = candidateRoutes.filter((route) => codeCorpus.includes(route));

  // Detect MCP SDK / framework presence
  const mcpSdks: string[] = [];
  if (/@modelcontextprotocol\/sdk/i.test(codeCorpus)) mcpSdks.push("@modelcontextprotocol/sdk");
  if (/\bfastmcp\b/i.test(codeCorpus)) mcpSdks.push("fastmcp");
  if (/\bmcp\.server\b|StdioServerParameters|McpServer|from mcp(?:\.|\s+import)/i.test(codeCorpus)) {
    mcpSdks.push("mcp");
  }
  const mcpDetected = mcpSdks.length > 0;

  // Detect protocol & connector kind (prefer actual code route matches before README fallback)
  const routePool = mcpDetected ? codeRoutes : httpRoutes;
  const hasAnthropicMessages = routePool.includes("/v1/messages");
  const hasOpenAICompat = routePool.includes("/v1/chat/completions");
  const hasOllamaApi = routePool.includes("/api/chat") || routePool.includes("/api/tags");

  const { runtime, language } = detectLanguage(
    singleFile,
    pkg,
    Boolean(pyproj),
    Boolean(reqTxt),
    Boolean(cargoToml),
    Boolean(goMod),
    sourceFiles,
    singleContent,
  );

  let detectedKind: ConnectorKindGuess = "bundle";
  let protocolHint: string | null = null;
  if (hasAnthropicMessages) {
    detectedKind = "provider";
    protocolHint = "anthropic-messages";
  } else if (hasOpenAICompat) {
    detectedKind = "provider";
    protocolHint = "openai-compat";
  } else if (hasOllamaApi) {
    detectedKind = "provider";
    protocolHint = "ollama";
  } else if (mcpDetected) {
    detectedKind = "mcp";
    protocolHint = httpRoutes.includes("/sse") ? "mcp-sse" : "mcp-stdio";
  } else if (
    runtime === "none" &&
    !singleFile &&
    sourceFiles.length === 0 &&
    Boolean(readme)
  ) {
    detectedKind = "skill";
  } else if (singleFile && language === "markdown") {
    detectedKind = "skill";
  }

  // Port detection
  const portPatterns = [
    /(?:127\.0\.0\.1|localhost|0\.0\.0\.0):(\d{2,5})/i,
    /\b[a-z_]*port\s*[:=]\s*['"]?(\d{2,5})['"]?/i,
    /\.listen\(\s*(\d{2,5})/,
    /--port(?:=|\s+)(\d{2,5})/i,
  ];
  let detectedPort: number | null = null;
  for (const re of portPatterns) {
    const m = fullCorpus.match(re);
    if (m) {
      const n = Number(m[1]);
      if (Number.isInteger(n) && n > 0 && n <= 65535) {
        detectedPort = n;
        break;
      }
    }
  }

  // CLI bins & entrypoints
  const cliBins: string[] = [];
  if (pkg?.bin) {
    if (typeof pkg.bin === "string" && typeof pkg.name === "string") {
      cliBins.push(pkg.name);
    } else if (typeof pkg.bin === "object" && !Array.isArray(pkg.bin)) {
      cliBins.push(...Object.keys(pkg.bin as Record<string, unknown>));
    }
  }
  const pyScriptsMatch = pyproj.match(/\[(?:project\.scripts|tool\.poetry\.scripts)\]([\s\S]*?)(?:\n\[|$)/);
  if (pyScriptsMatch) {
    for (const line of pyScriptsMatch[1].split(/\r?\n/)) {
      const m = line.match(/^\s*([A-Za-z0-9_.-]+)\s*=/);
      if (m) cliBins.push(m[1]);
    }
  }

  const entrypoints: string[] = [];
  if (singleFile) {
    entrypoints.push(path.basename(singleFile));
  } else {
    if (typeof pkg?.main === "string") entrypoints.push(pkg.main);
    if (typeof pkg?.bin === "string") entrypoints.push(pkg.bin);
    if (pkg?.bin && typeof pkg.bin === "object" && !Array.isArray(pkg.bin)) {
      for (const val of Object.values(pkg.bin as Record<string, unknown>)) {
        if (typeof val === "string") entrypoints.push(val);
      }
    }
    for (const f of sourceFiles) {
      const rel = path.relative(inspectDir, f).replace(/\\/g, "/");
      if (/^(?:src\/)?(?:index|main|app|server|cli)\.(?:ts|js|mjs|py|go|rs)$/i.test(rel)) {
        entrypoints.push(rel);
      }
    }
  }

  // License detection
  let license: string | null =
    typeof pkg?.license === "string" ? pkg.license : null;
  if (!license && pyproj) {
    const lm = pyproj.match(/license\s*=\s*(?:\{\s*text\s*=\s*)?["']([^"']+)["']/i);
    if (lm) license = lm[1];
  }
  if (!license && licenseFile) {
    const firstLine = licenseFile.split(/\r?\n/, 2).find((l) => l.trim().length > 2);
    if (firstLine) license = firstLine.trim().slice(0, 80);
  }

  // Description & homepage
  const description =
    (typeof pkg?.description === "string" && pkg.description.trim()) ||
    extractReadmeDescription(readme) ||
    null;
  const homepage =
    ghTarget?.repoUrl ||
    (typeof pkg?.homepage === "string" && pkg.homepage.trim()) ||
    null;

  const topFiles = singleFile
    ? [path.basename(singleFile)]
    : fs
        .readdirSync(inspectDir)
        .filter((f) => f !== ".git")
        .sort()
        .slice(0, 50);

  const result = {
    slug,
    target,
    source_type: sourceType,
    staging_source: inspectDir,
    single_file: singleFile,
    homepage,
    description,
    detected_kind: detectedKind,
    protocol_hint: protocolHint,
    http_routes: httpRoutes,
    detected_port: detectedPort,
    mcp_detected: {
      detected: mcpDetected,
      transport: mcpDetected ? (httpRoutes.includes("/sse") ? "sse" : "stdio") : null,
      sdks: mcpSdks,
    },
    runtime,
    language,
    entrypoints: Array.from(new Set(entrypoints)).slice(0, 12),
    cli_bins: Array.from(new Set(cliBins)).slice(0, 12),
    cli_flags: extractCliFlags(singleContent || codeCorpus),
    npm_scripts:
      pkg?.scripts && typeof pkg.scripts === "object" ? pkg.scripts : null,
    env_vars: extractEnvVars(fullCorpus),
    license,
    warnings: extractWarnings(readme),
    top_files: topFiles,
  };

  process.stdout.write(`${JSON.stringify(result, null, 2)}\n`);
}

main();
