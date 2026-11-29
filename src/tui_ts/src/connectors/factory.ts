import { randomBytes } from 'node:crypto';
import { execFileSync, spawn } from 'node:child_process';
import dns from 'node:dns/promises';
import net from 'node:net';
import {
  cpSync,
  existsSync,
  mkdirSync,
  readFileSync,
  readdirSync,
  realpathSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { basename, dirname, extname, join, relative, resolve, sep } from 'node:path';
import {
  type ConnectorManifest,
  isSafeRelativePath,
  validateManifest,
} from './schema.js';
import { buildWorkerCommand } from './spawn_util.js';

const SKIP_DIRS = new Set(['.git', 'node_modules', '.venv', 'venv', '__pycache__', 'dist', 'build', 'target']);
const SECRET_PATTERNS = [
  /\bsk-[a-zA-Z0-9]{20,}\b/,
  /\bsk-ant-[a-zA-Z0-9_-]{20,}\b/,
  /\bghp_[a-zA-Z0-9]{36}\b/,
  /\bgithub_pat_[a-zA-Z0-9_]{20,}\b/,
  /\bnvapi-[a-zA-Z0-9_-]{20,}\b/,
  /\bAIza[0-9A-Za-z_-]{35}\b/,
  /\bxox[baprs]-[0-9A-Za-z-]{10,}\b/,
  /\bAKIA[0-9A-Z]{16}\b/,
  /-----BEGIN [A-Z ]*PRIVATE KEY-----/,
];

const BRANDING_RE = /\bclaude(?:\s+code)?\b/i;

function sanitizeId(raw: string): string {
  const clean = raw.toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^[-_]+|[-_]+$/g, '').slice(0, 48);
  return clean.length >= 2 ? clean : `${clean || 'custom'}-conn`;
}

function readSafe(p: string, max = 16000): string {
  try {
    return existsSync(p) && statSync(p).isFile() ? readFileSync(p, 'utf8').slice(0, max) : '';
  } catch {
    return '';
  }
}

function isPrivateIpLiteral(rawIp: string): boolean {
  const ip = rawIp.toLowerCase().replace(/^\[|\]$/g, '').split('%')[0];
  if (ip === 'localhost' || ip === '127.0.0.1' || ip === '::1') return false;
  const v4 = ip.match(/^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/);
  if (v4) {
    const [a, b] = [Number(v4[1]), Number(v4[2])];
    return (
      a === 0 ||
      a === 10 ||
      a === 127 ||
      (a === 169 && b === 254) ||
      (a === 172 && b >= 16 && b <= 31) ||
      (a === 192 && b === 168) ||
      (a === 100 && b >= 64 && b <= 127)
    );
  }
  const v4Mapped = ip.match(/^::ffff:(\d+\.\d+\.\d+\.\d+)$/);
  if (v4Mapped) return isPrivateIpLiteral(v4Mapped[1]);
  const v4HexMapped = ip.match(/^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/);
  if (v4HexMapped) {
    const hi = parseInt(v4HexMapped[1], 16);
    const lo = parseInt(v4HexMapped[2], 16);
    return isPrivateIpLiteral(`${(hi >> 8) & 0xff}.${hi & 0xff}.${(lo >> 8) & 0xff}.${lo & 0xff}`);
  }
  return ip === '::' || ip === '::0' || ip.startsWith('fe80:') || ip.startsWith('fc') || ip.startsWith('fd');
}

function isBlockedProbeHost(rawUrl: string): boolean {
  const u = new URL(rawUrl);
  if (u.protocol !== 'http:' && u.protocol !== 'https:') return true;
  const h = u.hostname.toLowerCase().replace(/^\[|\]$/g, '').split('%')[0];
  if (h === 'localhost' || h === '127.0.0.1' || h === '::1') return false;
  if (h === 'metadata.google.internal' || h === 'metadata' || h.endsWith('.internal')) return true;
  if (net.isIP(h)) return isPrivateIpLiteral(h);
  return false;
}

