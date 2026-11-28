import { createHash } from 'node:crypto';
import { spawn, type ChildProcess } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { createInterface } from 'node:readline';
import { fileURLToPath } from 'node:url';
import { readInstalledIndex, readLockfile } from './installer.js';
import { isSafeRelativePath } from './schema.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);
const MAX_OUTPUT_CHARS = 65536;

interface PendingCall {
  resolve: (value: { ok: boolean; output: string; data?: unknown; error?: string }) => void;
  timer: NodeJS.Timeout;
}

interface ManagedWorker {
  connectorId: string;
  proc: ChildProcess;
  pending: Map<string, PendingCall>;
  idleTimer: NodeJS.Timeout | null;
  idleTtlMs: number;
  closing: boolean;
}

function resolveTsxEsmLoader(): string | null {
  const candidates = [
    resolve(__dirname, '../../node_modules/tsx/dist/esm/index.mjs'),
    resolve(process.cwd(), 'node_modules/tsx/dist/esm/index.mjs'),
    resolve(process.cwd(), 'src/tui_ts/node_modules/tsx/dist/esm/index.mjs'),
  ];
  for (const c of candidates) {
    if (existsSync(c)) return c;
  }
  return null;
}

const WINDOWS_CMD_BINS = new Set(['npm', 'npx', 'pnpm', 'yarn', 'tsx']);

function buildWorkerCommand(rawCmd: string[], installDir: string): { bin: string; args: string[] } {
  const [rawBin, ...rest] = rawCmd;
  const bin = process.platform === 'win32' && WINDOWS_CMD_BINS.has(rawBin) ? `${rawBin}.cmd` : rawBin;
  if (
    (rawBin === 'node' || rawBin === process.execPath) &&
    rest.some((a) => a.endsWith('.ts')) &&
    !rest.some((a) => a.includes('tsx'))
  ) {
    const localTsx = join(installDir, 'node_modules/tsx/dist/esm/index.mjs');
    const loader = existsSync(localTsx) ? localTsx : resolveTsxEsmLoader();
    if (loader) {
      return {
        bin: rawBin === 'node' ? process.execPath : bin,
        args: ['--import', loader, ...rest],
      };
    }
  }
  return {
    bin: rawBin === 'node' ? process.execPath : bin,
    args: rest,
  };
}

export class ConnectorWorkerHost {
  private workers = new Map<string, ManagedWorker>();
  private callCounter = 0;

  private verifyDigests(connectorId: string): void {
    const installed = readInstalledIndex();
    const lock = readLockfile();
    const rec = installed.connectors[connectorId];
    if (!rec) throw new Error(`Connector "${connectorId}" is not installed.`);
    if (!rec.enabled) throw new Error(`Connector "${connectorId}" is disabled.`);

    const expected = lock.connectors[connectorId];
    if (!expected) throw new Error(`Lockfile missing for connector "${connectorId}".`);

    for (const [relPath, expHex] of Object.entries(expected)) {
      if (!isSafeRelativePath(relPath)) {
        throw new Error(`Unsafe file path in lockfile: ${relPath}`);
      }
      const fullPath = join(rec.install_dir, relPath);
      if (!existsSync(fullPath)) {
        throw new Error(`Missing installed connector file: ${connectorId}/${relPath}`);
      }
      const actualHex = createHash('sha256').update(readFileSync(fullPath)).digest('hex');
      if (actualHex !== expHex) {
        throw new Error(`SHA-256 verification failed for ${connectorId}/${relPath}`);
      }
    }
  }

  private scheduleIdleKill(worker: ManagedWorker): void {
    if (worker.idleTimer) clearTimeout(worker.idleTimer);
    worker.idleTimer = setTimeout(() => {
      this.stopWorker(worker.connectorId);
    }, worker.idleTtlMs);
    worker.idleTimer.unref();
  }

  private getOrSpawnWorker(connectorId: string): ManagedWorker {
    const existing = this.workers.get(connectorId);
    if (existing && !existing.closing && existing.proc.exitCode === null && !existing.proc.killed) {
      this.scheduleIdleKill(existing);
      return existing;
    }

    this.verifyDigests(connectorId);
    const installed = readInstalledIndex();
    const rec = installed.connectors[connectorId];
    const workerSpec = rec.manifest.capabilities.worker;
    if (!workerSpec) {
      throw new Error(`Connector "${connectorId}" has no stdio-ndjson worker definition.`);
    }

    const { bin, args } = buildWorkerCommand(workerSpec.command, rec.install_dir);
    const proc = spawn(bin, args, {
      cwd: rec.install_dir,
      stdio: ['pipe', 'pipe', 'pipe'],
      shell: false,
      windowsHide: true,
    });

    const idleTtlMs = Math.max(10, Number(workerSpec.idle_ttl_seconds || 300)) * 1000;
    const worker: ManagedWorker = {
      connectorId,
      proc,
      pending: new Map(),
      idleTimer: null,
      idleTtlMs,
      closing: false,
    };

    if (proc.stdout) {
      const rl = createInterface({ input: proc.stdout, crlfDelay: Infinity });
      rl.on('line', (line) => {
        const trimmed = line.trim();
        if (!trimmed) return;
        try {
          const msg = JSON.parse(trimmed) as {
            id?: string;
            ok?: boolean;
            output?: unknown;
            data?: unknown;
            error?: unknown;
          };
          const reqId = String(msg.id || '');
          const pending = worker.pending.get(reqId);
          if (!pending) return;
          clearTimeout(pending.timer);
          worker.pending.delete(reqId);

          let outStr = typeof msg.output === 'string'
            ? msg.output
            : msg.output !== undefined
              ? JSON.stringify(msg.output)
              : '';
          if (outStr.length > MAX_OUTPUT_CHARS) {
            outStr = outStr.slice(0, MAX_OUTPUT_CHARS) + '\n... [truncated]';
          }
          pending.resolve({
            ok: Boolean(msg.ok),
            output: outStr,
            data: msg.data,
            error: msg.error ? String(msg.error) : undefined,
          });
        } catch {
          // Ignore malformed line
        }
      });
    }

    const rejectAll = (reason: string) => {
      if (worker.idleTimer) clearTimeout(worker.idleTimer);
      for (const [, p] of worker.pending) {
        clearTimeout(p.timer);
        p.resolve({ ok: false, output: reason, error: reason });
      }
      worker.pending.clear();
      if (this.workers.get(connectorId) === worker) {
        this.workers.delete(connectorId);
      }
    };

    proc.on('exit', (code) => {
      rejectAll(`Connector worker "${connectorId}" exited (${code ?? 'signal'})`);
    });
    proc.on('error', (err) => {
      rejectAll(`Connector worker "${connectorId}" error: ${String(err)}`);
    });

    this.workers.set(connectorId, worker);
    this.scheduleIdleKill(worker);
    return worker;
  }

