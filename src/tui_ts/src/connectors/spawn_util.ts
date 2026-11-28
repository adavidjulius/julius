import { existsSync, readFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { isValidPythonCandidate } from '../bridge/AgentBridge.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);

const WINDOWS_CMD_BINS = new Set(['npm', 'npx', 'pnpm', 'yarn', 'tsx']);

export function resolveTsxEsmLoader(installDir?: string): string | null {
  const candidates = [
    ...(installDir ? [join(installDir, 'node_modules/tsx/dist/esm/index.mjs')] : []),
    resolve(__dirname, '../../node_modules/tsx/dist/esm/index.mjs'),
    resolve(process.cwd(), 'node_modules/tsx/dist/esm/index.mjs'),
    resolve(process.cwd(), 'src/tui_ts/node_modules/tsx/dist/esm/index.mjs'),
  ];
  for (const c of candidates) {
    if (existsSync(c)) return c;
  }
  return null;
}

export function resolveTsxCli(installDir?: string): string | null {
  const candidates = [
    ...(installDir ? [join(installDir, 'node_modules/tsx/dist/cli.mjs')] : []),
    resolve(__dirname, '../../node_modules/tsx/dist/cli.mjs'),
    resolve(process.cwd(), 'node_modules/tsx/dist/cli.mjs'),
    resolve(process.cwd(), 'src/tui_ts/node_modules/tsx/dist/cli.mjs'),
  ];
  for (const c of candidates) {
    if (existsSync(c)) return c;
  }
  return null;
}

export function resolvePythonBin(rawBin: string, installDir?: string): string {
  const envPy = process.env.JULIUS_PYTHON_EXE;
  if (envPy && isValidPythonCandidate(envPy)) return envPy;
  const isWin = process.platform === 'win32';
  const venvRel = isWin ? '.venv/Scripts/python.exe' : '.venv/bin/python';
  const repoRoot = process.env.JULIUS_REPO_ROOT;
  const candidates = [
    ...(installDir ? [join(installDir, venvRel)] : []),
    ...(repoRoot ? [resolve(repoRoot, venvRel)] : []),
    resolve(__dirname, '../../../..', venvRel),
    resolve(process.cwd(), venvRel),
  ];
  for (const c of candidates) {
    if (isValidPythonCandidate(c)) return c;
  }
  return rawBin;
}

export function loadConnectorEnv(): Record<string, string> {
  const merged: Record<string, string> = {};
  const juliusHome = process.env.JULIUS_HOME || join(homedir(), '.julius');
  const envPath = join(juliusHome, '.env');
  if (existsSync(envPath)) {
    try {
      const content = readFileSync(envPath, 'utf8');
      for (const rawLine of content.split(/\r?\n/)) {
        const line = rawLine.trim();
        if (!line || line.startsWith('#')) continue;
        const eqIdx = line.indexOf('=');
        if (eqIdx <= 0) continue;
        const key = line.slice(0, eqIdx).trim();
        let val = line.slice(eqIdx + 1).trim();
        if (
          (val.startsWith('"') && val.endsWith('"') && val.length >= 2) ||
          (val.startsWith("'") && val.endsWith("'") && val.length >= 2)
        ) {
          val = val.slice(1, -1);
        }
        if (key && !(key in process.env)) {
          merged[key] = val;
        }
      }
    } catch {
      // Ignore malformed .env
    }
  }
  const out: Record<string, string> = { ...merged };
  for (const [k, v] of Object.entries(process.env)) {
    if (v !== undefined) out[k] = v;
  }
  const nodeDir = dirname(process.execPath);
  const pathKey = Object.keys(out).find((k) => k.toUpperCase() === 'PATH') || 'PATH';
  const currentPath = out[pathKey] || '';
  const sep = process.platform === 'win32' ? ';' : ':';
  if (!currentPath.split(sep).includes(nodeDir)) {
    out[pathKey] = currentPath ? `${nodeDir}${sep}${currentPath}` : nodeDir;
  }
  return out;
}

export function buildWorkerCommand(
  rawCmd: string[],
  installDir: string,
): { bin: string; args: string[]; useShell: boolean } {
  const [rawBin, ...rest] = rawCmd;
  if (rawBin === 'tsx') {
    const cli = resolveTsxCli(installDir);
    if (cli) {
      return {
        bin: process.execPath,
        args: [cli, ...rest],
        useShell: false,
      };
    }
  }
  if (rawBin === 'python' || rawBin === 'python3') {
    return {
      bin: resolvePythonBin(rawBin, installDir),
      args: rest,
      useShell: false,
    };
  }
  const bin = process.platform === 'win32' && WINDOWS_CMD_BINS.has(rawBin) ? `${rawBin}.cmd` : rawBin;
  if (
    (rawBin === 'node' || rawBin === process.execPath) &&
    rest.some((a) => a.endsWith('.ts') || a.endsWith('.mts')) &&
    !rest.some((a) => a.includes('tsx'))
  ) {
    const loader = resolveTsxEsmLoader(installDir);
    if (loader) {
      return {
        bin: rawBin === 'node' ? process.execPath : bin,
        args: ['--import', loader, ...rest],
        useShell: false,
      };
    }
  }
  const resolvedBin = rawBin === 'node' ? process.execPath : bin;
  return {
    bin: resolvedBin,
    args: rest,
    useShell: process.platform === 'win32' && /\.(cmd|bat)$/i.test(resolvedBin),
  };
}