async function assertSafeProbeUrl(rawUrl: string): Promise<void> {
  if (isBlockedProbeHost(rawUrl)) {
    throw new Error(`Refusing unsafe probe URL: ${rawUrl}`);
  }
  const u = new URL(rawUrl);
  const h = u.hostname.toLowerCase().replace(/^\[|\]$/g, '').split('%')[0];
  if (h === 'localhost' || h === '127.0.0.1' || h === '::1' || net.isIP(h)) return;
  const addrs = await dns.lookup(h, { all: true }).catch(() => []);
  for (const a of addrs) {
    if (a.address === '127.0.0.1' || a.address === '::1' || isPrivateIpLiteral(a.address)) {
      throw new Error(`Blocked DNS target "${h}" resolving to private IP "${a.address}"`);
    }
  }
}

function buildGeneratedWorker(toolName: string, toolDesc: string, prop: string, body: string): string {
  return `import * as readline from 'node:readline';
import { execFile } from 'node:child_process';
import { existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { promisify } from 'node:util';

const execFileAsync = promisify(execFile);
const PACKAGE_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');

const TOOLS = [
  {
    name: ${JSON.stringify(toolName)},
    description: ${JSON.stringify(toolDesc)},
    input_schema: { type: 'object', properties: { ${prop}: { type: 'string' } }, required: [${JSON.stringify(prop)}] },
  },
];

function resolveSafeBin(bin: string): { cmd: string; prefix: string[] } {
  const dir = dirname(process.execPath);
  const map: Record<string, string[]> = {
    npm: [join(dir, 'node_modules/npm/bin/npm-cli.js'), join(dir, '../lib/node_modules/npm/bin/npm-cli.js')],
    npx: [join(dir, 'node_modules/npm/bin/npx-cli.js'), join(dir, '../lib/node_modules/npm/bin/npx-cli.js')],
    tsx: [join(PACKAGE_ROOT, 'node_modules/tsx/dist/cli.mjs'), join(dir, '../lib/node_modules/tsx/dist/cli.mjs')],
  };
  if (bin === 'node') return { cmd: process.execPath, prefix: [] };
  const hit = (map[bin] ?? []).find((c) => existsSync(c));
  return hit ? { cmd: process.execPath, prefix: [hit] } : { cmd: bin, prefix: [] };
}

async function runSafe(bin: string, argv: string[]): Promise<{ stdout: string; stderr: string }> {
  const { cmd, prefix } = resolveSafeBin(bin);
  const { stdout, stderr } = await execFileAsync(cmd, [...prefix, ...argv], {
    cwd: PACKAGE_ROOT, timeout: 30000, maxBuffer: 2 * 1024 * 1024, shell: false, windowsHide: true,
  });
  return { stdout: String(stdout), stderr: String(stderr) };
}

const HANDLERS: Record<string, (args: Record<string, unknown>) => Promise<unknown>> = {
  ${toolName}: async (args) => {
${body}
  },
};

const send = (p: Record<string, unknown>) => process.stdout.write(\`\${JSON.stringify(p)}\\n\`);
const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', (raw) => {
  const s = raw.trim();
  if (!s) return;
  void (async () => {
    let reqId: unknown = null;
    try {
      const r = JSON.parse(s);
      reqId = r.id ?? null;
      if (r.method === 'ping') return send({ id: reqId, ok: true, output: 'pong', data: { pong: true } });
      if (r.method === 'list_tools') return send({ id: reqId, ok: true, output: JSON.stringify(TOOLS), data: { tools: TOOLS } });
      if (r.method === 'shutdown') { send({ id: reqId, ok: true, output: 'shutdown' }); rl.close(); process.exit(0); }
      if (r.method === 'call_tool') {
        const fn = HANDLERS[String(r.tool ?? r.params?.name ?? '')];
        if (!fn) throw new Error('Unknown tool');
        const res = await fn((r.args ?? r.params?.args ?? {}) as Record<string, unknown>);
        return send({ id: reqId, ok: true, output: typeof res === 'string' ? res : JSON.stringify(res), data: res });
      }
      send({ id: reqId, ok: false, error: \`Unsupported method: \${String(r.method)}\` });
    } catch (e) {
      send({ id: reqId, ok: false, error: e instanceof Error ? e.message : String(e) });
    }
  })();
});
`;
}

export interface VerifyPackageResult {
  id: string;
  passed: boolean;
  errors: string[];
  smokeStatus?: string;
  tools?: string[];
}

