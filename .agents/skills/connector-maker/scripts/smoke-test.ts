import * as fs from "node:fs";
import * as dns from "node:dns/promises";
import * as net from "node:net";
import * as path from "node:path";
import { fileURLToPath } from "node:url";
import { spawn, execFileSync } from "node:child_process";

const ID_RE = /^[a-z0-9][a-z0-9_-]{1,48}$/;
const TOOL_NAME_RE = /^[a-z][a-z0-9_]{1,48}$/;
const SEMVER_RE = /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$/;
const SHELL_META_RE = /[;&|`$<>()\r\n]/;

const VALID_KINDS = new Set(["provider", "tool", "mcp", "skill", "bundle"]);
const VALID_TRUST = new Set(["official", "verified", "community"]);
const VALID_RUNTIMES = new Set(["none", "node", "python", "binary"]);
const VALID_PROTOCOLS = new Set(["openai-compat", "anthropic-messages", "ollama"]);
const VALID_NETWORK = new Set(["none", "localhost", "outbound-http"]);
const VALID_FS = new Set(["none", "workspace-only", "read-only", "host"]);

const SECRET_PATTERNS: Array<{ label: string; regex: RegExp }> = [
  { label: "OpenAI-style key", regex: /\bsk-[a-zA-Z0-9]{20,}\b/ },
  { label: "Anthropic-style key", regex: /\bsk-ant-[a-zA-Z0-9_-]{20,}\b/ },
  { label: "GitHub PAT", regex: /\bghp_[a-zA-Z0-9]{36}\b/ },
  { label: "GitHub fine-grained PAT", regex: /\bgithub_pat_[a-zA-Z0-9_]{20,}\b/ },
  { label: "NVIDIA NIM key", regex: /\bnvapi-[a-zA-Z0-9_-]{20,}\b/ },
  { label: "Google API key", regex: /\bAIza[0-9A-Za-z_-]{35}\b/ },
  { label: "Slack token", regex: /\bxox[baprs]-[0-9A-Za-z-]{10,}\b/ },
  { label: "AWS access key", regex: /\bAKIA[0-9A-Z]{16}\b/ },
  { label: "Private key block", regex: /-----BEGIN [A-Z ]*PRIVATE KEY-----/ },
];

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, "../../../..");

function isSafeRelativePath(relPath: unknown): relPath is string {
  if (!relPath || typeof relPath !== "string") return false;
  if (
    relPath.startsWith("/") ||
    relPath.startsWith("\\") ||
    /^[A-Za-z]:/.test(relPath)
  ) {
    return false;
  }
  const parts = relPath.replace(/\\/g, "/").split("/");
  return !parts.some((p) => p === ".." || p === "");
}

function hasNativeTypeScript(): boolean {
  const [maj, min] = process.versions.node.split(".").map(Number);
  return maj > 22 || (maj === 22 && min >= 18);
}

function resolveNodeToolEntrypoint(bin: string, pkgDir: string): string | null {
  const nodeRoot = path.dirname(process.execPath);
  const map: Record<string, string[]> = {
    npm: [
      path.join(nodeRoot, "node_modules/npm/bin/npm-cli.js"),
      path.join(nodeRoot, "../lib/node_modules/npm/bin/npm-cli.js"),
    ],
    npx: [
      path.join(nodeRoot, "node_modules/npm/bin/npx-cli.js"),
      path.join(nodeRoot, "../lib/node_modules/npm/bin/npx-cli.js"),
    ],
    tsx: [],
  };
  if (bin === "tsx") return resolveTsxCli(pkgDir);
  return (map[bin] ?? []).find((c) => fs.existsSync(c)) ?? null;
}

function isLoopbackHost(rawHost: string): boolean {
  const host = rawHost.toLowerCase().replace(/^\[|\]$/g, "").split("%")[0];
  if (host === "localhost" || host === "::1") return true;
  if (/^127\.(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.(?:25[0-5]|2[0-4]\d|[01]?\d\d?)$/.test(host)) {
    return true;
  }
  if (/^::ffff:127\.(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.(?:25[0-5]|2[0-4]\d|[01]?\d\d?)$/i.test(host)) {
    return true;
  }
  if (/^::ffff:7f[0-9a-f]{2}:[0-9a-f]{1,4}$/i.test(host)) {
    return true;
  }
  return false;
}

function isLoopbackUrl(rawUrl: string): boolean {
  try {
    return isLoopbackHost(new URL(rawUrl).hostname);
  } catch {
    return false;
  }
}

function isDisallowedNonLoopbackIp(rawIp: string): boolean {
  const ip = rawIp.toLowerCase().replace(/^\[|\]$/g, "").split("%")[0];
  if (isLoopbackHost(ip)) return false;
  const v4Match = ip.match(/^(\d+)\.(\d+)\.(\d+)\.(\d+)$/);
  if (v4Match) {
    const [a, b] = [Number(v4Match[1]), Number(v4Match[2])];
    if (a === 0 || a === 10 || a === 127) return true;
    if (a === 169 && b === 254) return true;
    if (a === 172 && b >= 16 && b <= 31) return true;
    if (a === 192 && b === 168) return true;
    if (a === 100 && b >= 64 && b <= 127) return true;
    return false;
  }
  if (ip === "::" || ip.startsWith("fe80:") || ip.startsWith("fc") || ip.startsWith("fd")) {
    return true;
  }
  const v4Mapped = ip.match(/^::ffff:(\d+\.\d+\.\d+\.\d+)$/);
  if (v4Mapped) return isDisallowedNonLoopbackIp(v4Mapped[1]);
  const v4HexMapped = ip.match(/^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/);
  if (v4HexMapped) {
    const hi = parseInt(v4HexMapped[1], 16);
    const lo = parseInt(v4HexMapped[2], 16);
    return isDisallowedNonLoopbackIp(`${(hi >> 8) & 0xff}.${hi & 0xff}.${(lo >> 8) & 0xff}.${lo & 0xff}`);
  }
  return false;
}

async function assertSafeProbeUrl(rawUrl: string): Promise<void> {
  const parsed = new URL(rawUrl);
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error(`Unsupported probe URL protocol: ${parsed.protocol}`);
  }
  const host = parsed.hostname.toLowerCase().replace(/^\[|\]$/g, "").replace(/\.+$/, "");
  if (!host) throw new Error("Probe URL missing hostname");
  if (isLoopbackHost(host)) return;
  if (host === "metadata.google.internal" || host === "metadata" || host.endsWith(".internal")) {
    throw new Error(`Blocked metadata/internal probe host: ${host}`);
  }
  if (net.isIP(host)) {
    if (isDisallowedNonLoopbackIp(host)) {
      throw new Error(`Blocked link-local/private probe IP: ${host}`);
    }
    return;
  }
  const addrs = await dns.lookup(host, { all: true });
  for (const entry of addrs) {
    if (isLoopbackHost(entry.address) || isDisallowedNonLoopbackIp(entry.address)) {
      throw new Error(`Blocked DNS target '${host}' resolving to restricted IP '${entry.address}'`);
    }
  }
}

function normalizeProviderEndpoint(
  rawEndpoint: unknown,
  rawModelsEndpoint: unknown,
): { endpoint: string; modelsEndpoint: string } {
  let endpoint = "";
  let modelsEndpoint = typeof rawModelsEndpoint === "string" ? rawModelsEndpoint.trim() : "";
  if (typeof rawEndpoint === "string") {
    endpoint = rawEndpoint.trim();
  } else if (rawEndpoint && typeof rawEndpoint === "object" && !Array.isArray(rawEndpoint)) {
    const obj = rawEndpoint as Record<string, unknown>;
    endpoint = String(obj.base_url ?? obj.url ?? "").trim();
    if (!modelsEndpoint) {
      modelsEndpoint = String(obj.models_path ?? obj.models_endpoint ?? "").trim();
    }
  }
  return { endpoint, modelsEndpoint };
}

function joinModelsUrl(baseEndpoint: string, modelsEp: string): string {
  if (/^https?:\/\//i.test(modelsEp)) return modelsEp;
  const parsedBase = new URL(baseEndpoint);
  const basePath = parsedBase.pathname.replace(/\/+$/, "");
  const relPath = `/${modelsEp.replace(/^\/+/, "")}`;
  if (basePath && (relPath === basePath || relPath.startsWith(`${basePath}/`))) {
    return `${parsedBase.origin}${relPath}`;
  }
  return `${parsedBase.origin}${basePath}${relPath}`;
}

function isInsideDir(baseDirReal: string, targetPath: string): boolean {
  try {
    const targetReal = fs.realpathSync(targetPath);
    return (
      targetReal === baseDirReal ||
      targetReal.startsWith(`${baseDirReal}${path.sep}`)
    );
  } catch {
    return false;
  }
}

function resolveExecutableInPath(cmd: string, cwd: string): boolean {
  if (!cmd) return false;
  if (cmd.includes("/") || cmd.includes("\\")) {
    return fs.existsSync(path.resolve(cwd, cmd));
  }
  if (cmd === "node") return true;
  const pathEnv = process.env.PATH ?? "";
  const dirs = pathEnv.split(path.delimiter).filter(Boolean);
  const exts =
    process.platform === "win32"
      ? (process.env.PATHEXT ?? ".EXE;.CMD;.BAT").split(";")
      : [""];
  for (const dir of dirs) {
    for (const ext of exts) {
      const candidate = path.join(dir, `${cmd}${ext}`);
      try {
        if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
          return true;
        }
      } catch {
        // ignore unreadable dir
      }
    }
  }
  return false;
}

function resolveTsxCli(pkgDir: string): string | null {
  const candidates = [
    path.join(pkgDir, "node_modules/tsx/dist/cli.mjs"),
    path.resolve(REPO_ROOT, "src/tui_ts/node_modules/tsx/dist/cli.mjs"),
    path.resolve(process.cwd(), "src/tui_ts/node_modules/tsx/dist/cli.mjs"),
  ];
  for (const c of candidates) {
    if (fs.existsSync(c)) return c;
  }
  return null;
}

function resolveTsxEsmLoader(pkgDir: string): string | null {
  const candidates = [
    path.join(pkgDir, "node_modules/tsx/dist/esm/index.mjs"),
    path.resolve(REPO_ROOT, "src/tui_ts/node_modules/tsx/dist/esm/index.mjs"),
    path.resolve(process.cwd(), "src/tui_ts/node_modules/tsx/dist/esm/index.mjs"),
  ];
  for (const c of candidates) {
    if (existsOrNot(c)) return c;
  }
  return null;
}

function existsOrNot(p: string): boolean {
  return fs.existsSync(p);
}

function resolvePythonBin(rawBin: string, pkgDir: string): string {
  const envPy = process.env.JULIUS_PYTHON_EXE;
  if (envPy && fs.existsSync(envPy)) return envPy;
  const venvRel = process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python";
  const candidates = [
    path.join(pkgDir, venvRel),
    path.resolve(REPO_ROOT, venvRel),
    path.resolve(process.cwd(), venvRel),
  ];
  for (const c of candidates) {
    if (fs.existsSync(c)) return c;
  }
  return rawBin;
}

const WINDOWS_CMD_BINS = new Set(["npm", "npx", "pnpm", "yarn", "tsx"]);

function buildWorkerCommand(
  rawCmd: string[],
  pkgDir: string,
): { bin: string; args: string[]; useShell: boolean } {
  const [rawBin, ...rest] = rawCmd;
  if (rawBin === "npm" || rawBin === "npx" || rawBin === "tsx") {
    const cli = resolveNodeToolEntrypoint(rawBin, pkgDir);
    if (cli) {
      return {
        bin: process.execPath,
        args: [cli, ...rest],
        useShell: false,
      };
    }
  }
  if (rawBin === "python" || rawBin === "python3") {
    return {
      bin: resolvePythonBin(rawBin, pkgDir),
      args: rest,
      useShell: false,
    };
  }
  if (rawBin === "node" || rawBin === process.execPath) {
    const needsTs = rest.some((a) => a.endsWith(".ts") || a.endsWith(".mts"));
    if (needsTs && !hasNativeTypeScript() && !rest.some((a) => a.includes("tsx"))) {
      const loader = resolveTsxEsmLoader(pkgDir);
      if (loader) {
        return {
          bin: process.execPath,
          args: ["--import", loader, ...rest],
          useShell: false,
        };
      }
    }
    return {
      bin: process.execPath,
      args: rest,
      useShell: false,
    };
  }
  const winBin = process.platform === "win32" && WINDOWS_CMD_BINS.has(rawBin) ? `${rawBin}.cmd` : rawBin;
  return {
    bin: winBin,
    args: rest,
    useShell: process.platform === "win32" && /\.(cmd|bat)$/i.test(winBin),
  };
}

function validateManifestAndSecurity(
  pkgDir: string,
): { manifest: Record<string, any>; errors: string[] } {
  const errors: string[] = [];
  const manifestPath = path.join(pkgDir, "connector.json");
  if (!fs.existsSync(manifestPath)) {
    return { manifest: {}, errors: ["connector.json missing"] };
  }

  let manifest: Record<string, any>;
  try {
    const parsed = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return {
        manifest: {},
        errors: ["connector.json must contain a top-level JSON object"],
      };
    }
    manifest = parsed as Record<string, any>;
  } catch (err) {
    return {
      manifest: {},
      errors: [
        `connector.json is not valid JSON: ${err instanceof Error ? err.message : String(err)}`,
      ],
    };
  }

  if (manifest.schema_version !== "1.0") {
    errors.push(`schema_version must be '1.0' (got ${String(manifest.schema_version)})`);
  }
  if (typeof manifest.id !== "string" || !ID_RE.test(manifest.id)) {
    errors.push(`Invalid connector id: '${String(manifest.id)}'`);
  }
  if (typeof manifest.display_name !== "string" || manifest.display_name.trim().length < 2) {
    errors.push("display_name must be at least 2 characters");
  }
  if (typeof manifest.version !== "string" || !SEMVER_RE.test(manifest.version)) {
    errors.push(`Invalid semver version: '${String(manifest.version)}'`);
  }
  if (!VALID_KINDS.has(manifest.kind)) {
    errors.push(`Invalid kind: '${String(manifest.kind)}'`);
  }
  if (typeof manifest.description !== "string" || manifest.description.trim().length < 5) {
    errors.push("description must be at least 5 characters");
  }
  if (!VALID_TRUST.has(manifest.trust_tier)) {
    errors.push(`Invalid trust_tier: '${String(manifest.trust_tier)}'`);
  }

  if (manifest.aliases !== undefined) {
    if (!Array.isArray(manifest.aliases)) {
      errors.push("aliases must be an array");
    } else {
      for (const a of manifest.aliases) {
        if (typeof a !== "string" || !ID_RE.test(a)) {
          errors.push(`Invalid alias '${String(a)}'`);
        }
      }
    }
  }

  const perms = manifest.permissions;
  if (!perms || typeof perms !== "object" || Array.isArray(perms)) {
    errors.push("permissions block is required");
  } else {
    if (
      !Array.isArray(perms.network) ||
      perms.network.length === 0 ||
      perms.network.some((n: unknown) => typeof n !== "string" || !VALID_NETWORK.has(n))
    ) {
      errors.push("permissions.network must be a non-empty array of none|localhost|outbound-http");
    }
    if (typeof perms.filesystem !== "string" || !VALID_FS.has(perms.filesystem)) {
      errors.push(`Invalid permissions.filesystem: '${String(perms.filesystem)}'`);
    }
    if (typeof perms.subprocess !== "boolean") {
      errors.push("permissions.subprocess must be a boolean");
    }
    if (
      !Array.isArray(perms.env_vars) ||
      perms.env_vars.some((v: unknown) => typeof v !== "string")
    ) {
      errors.push("permissions.env_vars must be an array of strings");
    }
  }

  function checkArgv(label: string, arr: unknown): void {
    if (!Array.isArray(arr) || arr.length === 0) {
      errors.push(`${label} must be a non-empty argument array`);
      return;
    }
    for (const item of arr) {
      if (typeof item !== "string" || !item.trim()) {
        errors.push(`${label} contains empty or non-string argument`);
      } else if (SHELL_META_RE.test(item)) {
        errors.push(`Forbidden shell metacharacter in ${label}: '${item}'`);
      }
    }
  }

  const pkgDirReal = fs.realpathSync(pkgDir);
  const install = manifest.install;
  const listedFiles = new Set<string>();
  if (!install || typeof install !== "object" || Array.isArray(install)) {
    errors.push("install block is required");
  } else {
    if (!VALID_RUNTIMES.has(install.runtime)) {
      errors.push(`Invalid install.runtime: '${String(install.runtime)}'`);
    }
    if (!Array.isArray(install.files) || install.files.length === 0) {
      errors.push("install.files must be a non-empty array");
    } else {
      if (!install.files.includes("connector.json")) {
        errors.push("install.files must include 'connector.json'");
      }
      for (const rel of install.files) {
        if (!isSafeRelativePath(rel)) {
          errors.push(`Unsafe relative path in install.files: '${String(rel)}'`);
          continue;
        }
        listedFiles.add(rel);
        const full = path.join(pkgDir, rel);
        if (!fs.existsSync(full) || !fs.statSync(full).isFile()) {
          errors.push(`Missing install file on disk: '${rel}'`);
        } else if (!isInsideDir(pkgDirReal, full)) {
          errors.push(`Symlink escapes package directory: '${rel}'`);
        }
      }
    }
    if (install.bootstrap_cmd !== undefined) {
      checkArgv("install.bootstrap_cmd", install.bootstrap_cmd);
    }
  }

  const caps = manifest.capabilities;
  if (!caps || typeof caps !== "object" || Array.isArray(caps)) {
    errors.push("capabilities block is required");
  } else {
    if (manifest.kind === "provider" && !caps.provider) {
      errors.push("provider connector must define capabilities.provider");
    }
    if (caps.provider) {
      const p = caps.provider;
      if (!VALID_PROTOCOLS.has(p.protocol)) {
        errors.push(`Invalid provider protocol: '${String(p.protocol)}'`);
      }
      const { endpoint: normalizedEp } = normalizeProviderEndpoint(p.endpoint, p.models_endpoint);
      if (!normalizedEp || !/^https?:\/\//i.test(normalizedEp)) {
        errors.push("capabilities.provider.endpoint must be an http:// or https:// URL (or { base_url, models_path })");
      } else if (Array.isArray(perms?.network)) {
        const netSet = new Set<string>(perms.network);
        const local = isLoopbackUrl(normalizedEp);
        if (!local && !netSet.has("outbound-http")) {
          errors.push("Remote provider endpoint requires 'outbound-http' in permissions.network");
        }
        if (local && !netSet.has("localhost") && !netSet.has("outbound-http")) {
          errors.push("Loopback provider endpoint requires 'localhost' or 'outbound-http' in permissions.network");
        }
      }
      if (!Array.isArray(p.models)) {
        errors.push("capabilities.provider.models must be an array");
      } else {
        for (const m of p.models) {
          if (!m || typeof m.id !== "string" || !m.id.trim() || typeof m.name !== "string") {
            errors.push("Each provider model must have non-empty string id and name");
          }
        }
      }
      if (p.lifecycle?.start_command !== undefined) {
        checkArgv("capabilities.provider.lifecycle.start_command", p.lifecycle.start_command);
      }
    }

    if (caps.tools !== undefined) {
      if (!Array.isArray(caps.tools)) {
        errors.push("capabilities.tools must be an array");
      } else {
        for (const t of caps.tools) {
          if (!t || typeof t.name !== "string" || !TOOL_NAME_RE.test(t.name)) {
            errors.push(`Invalid tool name: '${String(t?.name)}'`);
          }
          if (!t || typeof t.description !== "string" || !t.description.trim()) {
            errors.push(`Tool '${String(t?.name)}' requires a description`);
          }
          if (!t || typeof t.input_schema !== "object" || Array.isArray(t.input_schema)) {
            errors.push(`Tool '${String(t?.name)}' requires an object input_schema`);
          }
        }
      }
    }

    if (manifest.kind === "tool" && (!caps.tools?.length || !caps.worker)) {
      errors.push("tool connector requires capabilities.tools and capabilities.worker");
    }
    if (Array.isArray(caps.tools) && caps.tools.length > 0 && !caps.worker) {
      errors.push("connectors exposing tools must define capabilities.worker");
    }
    if (caps.worker) {
      if (caps.worker.transport !== "stdio-ndjson") {
        errors.push("capabilities.worker.transport must be 'stdio-ndjson'");
      }
      checkArgv("capabilities.worker.command", caps.worker.command);
      if (Array.isArray(caps.worker.command)) {
        for (let i = 1; i < caps.worker.command.length; i++) {
          const tok = caps.worker.command[i];
          if (typeof tok === "string" && !tok.startsWith("-") && isSafeRelativePath(tok)) {
            const full = path.join(pkgDir, tok);
            if (fs.existsSync(full) && !listedFiles.has(tok)) {
              errors.push(`Worker entrypoint '${tok}' must be listed in install.files`);
            }
          }
        }
      }
    }

    if (manifest.kind === "mcp" && !caps.mcp) {
      errors.push("mcp connector requires capabilities.mcp");
    }
    if (caps.mcp) {
      if (typeof caps.mcp.server_name !== "string" || !ID_RE.test(caps.mcp.server_name)) {
        errors.push(`Invalid capabilities.mcp.server_name: '${String(caps.mcp.server_name)}'`);
      }
      checkArgv("capabilities.mcp.command", caps.mcp.command);
      if (Array.isArray(caps.mcp.command)) {
        for (let i = 1; i < caps.mcp.command.length; i++) {
          const tok = caps.mcp.command[i];
          if (typeof tok === "string" && !tok.startsWith("-") && isSafeRelativePath(tok)) {
            const full = path.join(pkgDir, tok);
            if (fs.existsSync(full) && !listedFiles.has(tok)) {
              errors.push(`MCP entrypoint '${tok}' must be listed in install.files`);
            }
          }
        }
      }
    }

    if (manifest.kind === "skill" && !caps.skill) {
      errors.push("skill connector requires capabilities.skill");
    }
    if (caps.skill) {
      if (!isSafeRelativePath(caps.skill.path)) {
        errors.push(`Unsafe capabilities.skill.path: '${String(caps.skill.path)}'`);
      } else {
        const skillTarget = path.join(pkgDir, caps.skill.path);
        const skillFile =
          fs.existsSync(skillTarget) && fs.statSync(skillTarget).isDirectory()
            ? path.join(skillTarget, "SKILL.md")
            : skillTarget;
        if (!fs.existsSync(skillFile) || !fs.statSync(skillFile).isFile()) {
          errors.push(`Missing skill file at '${caps.skill.path}'`);
        } else {
          const content = fs.readFileSync(skillFile, "utf8").trim();
          if (!content) {
            errors.push(`Skill file '${caps.skill.path}' is empty`);
          }
          const relSkill = path.relative(pkgDir, skillFile).replace(/\\/g, "/");
          if (!listedFiles.has(caps.skill.path) && !listedFiles.has(relSkill)) {
            errors.push(`Skill file '${relSkill}' must be listed in install.files`);
          }
        }
      }
    }
  }

  // Secret & static worker safety scan across packaged files
  const filesToScan = new Set<string>(["connector.json"]);
  for (const f of listedFiles) filesToScan.add(f);

  for (const rel of filesToScan) {
    const full = path.join(pkgDir, rel);
    if (!fs.existsSync(full) || !fs.statSync(full).isFile()) continue;
    const text = fs.readFileSync(full, "utf8");
    for (const pat of SECRET_PATTERNS) {
      if (pat.regex.test(text)) {
        errors.push(`Potential plaintext secret (${pat.label}) detected in '${rel}'`);
      }
    }
    if (
      rel.endsWith(".ts") ||
      rel.endsWith(".tsx") ||
      rel.endsWith(".js") ||
      rel.endsWith(".mjs") ||
      rel.endsWith(".cjs")
    ) {
      const codeOnly = text.replace(/\/\*[\s\S]*?\*\/|^\s*\/\/.*$/gm, "");
      if (/\bshell\s*:\s*true\b/.test(codeOnly)) {
        errors.push(`Forbidden 'shell: true' detected in '${rel}'`);
      }
      if (/(?:(?<![a-zA-Z0-9_.])exec(?:Sync)?|child_process\.exec(?:Sync)?)\s*\(/.test(codeOnly) && /node:child_process|['"]child_process['"]/.test(codeOnly)) {
        errors.push(`Forbidden shell exec/execSync call detected in '${rel}'; use execFile/execFileSync with shell: false`);
      }
    }
  }

  return { manifest, errors };
}

async function testWorker(
  pkgDir: string,
  manifest: Record<string, any>,
): Promise<{ status: string; tools: string[] }> {
  const rawCmd: string[] = manifest.capabilities.worker.command;
  if (
    fs.existsSync(path.join(pkgDir, "package.json")) &&
    !fs.existsSync(path.join(pkgDir, "node_modules"))
  ) {
    const npmBin = process.platform === "win32" ? "npm.cmd" : "npm";
    execFileSync(npmBin, ["install", "--omit=dev", "--no-audit", "--no-fund"], {
      cwd: pkgDir,
      shell: process.platform === "win32",
      stdio: "pipe",
    });
  }

  const { bin, args, useShell } = buildWorkerCommand(rawCmd, pkgDir);
  const declaredTools: string[] = (manifest.capabilities.tools ?? []).map(
    (t: { name: string }) => t.name,
  );

  return await new Promise((resolvePromise, rejectPromise) => {
    const child = spawn(bin, args, {
      cwd: pkgDir,
      stdio: ["pipe", "pipe", "pipe"],
      shell: useShell,
      windowsHide: true,
    });

    let stderrBuf = "";
    child.stderr?.on("data", (chunk: Buffer) => {
      stderrBuf += chunk.toString("utf8");
    });

    let stdoutBuf = "";
    let gotPing = false;
    let discoveredTools: string[] = [];
    let gotTools = false;
    let settled = false;

    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      child.kill("SIGKILL");
      rejectPromise(
        new Error(
          `Worker smoke test timed out after 8000ms${stderrBuf ? `. stderr: ${stderrBuf.trim()}` : ""}`,
        ),
      );
    }, 8000);

    const fail = (reason: string) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try {
        child.kill("SIGKILL");
      } catch {
        // ignore
      }
      rejectPromise(new Error(reason));
    };

    child.stdout?.on("data", (chunk: Buffer) => {
      stdoutBuf += chunk.toString("utf8");
      const lines = stdoutBuf.split("\n");
      stdoutBuf = lines.pop() ?? "";
      for (const rawLine of lines) {
        const line = rawLine.trim();
        if (!line) continue;
        let msg: Record<string, any>;
        try {
          msg = JSON.parse(line) as Record<string, any>;
        } catch {
          fail(`Worker emitted non-JSON line on stdout: '${line.slice(0, 140)}'`);
          return;
        }
        if (msg.id === "smoke-1") {
          if (!msg.ok) {
            fail(`Worker ping failed: ${String(msg.error ?? "unknown error")}`);
            return;
          }
          gotPing = true;
        } else if (msg.id === "smoke-2") {
          const toolsPayload = msg.data?.tools ?? msg.result?.tools;
          if (!msg.ok || !Array.isArray(toolsPayload)) {
            fail(`Worker list_tools failed or returned invalid tools array: ${line}`);
            return;
          }
          discoveredTools = toolsPayload
            .map((t: any) => (t && typeof t.name === "string" ? t.name : ""))
            .filter(Boolean);
          const missing = declaredTools.filter((d) => !discoveredTools.includes(d));
          if (missing.length > 0) {
            fail(`Worker list_tools missing declared tools from connector.json: ${missing.join(", ")}`);
            return;
          }
          gotTools = true;
        }
        if (gotPing && gotTools && !child.stdin?.writableEnded) {
          child.stdin?.write(`${JSON.stringify({ id: "smoke-3", method: "shutdown" })}\n`);
          child.stdin?.end();
        }
      }
    });

    child.on("error", (err) => {
      fail(`Worker spawn error: ${err.message}`);
    });

    child.on("close", (code) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      if (!gotPing || !gotTools) {
        rejectPromise(
          new Error(
            `Worker exited (${String(code)}) before completing handshake${stderrBuf ? `. stderr: ${stderrBuf.trim()}` : ""}`,
          ),
        );
        return;
      }
      if (code !== 0) {
        rejectPromise(
          new Error(
            `Worker exited with non-zero code ${String(code)}${stderrBuf ? `. stderr: ${stderrBuf.trim()}` : ""}`,
          ),
        );
        return;
      }
      resolvePromise({ status: "worker_verified", tools: discoveredTools });
    });

    child.stdin?.write(`${JSON.stringify({ id: "smoke-1", method: "ping" })}\n`);
    child.stdin?.write(`${JSON.stringify({ id: "smoke-2", method: "list_tools" })}\n`);
  });
}

async function testProvider(
  pkgDir: string,
  manifest: Record<string, any>,
): Promise<Record<string, unknown>> {
  const prov = manifest.capabilities.provider;
  const startCmd: string[] | undefined = prov.lifecycle?.start_command;
  const binaryAvailable = startCmd?.length
    ? resolveExecutableInPath(startCmd[0], pkgDir)
    : null;

  const { endpoint: rawEndpoint, modelsEndpoint: modelsEp } = normalizeProviderEndpoint(
    prov.endpoint,
    prov.models_endpoint,
  );
  const baseEndpoint = rawEndpoint.replace(/\/+$/, "");
  const probeUrls: string[] = [];
  if (modelsEp) {
    probeUrls.push(joinModelsUrl(baseEndpoint, modelsEp));
  }
  const parsedBase = new URL(baseEndpoint);
  probeUrls.push(`${parsedBase.origin}/health`);
  if (prov.protocol === "ollama") {
    probeUrls.push(`${parsedBase.origin}/api/tags`);
  } else {
    probeUrls.push(`${parsedBase.origin}/v1/models`);
  }

  let probedUrl: string | null = null;
  let httpStatus: number | null = null;
  let liveOnline = false;

  const headers: Record<string, string> = {};
  if (prov.api_key_env && process.env[prov.api_key_env]) {
    const key = process.env[prov.api_key_env] as string;
    headers["x-api-key"] = key;
    headers.authorization = `Bearer ${key}`;
  }

  for (const url of Array.from(new Set(probeUrls))) {
    await assertSafeProbeUrl(url);
    try {
      const res = await fetch(url, {
        headers,
        redirect: "manual",
        signal: AbortSignal.timeout(2000),
      });
      probedUrl = url;
      httpStatus = res.status;
      if (res.ok) {
        liveOnline = true;
        break;
      }
    } catch {
      // try next probe URL
    }
  }

  const status = liveOnline
    ? "live_online"
    : binaryAvailable === true
      ? "offline_binary_found"
      : "offline_needs_user_setup";

  return {
    status,
    binary_available: binaryAvailable,
    probed_url: probedUrl,
    http_status: httpStatus,
  };
}

async function testMcp(
  pkgDir: string,
  manifest: Record<string, any>,
): Promise<Record<string, unknown>> {
  const mcp = manifest.capabilities.mcp;
  const rawCmd: string[] = mcp.command;
  const resolvedCmd = rawCmd.map((tok, idx) => {
    if (idx > 0 && !tok.startsWith("-")) {
      const cand = path.resolve(pkgDir, tok);
      if (fs.existsSync(cand)) return cand;
    }
    return tok;
  });

  const binExists = resolveExecutableInPath(resolvedCmd[0], pkgDir);
  const requiredEnv: string[] = manifest.permissions?.env_vars ?? [];
  const missingEnv = requiredEnv.filter((name) => !process.env[name]);

  if (!binExists || missingEnv.length > 0) {
    return {
      status: "needs_user_setup",
      binary_available: binExists,
      missing_env_vars: missingEnv,
    };
  }

  return await new Promise((resolvePromise, rejectPromise) => {
    const { bin, args, useShell } = buildWorkerCommand(resolvedCmd, pkgDir);
    const child = spawn(bin, args, {
      cwd: pkgDir,
      stdio: ["pipe", "pipe", "pipe"],
      shell: useShell,
      windowsHide: true,
    });

    let stderrBuf = "";
    child.stderr?.on("data", (chunk: Buffer) => {
      stderrBuf += chunk.toString("utf8");
    });

    let stdoutBuf = Buffer.alloc(0);
    let gotInit = false;
    let triedFallback = false;
    let settled = false;

    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      child.kill("SIGKILL");
      rejectPromise(
        new Error(
          `MCP handshake timed out after 8000ms${stderrBuf ? `. stderr: ${stderrBuf.trim()}` : ""}`,
        ),
      );
    }, 8000);

    const fail = (reason: string) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      try {
        child.kill("SIGKILL");
      } catch {
        // ignore
      }
      rejectPromise(new Error(reason));
    };

    const handleMessage = (msg: Record<string, any>, rawText: string) => {
      if (msg.id === 1) {
        if (msg.error) {
          if (!triedFallback) {
            triedFallback = true;
            const errStr = JSON.stringify(msg.error);
            const supported = Array.isArray(msg.error?.data?.supportedVersions)
              ? (msg.error.data.supportedVersions as string[])
              : [];
            if (supported.includes("2026-07-28") || /2026-07-28|stateless|method not found/i.test(errStr)) {
              child.stdin?.write(
                `${JSON.stringify({
                  jsonrpc: "2.0",
                  id: 2,
                  method: "tools/list",
                  params: { _meta: { "io.modelcontextprotocol/protocolVersion": "2026-07-28" } },
                })}\n`,
              );
              return;
            }
            const legacyVer = supported[0] ?? "2024-11-05";
            child.stdin?.write(
              `${JSON.stringify({
                jsonrpc: "2.0",
                id: 1,
                method: "initialize",
                params: {
                  protocolVersion: legacyVer,
                  capabilities: {},
                  clientInfo: { name: "julius-smoke-test", version: "1.0.0" },
                },
              })}\n`,
            );
            return;
          }
          fail(`MCP initialize error: ${JSON.stringify(msg.error)}`);
          return;
        }
        gotInit = true;
        child.stdin?.write(
          `${JSON.stringify({ jsonrpc: "2.0", method: "notifications/initialized" })}\n`,
        );
        child.stdin?.write(
          `${JSON.stringify({ jsonrpc: "2.0", id: 2, method: "tools/list", params: {} })}\n`,
        );
      } else if (msg.id === 2) {
        if (msg.error || !Array.isArray(msg.result?.tools)) {
          fail(`MCP tools/list failed: ${rawText}`);
          return;
        }
        const tools = msg.result.tools
          .map((t: any) => (t && typeof t.name === "string" ? t.name : ""))
          .filter(Boolean);
        settled = true;
        clearTimeout(timer);
        child.stdin?.end();
        try {
          child.kill("SIGTERM");
        } catch {
          // ignore
        }
        resolvePromise({ status: "mcp_verified", tools });
      }
    };

    const drainStdout = () => {
      while (stdoutBuf.length > 0 && !settled) {
        const prefix = stdoutBuf.subarray(0, 64).toString("utf8");
        if (/^Content-Length:/i.test(prefix)) {
          let sepIdx = stdoutBuf.indexOf("\r\n\r\n");
          let sepLen = 4;
          if (sepIdx === -1) {
            sepIdx = stdoutBuf.indexOf("\n\n");
            sepLen = 2;
          }
          if (sepIdx === -1) break;
          const headerText = stdoutBuf.subarray(0, sepIdx).toString("utf8");
          const lenMatch = headerText.match(/Content-Length:\s*(\d+)/i);
          if (!lenMatch) {
            stdoutBuf = stdoutBuf.subarray(sepIdx + sepLen);
            continue;
          }
          const bodyLen = Number(lenMatch[1]);
          const bodyStart = sepIdx + sepLen;
          if (stdoutBuf.length < bodyStart + bodyLen) break;
          const bodyText = stdoutBuf.subarray(bodyStart, bodyStart + bodyLen).toString("utf8");
          stdoutBuf = stdoutBuf.subarray(bodyStart + bodyLen);
          try {
            const msg = JSON.parse(bodyText) as Record<string, any>;
            handleMessage(msg, bodyText);
          } catch {
            // ignore non-JSON frame
          }
        } else {
          const nlIdx = stdoutBuf.indexOf("\n");
          if (nlIdx === -1) break;
          const line = stdoutBuf.subarray(0, nlIdx).toString("utf8").trim();
          stdoutBuf = stdoutBuf.subarray(nlIdx + 1);
          if (!line) continue;
          try {
            const msg = JSON.parse(line) as Record<string, any>;
            handleMessage(msg, line);
          } catch {
            // ignore diagnostic non-JSON line
          }
        }
      }
    };

    child.stdout?.on("data", (chunk: Buffer) => {
      stdoutBuf = Buffer.concat([stdoutBuf, chunk]);
      drainStdout();
    });

    child.on("error", (err) => fail(`MCP spawn error: ${err.message}`));
    child.on("close", (code) => {
      if (!settled) {
        fail(
          `MCP server exited (${String(code)}) ${gotInit ? "before tools/list" : "before initialize"}${stderrBuf ? `. stderr: ${stderrBuf.trim()}` : ""}`,
        );
      }
    });

    child.stdin?.write(
      `${JSON.stringify({
        jsonrpc: "2.0",
        id: 1,
        method: "initialize",
        params: {
          protocolVersion: "2025-11-25",
          capabilities: {},
          clientInfo: { name: "julius-smoke-test", version: "1.0.0" },
        },
      })}\n`,
    );
  });
}

async function main(): Promise<void> {
  const pkgDirArg = process.argv[2]?.trim();
  if (!pkgDirArg || !fs.existsSync(pkgDirArg)) {
    console.error("Usage: smoke-test.ts <connector-package-dir>");
    process.exit(2);
  }
  const pkgDir = path.resolve(pkgDirArg);

  const { manifest, errors } = validateManifestAndSecurity(pkgDir);
  if (errors.length > 0) {
    console.error(`SMOKE TEST FAILED:\n${errors.map((e) => ` - ${e}`).join("\n")}`);
    process.exit(1);
  }

  const report: Record<string, unknown> = {
    ok: true,
    id: manifest.id,
    kind: manifest.kind,
    version: manifest.version,
    status: "manifest_valid",
  };

  if (manifest.capabilities?.worker) {
    const workerRes = await testWorker(pkgDir, manifest);
    report.status = workerRes.status;
    report.tools = workerRes.tools;
  }
  if (manifest.capabilities?.provider) {
    const provRes = await testProvider(pkgDir, manifest);
    if (!manifest.capabilities?.worker) {
      report.status = provRes.status;
    }
    report.provider = provRes;
  }
  if (manifest.capabilities?.mcp) {
    const mcpRes = await testMcp(pkgDir, manifest);
    if (!manifest.capabilities?.worker) {
      report.status = mcpRes.status;
    }
    report.mcp = mcpRes;
  }
  if (manifest.kind === "skill") {
    report.status = "skill_verified";
  }

  process.stdout.write(`${JSON.stringify(report, null, 2)}\n`);
}

main().catch((err) => {
  console.error(
    `SMOKE TEST FAILED: ${err instanceof Error ? err.message : String(err)}`,
  );
  process.exit(1);
});