  public async callTool(
    connectorId: string,
    toolName: string,
    args: Record<string, unknown>,
  ): Promise<{ ok: boolean; output: string; data?: unknown; error?: string }> {
    let worker: ManagedWorker;
    let timeoutMs = 30000;
    try {
      const installed = readInstalledIndex();
      const rec = installed.connectors[connectorId];
      const toolSpec = rec?.manifest.capabilities.tools?.find((t) => t.name === toolName);
      if (toolSpec?.timeout_ms) timeoutMs = toolSpec.timeout_ms;
      worker = this.getOrSpawnWorker(connectorId);
    } catch (err) {
      return { ok: false, output: String(err), error: String(err) };
    }

    const id = `call_${++this.callCounter}`;
    return await new Promise((resolvePromise) => {
      const timer = setTimeout(() => {
        worker.pending.delete(id);
        resolvePromise({
          ok: false,
          output: `Tool ${connectorId}.${toolName} timed out after ${timeoutMs}ms`,
          error: 'timeout',
        });
      }, timeoutMs);

      worker.pending.set(id, { resolve: resolvePromise, timer });
      try {
        worker.proc.stdin?.write(JSON.stringify({ id, method: 'call_tool', tool: toolName, args }) + '\n');
      } catch (err) {
        clearTimeout(timer);
        worker.pending.delete(id);
        resolvePromise({ ok: false, output: String(err), error: String(err) });
      }
    });
  }

  public stopWorker(connectorId: string): void {
    const worker = this.workers.get(connectorId);
    if (!worker) return;
    worker.closing = true;
    if (worker.idleTimer) clearTimeout(worker.idleTimer);
    try {
      worker.proc.stdin?.write(JSON.stringify({ id: 'shutdown', method: 'shutdown' }) + '\n');
      worker.proc.stdin?.end();
    } catch {
      // ignore
    }
    setTimeout(() => {
      if (worker.proc.exitCode === null && !worker.proc.killed) {
        if (process.platform === 'win32' && worker.proc.pid) {
          spawn('taskkill', ['/pid', String(worker.proc.pid), '/T', '/F'], {
            stdio: 'ignore',
            windowsHide: true,
          });
        } else {
          try {
            worker.proc.kill('SIGTERM');
          } catch {
            // already dead
          }
        }
      }
    }, 250).unref();
    this.workers.delete(connectorId);
  }

  public stopAll(): void {
    for (const id of [...this.workers.keys()]) {
      this.stopWorker(id);
    }
  }
}

async function runDaemonHost(): Promise<void> {
  const host = new ConnectorWorkerHost();
  const rl = createInterface({ input: process.stdin, crlfDelay: Infinity });

  const shutdown = () => {
    host.stopAll();
    process.exit(0);
  };
  process.once('SIGINT', shutdown);
  process.once('SIGTERM', shutdown);

  rl.on('line', async (line) => {
    const trimmed = line.trim();
    if (!trimmed) return;
    try {
      const msg = JSON.parse(trimmed) as {
        id?: string;
        action?: string;
        connector_id?: string;
        tool?: string;
        args?: Record<string, unknown>;
      };
      const reqId = String(msg.id || '');
      if (msg.action === 'shutdown') {
        process.stdout.write(JSON.stringify({ id: reqId, ok: true, output: 'shutdown' }) + '\n');
        shutdown();
        return;
      }
      if (msg.action === 'call_tool') {
        const res = await host.callTool(String(msg.connector_id || ''), String(msg.tool || ''), msg.args || {});
        process.stdout.write(JSON.stringify({ id: reqId, ...res }) + '\n');
        return;
      }
      process.stdout.write(JSON.stringify({ id: reqId, ok: false, error: `Unknown host action: ${String(msg.action)}` }) + '\n');
    } catch (err) {
      process.stdout.write(JSON.stringify({ id: '', ok: false, error: String(err) }) + '\n');
    }
  });
}

const isMain = process.argv[1] && resolve(process.argv[1]) === __filename;
if (isMain && process.argv.includes('--serve')) {
  runDaemonHost().catch((err) => {
    console.error(String(err));
    process.exit(1);
  });
}