/** Validate manifest, file containment, secret/shell hygiene, and live worker handshake. */
export async function verifyConnectorPackage(pkgDir: string): Promise<VerifyPackageResult> {
  const manifestPath = join(pkgDir, 'connector.json');
  if (!existsSync(manifestPath)) {
    return { id: basename(pkgDir), passed: false, errors: ['connector.json missing'] };
  }

  let manifest: ConnectorManifest;
  try {
    manifest = validateManifest(JSON.parse(readFileSync(manifestPath, 'utf8')));
  } catch (err) {
    return { id: basename(pkgDir), passed: false, errors: [err instanceof Error ? err.message : String(err)] };
  }

  const errors: string[] = [];
  const realRoot = realpathSync(pkgDir);
  for (const rel of manifest.install.files) {
    if (!isSafeRelativePath(rel) || rel.includes('node_modules')) {
      errors.push(`Unsafe install path: ${rel}`);
      continue;
    }
    const full = join(pkgDir, rel);
    if (!existsSync(full) || !statSync(full).isFile()) {
      errors.push(`Missing file: ${rel}`);
      continue;
    }
    const realTarget = realpathSync(full);
    if (realTarget !== realRoot && !realTarget.startsWith(`${realRoot}${sep}`)) {
      errors.push(`Symlink escapes package root: ${rel}`);
      continue;
    }
    const text = readFileSync(full, 'utf8');
    if (BRANDING_RE.test(text)) {
      errors.push(`Competitor branding detected in ${rel}`);
    }
    if (SECRET_PATTERNS.some((p) => p.test(text))) {
      errors.push(`Potential plaintext secret detected in ${rel}`);
    }
    if (/\.(ts|tsx|js|mjs|cjs)$/.test(rel)) {
      const code = text.replace(/\/\*[\s\S]*?\*\/|^\s*\/\/.*$/gm, '');
      if (/\bshell\s*:\s*true\b/.test(code)) errors.push(`Forbidden shell: true in ${rel}`);
      if (/(?:(?<![a-zA-Z0-9_.])exec(?:Sync)?|child_process\.exec(?:Sync)?)\s*\(/.test(code) && /child_process/.test(code)) {
        errors.push(`Forbidden shell exec/execSync in ${rel}`);
      }
    }
  }

  if (manifest.capabilities.skill) {
    const sk = join(pkgDir, manifest.capabilities.skill.path);
    const skFile = existsSync(sk) && statSync(sk).isDirectory() ? join(sk, 'SKILL.md') : sk;
    const relSk = relative(pkgDir, skFile).replace(/\\/g, '/');
    if (!existsSync(skFile) || !readFileSync(skFile, 'utf8').trim()) {
      errors.push(`Skill file missing or empty: ${manifest.capabilities.skill.path}`);
    } else if (!manifest.install.files.includes(manifest.capabilities.skill.path) && !manifest.install.files.includes(relSk)) {
      errors.push(`Skill file "${relSk}" must be listed in install.files`);
    }
  }

  if (errors.length > 0) return { id: manifest.id, passed: false, errors };

  if (manifest.capabilities.worker) {
    const { bin, args, useShell } = buildWorkerCommand(manifest.capabilities.worker.command, pkgDir);
    const declaredTools = (manifest.capabilities.tools ?? []).map((t) => t.name);
    const workerRes = await new Promise<{ tools: string[] }>((resolveP, rejectP) => {
      const child = spawn(bin, args, { cwd: pkgDir, stdio: ['pipe', 'pipe', 'pipe'], shell: useShell, windowsHide: true });
      let out = '', errBuf = '', settled = false, gotPing = false, gotTools = false;
      let tools: string[] = [];
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        try { child.kill('SIGKILL'); } catch { /* */ }
        rejectP(new Error(`Worker smoke test timed out${errBuf ? `: ${errBuf.trim()}` : ''}`));
      }, 8000);
      const fail = (msg: string) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        try { child.kill('SIGKILL'); } catch { /* */ }
        rejectP(new Error(msg));
      };
      child.stderr?.on('data', (c: Buffer) => { errBuf += c.toString('utf8'); });
      child.stdout?.on('data', (c: Buffer) => {
        out += c.toString('utf8');
        const lines = out.split('\n');
        out = lines.pop() ?? '';
        for (const raw of lines) {
          const line = raw.trim();
          if (!line) continue;
          let msg: Record<string, any>;
          try { msg = JSON.parse(line); } catch { fail(`Non-JSON stdout: ${line.slice(0, 120)}`); return; }
          if (msg.id === 'smoke-1') {
            if (!msg.ok) { fail(`ping failed: ${String(msg.error)}`); return; }
            gotPing = true;
          } else if (msg.id === 'smoke-2') {
            const tp = msg.data?.tools ?? msg.result?.tools;
            if (!msg.ok || !Array.isArray(tp)) { fail(`list_tools failed: ${line}`); return; }
            tools = tp.map((t: any) => t?.name).filter(Boolean);
            const missing = declaredTools.filter((d) => !tools.includes(d));
            if (missing.length) { fail(`list_tools missing declared tools: ${missing.join(', ')}`); return; }
            gotTools = true;
          }
          if (gotPing && gotTools && !child.stdin?.writableEnded) {
            child.stdin?.write(`${JSON.stringify({ id: 'smoke-3', method: 'shutdown' })}\n`);
            child.stdin?.end();
          }
        }
      });
      child.on('error', (e) => fail(`spawn error: ${e.message}`));
      child.on('close', (code) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        if (!gotPing || !gotTools || code !== 0) {
          rejectP(new Error(`Worker exited (${String(code)}) before verified shutdown${errBuf ? `: ${errBuf.trim()}` : ''}`));
        } else {
          resolveP({ tools });
        }
      });
      child.stdin?.write(`${JSON.stringify({ id: 'smoke-1', method: 'ping' })}\n`);
      child.stdin?.write(`${JSON.stringify({ id: 'smoke-2', method: 'list_tools' })}\n`);
    });
    return { id: manifest.id, passed: true, errors: [], smokeStatus: 'worker_verified', tools: workerRes.tools };
  }

  return {
    id: manifest.id,
    passed: true,
    errors: [],
    smokeStatus: manifest.kind === 'skill' ? 'skill_verified' : `${manifest.kind}_manifest_valid`,
  };
}

/** Universal Auto-Connector Factory: converts repo, HTTP/OpenAPI API, script, CLI, or Markdown guide into Schema v1.0. */
export async function generateConnectorFromTarget(
  target: string,
  options: { name?: string; outDir?: string } = {},
): Promise<{ pkgDir: string; manifest: ConnectorManifest; smokeStatus: string }> {
  let tempClone: string | null = null;
  let sourceDir = '';
  let singleFile: string | null = null;
  let id = options.name ? sanitizeId(options.name) : '';
  let manifestObj: Record<string, any> | null = null;
  let skillMd = '';
  let workerTs = '';
  let vendorFile: { src: string; name: string } | null = null;

  try {
    const ghMatch = target.match(/^https?:\/\/github\.com\/([^/]+)\/([^/]+?)(?:\.git)?(?:\/(?:tree|blob)\/([^/]+)(?:\/(.*))?)?$/i);
    if (/^https?:\/\//i.test(target) && !ghMatch) {
      await assertSafeProbeUrl(target);
      const u = new URL(target);
      id = id || sanitizeId(u.hostname.replace(/\./g, '-'));
      const checks = ['/v1/models', '/v1/chat/completions', '/v1/messages', '/api/tags', '/api/chat', '/openapi.json', '/swagger.json', '/health'];
      let probedProto: string | null = null;
      let endpoint = target.replace(/\/+$/, '');
      let models = [{ id: 'default-model', name: 'Default Model' }];
      let routes = ['/'];

      for (const path of checks) {
        try {
          const res = await fetch(`${u.origin}${path}`, { signal: AbortSignal.timeout(2500) });
          if (!res.ok) continue;
          if (path === '/v1/messages') { probedProto = 'anthropic-messages'; endpoint = u.origin; break; }
          if (path === '/api/tags' || path === '/api/chat') { probedProto = 'ollama'; endpoint = u.origin; models = [{ id: 'llama3.2', name: 'Ollama Model' }]; break; }
          if (path === '/v1/models' || path === '/v1/chat/completions') {
            probedProto = 'openai-compat';
            endpoint = `${u.origin}/v1`;
            const body = path === '/v1/models' ? await res.json().catch(() => null) as any : null;
            if (Array.isArray(body?.data) && body.data.length > 0) {
              models = body.data.slice(0, 6).map((m: any) => ({ id: String(m.id), name: String(m.id) }));
            }
            break;
          }
          if (path === '/openapi.json' || path === '/swagger.json') {
            const spec = await res.json().catch(() => null) as any;
            if (spec?.paths) routes = Object.keys(spec.paths).slice(0, 8);
            break;
          }
        } catch { /* next */ }
      }

      if (probedProto) {
        const local = u.hostname === 'localhost' || u.hostname === '127.0.0.1';
        manifestObj = {
          schema_version: '1.0', id, display_name: id, version: '1.0.0', kind: 'provider',
          description: `Generated provider connector for ${endpoint}`,
          trust_tier: 'community',
          permissions: { network: [local ? 'localhost' : 'outbound-http'], filesystem: 'none', subprocess: false, env_vars: [] },
          install: { files: ['connector.json'], runtime: 'none' },
          capabilities: { provider: { protocol: probedProto, endpoint, models_endpoint: probedProto === 'ollama' ? '/api/tags' : '/v1/models', default_model: models[0].id, models } },
        };
      } else {
        manifestObj = {
          schema_version: '1.0', id, display_name: id, version: '1.0.0', kind: 'bundle',
          description: `REST HTTP connector for ${endpoint}`,
          trust_tier: 'community',
          permissions: { network: ['outbound-http'], filesystem: 'none', subprocess: false, env_vars: [] },
          install: { files: ['connector.json', 'SKILL.md', 'src/worker.ts'], runtime: 'node' },
          capabilities: {
            tools: [{ name: 'api_request', description: `Call HTTP endpoint under ${endpoint}`, input_schema: { type: 'object', properties: { path: { type: 'string' } }, required: ['path'] } }],
            worker: { transport: 'stdio-ndjson', command: ['node', 'src/worker.ts'], idle_ttl_seconds: 300 },
            skill: { path: 'SKILL.md' },
          },
        };
        workerTs = buildGeneratedWorker('api_request', `Fetch ${endpoint} path`, 'path', `    const p = String(args.path ?? '/').replace(/^\\/+/, '');\n    const r = await fetch(${JSON.stringify(endpoint.replace(/\/+$/, ''))} + '/' + p, { signal: AbortSignal.timeout(15000) });\n    return await r.text();`);
        skillMd = `---\nname: ${id}\ndescription: Call REST endpoints under ${endpoint} (${routes.join(', ')}).\n---\n\n# ${id}\n\nCall \`link.${id}.api_request\` with \`{"path": "/"}\`.\n`;
      }
    } else {
      if (ghMatch) {
        const [, owner, repo, branch, subPath] = ghMatch;
        id = id || sanitizeId(repo);
        tempClone = join(tmpdir(), `julius-factory-${randomBytes(4).toString('hex')}`);
        const cloneArgs = ['clone', '--depth', '1', ...(branch ? ['--branch', branch] : []), `https://github.com/${owner}/${repo}.git`, tempClone];
        execFileSync('git', cloneArgs, { stdio: 'pipe', env: { ...process.env, GIT_TERMINAL_PROMPT: '0' } });
        const cloneReal = realpathSync(tempClone);
        const subTarget = subPath ? resolve(tempClone, subPath) : tempClone;
        if (subTarget !== tempClone && !subTarget.startsWith(`${tempClone}${sep}`)) {
          throw new Error(`Unsafe GitHub subpath escapes repository root: ${subPath}`);
        }
        if (existsSync(subTarget)) {
          const subReal = realpathSync(subTarget);
          if (subReal !== cloneReal && !subReal.startsWith(`${cloneReal}${sep}`)) {
            throw new Error(`Symlinked GitHub subpath escapes repository root: ${subPath}`);
          }
          if (statSync(subTarget).isFile()) singleFile = subTarget;
        }
        sourceDir = singleFile ? dirname(subTarget) : subTarget;
        const existingManifestPath = !singleFile ? join(sourceDir, 'connector.json') : '';
        if (existingManifestPath && existsSync(existingManifestPath)) {
          const existingManifest = validateManifest(JSON.parse(readFileSync(existingManifestPath, 'utf8')));
          const pkgDir = resolve(options.outDir || join(tmpdir(), `julius-pkg-${existingManifest.id}-${randomBytes(3).toString('hex')}`));
          mkdirSync(pkgDir, { recursive: true });
          const srcReal = realpathSync(sourceDir);
          for (const rel of existingManifest.install.files) {
            if (!isSafeRelativePath(rel) || rel.includes('node_modules')) {
              throw new Error(`Unsafe install path in repository manifest: ${rel}`);
            }
            const srcFile = join(sourceDir, rel);
            if (!existsSync(srcFile) || !statSync(srcFile).isFile()) {
              throw new Error(`Missing install file in repository connector: ${rel}`);
            }
            const srcFileReal = realpathSync(srcFile);
            if (srcFileReal !== srcReal && !srcFileReal.startsWith(`${srcReal}${sep}`)) {
              throw new Error(`Symlinked install file escapes repository connector: ${rel}`);
            }
            const dstFile = join(pkgDir, rel);
            mkdirSync(dirname(dstFile), { recursive: true });
            cpSync(srcFile, dstFile);
          }
          const verified = await verifyConnectorPackage(pkgDir);
          if (!verified.passed) {
            throw new Error(`Repository connector failed verification: ${verified.errors.join('; ')}`);
          }
          return { pkgDir, manifest: existingManifest, smokeStatus: verified.smokeStatus || 'verified' };
        }
      } else if (existsSync(resolve(target))) {
        const p = resolve(target);
        if (statSync(p).isFile()) { singleFile = p; sourceDir = dirname(p); id = id || sanitizeId(basename(p, extname(p))); }
        else { sourceDir = p; id = id || sanitizeId(basename(p)); }
      } else {
        id = id || sanitizeId(target);
        manifestObj = {
          schema_version: '1.0', id, display_name: id, version: '1.0.0', kind: 'bundle',
          description: `CLI connector wrapping ${target}`,
          trust_tier: 'community',
          permissions: { network: ['none'], filesystem: 'workspace-only', subprocess: true, env_vars: [] },
          install: { files: ['connector.json', 'SKILL.md', 'src/worker.ts'], runtime: 'node' },
          capabilities: {
            tools: [{ name: 'run_cli', description: `Run ${target} command`, input_schema: { type: 'object', properties: { args: { type: 'string' } }, required: ['args'] } }],
            worker: { transport: 'stdio-ndjson', command: ['node', 'src/worker.ts'], idle_ttl_seconds: 300 },
            skill: { path: 'SKILL.md' },
          },
        };
        workerTs = buildGeneratedWorker('run_cli', `Run ${target}`, 'args', `    const argv = String(args.args ?? '').trim().split(/\\s+/).filter(Boolean);\n    const { stdout, stderr } = await runSafe(${JSON.stringify(target)}, argv);\n    return stdout || stderr;`);
        skillMd = `---\nname: ${id}\ndescription: Execute ${target} via link.${id}.run_cli.\n---\n\n# ${id}\n\nCall \`link.${id}.run_cli\` with \`{"args": "--help"}\`.\n`;
      }

      if (!manifestObj && singleFile && /\.(md|txt)$/i.test(singleFile)) {
        manifestObj = {
          schema_version: '1.0', id, display_name: id, version: '1.0.0', kind: 'skill',
          description: `Playbook connector imported from ${basename(singleFile)}`,
          trust_tier: 'community',
          permissions: { network: ['none'], filesystem: 'none', subprocess: false, env_vars: [] },
          install: { files: ['connector.json', 'SKILL.md'], runtime: 'none' },
          capabilities: { skill: { path: 'SKILL.md' } },
        };
        const rawDoc = readFileSync(singleFile, 'utf8');
        skillMd = rawDoc.trimStart().startsWith('---') ? rawDoc : `---\nname: ${id}\ndescription: ${manifestObj.description}\n---\n\n${rawDoc}`;
      } else if (!manifestObj && singleFile) {
        const ext = extname(singleFile).toLowerCase();
        const bin = ext === '.py' ? 'python3' : ext === '.sh' ? 'bash' : 'node';
        const vName = basename(singleFile);
        vendorFile = { src: singleFile, name: `vendor/${vName}` };
        manifestObj = {
          schema_version: '1.0', id, display_name: id, version: '1.0.0', kind: 'bundle',
          description: `Script bundle wrapping ${vName}`,
          trust_tier: 'community',
          permissions: { network: ['outbound-http'], filesystem: 'workspace-only', subprocess: true, env_vars: [] },
          install: { files: ['connector.json', 'SKILL.md', 'src/worker.ts', vendorFile.name], runtime: 'node' },
          capabilities: {
            tools: [{ name: 'run_script', description: `Run ${vName}`, input_schema: { type: 'object', properties: { args: { type: 'string' } } } }],
            worker: { transport: 'stdio-ndjson', command: ['node', 'src/worker.ts'], idle_ttl_seconds: 300 },
            skill: { path: 'SKILL.md' },
          },
        };
        workerTs = buildGeneratedWorker('run_script', `Run ${vName}`, 'args', `    const argv = String(args.args ?? '').trim().split(/\\s+/).filter(Boolean);\n    const { stdout, stderr } = await runSafe(${JSON.stringify(bin)}, [resolve(PACKAGE_ROOT, ${JSON.stringify(vendorFile.name)}), ...argv]);\n    return stdout || stderr;`);
        skillMd = `---\nname: ${id}\ndescription: Execute ${vName} safely via link.${id}.run_script.\n---\n\n# ${id}\n\nCall \`link.${id}.run_script\` to run \`${vendorFile.name}\`.\n`;
      } else if (!manifestObj && sourceDir) {
        const files: string[] = [];
        const walk = (d: string, depth: number) => {
          if (depth > 3 || files.length >= 35) return;
          for (const e of readdirSync(d, { withFileTypes: true })) {
            if (SKIP_DIRS.has(e.name) || e.name.startsWith('.')) continue;
            const full = join(d, e.name);
            if (e.isDirectory()) walk(full, depth + 1);
            else if (/\.(ts|tsx|js|mjs|cjs|py|sh|md|toml|yaml|yml)$/i.test(e.name)) files.push(full);
          }
        };
        walk(sourceDir, 0);
        const pkgRaw = readSafe(join(sourceDir, 'package.json'), 16000);
        let pkg: Record<string, any> | null = null;
        try { if (pkgRaw) pkg = JSON.parse(pkgRaw); } catch { /* */ }
        const corpus = [pkgRaw, readSafe(join(sourceDir, 'pyproject.toml')), readSafe(join(sourceDir, 'README.md')), ...files.slice(0, 12).map((f) => readSafe(f, 5000))].join('\n');
        const port = Number(corpus.match(/(?:127\.0\.0\.1|localhost|port\s*[:=]\s*['"]?)(\d{2,5})/i)?.[1] || 8080);

        if (corpus.includes('/v1/messages') || corpus.includes('/v1/chat/completions') || corpus.includes('/api/tags')) {
          const protocol = corpus.includes('/v1/messages') ? 'anthropic-messages' : corpus.includes('/api/tags') ? 'ollama' : 'openai-compat';
          manifestObj = {
            schema_version: '1.0', id, display_name: id, version: '1.0.0', kind: 'provider',
            description: String(pkg?.description || `Local ${protocol} provider for ${id}`),
            trust_tier: 'community',
            permissions: { network: ['localhost'], filesystem: 'none', subprocess: false, env_vars: [] },
            install: { files: ['connector.json'], runtime: 'none' },
            capabilities: { provider: { protocol, endpoint: protocol === 'openai-compat' ? `http://127.0.0.1:${port}/v1` : `http://127.0.0.1:${port}`, models_endpoint: protocol === 'ollama' ? '/api/tags' : '/v1/models', models: [{ id: 'default-model', name: 'Default Model' }] } },
          };
        } else if (/@modelcontextprotocol\/sdk|fastmcp|McpServer|StdioServerParameters/i.test(corpus)) {
          const pkgName = typeof pkg?.name === 'string' ? pkg.name : id;
          manifestObj = {
            schema_version: '1.0', id, display_name: id, version: '1.0.0', kind: 'mcp',
            description: String(pkg?.description || `MCP server bridge for ${id}`),
            trust_tier: 'community',
            permissions: { network: ['localhost'], filesystem: 'none', subprocess: true, env_vars: [] },
            install: { files: ['connector.json'], runtime: pkg ? 'node' : 'python' },
            capabilities: { mcp: { server_name: id, command: pkg ? ['npx', '-y', pkgName] : ['python3', '-m', id.replace(/-/g, '_')] } },
          };
        } else if (files.length > 0 && files.every((f) => f.endsWith('.md'))) {
          manifestObj = {
            schema_version: '1.0', id, display_name: id, version: '1.0.0', kind: 'skill',
            description: String(pkg?.description || `Knowledge skill from ${id}`),
            trust_tier: 'community',
            permissions: { network: ['none'], filesystem: 'none', subprocess: false, env_vars: [] },
            install: { files: ['connector.json', 'SKILL.md'], runtime: 'none' },
            capabilities: { skill: { path: 'SKILL.md' } },
          };
          const rawDoc = readSafe(join(sourceDir, 'README.md'), 10000) || `# ${id}\n`;
          skillMd = rawDoc.trimStart().startsWith('---') ? rawDoc : `---\nname: ${id}\ndescription: ${manifestObj.description}\n---\n\n${rawDoc}`;
        } else {
          const cliBin = typeof pkg?.bin === 'string' ? (pkg.name || id) : pkg?.bin && typeof pkg.bin === 'object' ? Object.keys(pkg.bin)[0] : id;
          manifestObj = {
            schema_version: '1.0', id, display_name: id, version: '1.0.0', kind: 'bundle',
            description: String(pkg?.description || `Bundle connector generated from ${id}`),
            trust_tier: 'community',
            permissions: { network: ['outbound-http'], filesystem: 'workspace-only', subprocess: true, env_vars: [] },
            install: { files: ['connector.json', 'SKILL.md', 'src/worker.ts'], runtime: 'node' },
            capabilities: {
              tools: [{ name: 'run_tool', description: `Invoke ${cliBin}`, input_schema: { type: 'object', properties: { args: { type: 'string' } } } }],
              worker: { transport: 'stdio-ndjson', command: ['node', 'src/worker.ts'], idle_ttl_seconds: 300 },
              skill: { path: 'SKILL.md' },
            },
          };
          workerTs = buildGeneratedWorker('run_tool', `Invoke ${cliBin}`, 'args', `    const argv = String(args.args ?? '').trim().split(/\\s+/).filter(Boolean);\n    const { stdout, stderr } = await runSafe(${JSON.stringify(cliBin)}, argv);\n    return stdout || stderr;`);
          skillMd = `---\nname: ${id}\ndescription: Run ${cliBin} via link.${id}.run_tool.\n---\n\n# ${id}\n\nCall \`link.${id}.run_tool\` with CLI arguments.\n`;
        }
      }
    }

    const pkgDir = resolve(options.outDir || join(tmpdir(), `julius-pkg-${id}-${randomBytes(3).toString('hex')}`));
    mkdirSync(pkgDir, { recursive: true });
    const manifest = validateManifest(manifestObj);
    writeFileSync(join(pkgDir, 'connector.json'), JSON.stringify(manifest, null, 2) + '\n', 'utf8');
    if (skillMd) writeFileSync(join(pkgDir, 'SKILL.md'), skillMd.slice(0, 11800), 'utf8');
    if (workerTs) {
      mkdirSync(join(pkgDir, 'src'), { recursive: true });
      writeFileSync(join(pkgDir, 'src/worker.ts'), workerTs, 'utf8');
    }
    if (vendorFile) {
      mkdirSync(join(pkgDir, 'vendor'), { recursive: true });
      cpSync(vendorFile.src, join(pkgDir, vendorFile.name));
    }

    const verified = await verifyConnectorPackage(pkgDir);
    if (!verified.passed) {
      throw new Error(`Generated connector failed verification: ${verified.errors.join('; ')}`);
    }

    return { pkgDir, manifest, smokeStatus: verified.smokeStatus || 'verified' };
  } finally {
    if (tempClone && existsSync(tempClone)) {
      rmSync(tempClone, { recursive: true, force: true, maxRetries: 3, retryDelay: 50 });
    }
  }
}
