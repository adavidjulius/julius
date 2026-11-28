import { EventEmitter } from 'node:events';
import { spawn, execFile, type ChildProcess } from 'node:child_process';
import { createInterface, type Interface as ReadlineInterface } from 'node:readline';
import { resolve, dirname, delimiter, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { existsSync } from 'node:fs';
import { homedir } from 'node:os';

export function isValidPythonCandidate(cand: string): boolean {
  if (!cand || !existsSync(cand)) {
    return false;
  }
  const norm = cand.replace(/\\/g, '/').toLowerCase();
  if (norm.includes('/.venv/') || norm.includes('/venv/')) {
    const venvRoot = resolve(dirname(cand), '..');
    if (!existsSync(join(venvRoot, 'pyvenv.cfg'))) {
      return false;
    }
  }
  return true;
}
import type {
  // Import or destructure parameter JuliusBridgeEvent
  JuliusBridgeEvent,
  // Import or destructure parameter ModelOption
  ModelOption,
  // Import or destructure parameter IPCReadyPayload
  IPCReadyPayload,
  // Import or destructure parameter IPCPromptFinishedPayload
  IPCPromptFinishedPayload,
  IPCSystemReportPayload,
  AttachmentItem,
} from '../types.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = dirname(__filename);

export interface AgentBridgeOptions {
  pythonPath?: string;
  scriptPath?: string;
  workspaceDir?: string;
  initialModel?: string;
  acceptMode?: boolean;
}

export declare interface AgentBridge {
  on(event: 'ready', listener: (payload: IPCReadyPayload) => void): this;
  on(event: 'bridge_event', listener: (event: JuliusBridgeEvent) => void): this;
  on(event: 'status_update', listener: (status: string) => void): this;
  on(event: 'model_switched', listener: (model: string) => void): this;
  on(event: 'mode_switched', listener: (mode: string) => void): this;
  on(event: 'models_list', listener: (data: { models: ModelOption[]; active_model: string }) => void): this;
  on(event: 'models_updated', listener: (data: { models: ModelOption[]; active_model: string }) => void): this;
  on(event: 'prompt_finished', listener: (payload: IPCPromptFinishedPayload) => void): this;
  on(event: 'confirmation_ack', listener: (data: { allow: boolean }) => void): this;
  on(event: 'question_ack', listener: (data: { answer: string }) => void): this;
  on(event: 'action_cancelled', listener: () => void): this;
  on(event: 'pong', listener: (timestamp: number) => void): this;
  on(event: 'system_report', listener: (payload: IPCSystemReportPayload) => void): this;
  on(event: 'task_waited', listener: (data: { task_id: string; success: boolean; output: string; data?: unknown }) => void): this;
  on(event: 'session_cleared', listener: () => void): this;
  on(event: 'error', listener: (err: Error) => void): this;
  on(event: 'close', listener: (code: number | null) => void): this;
}

export class AgentBridge extends EventEmitter {
  public static activeInstance: AgentBridge | null = null;
  private proc: ChildProcess | null = null;
  private rl: ReadlineInterface | null = null;
  private isReady = false;
  private isClosing = false;
  private stderrTail = '';
  private readyPromise: Promise<IPCReadyPayload>;
  private readyResolver!: (payload: IPCReadyPayload) => void;
  private readyRejecter!: (err: Error) => void;
  private options: AgentBridgeOptions;

  constructor(options: AgentBridgeOptions = {}) {
    super();
    this.options = options;
    AgentBridge.activeInstance = this;
    this.readyPromise = new Promise((res, rej) => {
      this.readyResolver = res;
      this.readyRejecter = rej;
    });
  }

  private resolvePythonExecutable(): string {
    if (this.options.pythonPath && isValidPythonCandidate(this.options.pythonPath)) {
      return this.options.pythonPath;
    }

    if (process.env.JULIUS_PYTHON_EXE && isValidPythonCandidate(process.env.JULIUS_PYTHON_EXE)) {
      return process.env.JULIUS_PYTHON_EXE;
    }

    const isWin = process.platform === 'win32';
    const venvRel = isWin ? join('.venv', 'Scripts', 'python.exe') : join('.venv', 'bin', 'python');
    const envRel = isWin ? join('Scripts', 'python.exe') : join('bin', 'python');
    const home = homedir() || process.env.HOME || process.env.USERPROFILE || '';

    // Try explicit venv paths (validated with pyvenv.cfg check)
    const candidates = [
      process.env.JULIUS_REPO_ROOT ? resolve(process.env.JULIUS_REPO_ROOT, venvRel) : '',
      resolve(__dirname, '../../../../', venvRel),
      this.options.workspaceDir ? resolve(this.options.workspaceDir, venvRel) : '',
      resolve(process.cwd(), venvRel),
      resolve(process.cwd(), 'Julius', venvRel),
      process.env.VIRTUAL_ENV ? resolve(process.env.VIRTUAL_ENV, envRel) : '',
      home ? join(home, '.julius', 'app', venvRel) : '',
      ...(isWin ? [] : ['/opt/homebrew/bin/python3', '/usr/local/bin/python3']),
    ].filter(Boolean);

    for (const cand of candidates) {
      if (isValidPythonCandidate(cand)) {
        return cand;
      }
    }

    return isWin ? 'python' : 'python3';
  }

  private resolveScriptPath(): string {
    if (this.options.scriptPath && existsSync(this.options.scriptPath)) {
      return this.options.scriptPath;
    }

    const defaultScript = resolve(__dirname, '../../../bridge/agent_ipc.py');
    return defaultScript;
  }

  public async start(): Promise<IPCReadyPayload> {
    const pythonExe = this.resolvePythonExecutable();
    const script = this.resolveScriptPath();
    // Resolve workspace to an absolute path so each instance is unambiguously scoped
    const workspace = resolve(this.options.workspaceDir || process.cwd());

    const args = [script, '--workspace', workspace];
    if (this.options.initialModel) {
      args.push('--model', this.options.initialModel);
    }
    if (this.options.acceptMode) {
      args.push('--accept');
    }

    const repoRoot = process.env.JULIUS_REPO_ROOT || resolve(__dirname, '../../../..');
    const currentPythonPath = process.env.PYTHONPATH || '';
    const injectedPythonPath = currentPythonPath ? `${repoRoot}${delimiter}${currentPythonPath}` : repoRoot;

    this.proc = spawn(pythonExe, args, {
      cwd: workspace,
      stdio: ['pipe', 'pipe', 'pipe'],
      shell: process.platform === 'win32' && /\.(bat|cmd)$/i.test(pythonExe),
      windowsHide: true,
      env: {
        ...process.env,
        PYTHONIOENCODING: 'utf-8',
        PYTHONUNBUFFERED: '1',
        PYTHONPATH: injectedPythonPath,
      },
    });

    if (!this.proc.stdout || !this.proc.stdin) {
      throw new Error('Failed to spawn Python process with stdio pipes');
    }

    this.rl = createInterface({
      input: this.proc.stdout,
      terminal: false,
    });

    this.rl.on('line', (line: string) => {
      const trimmed = line.trim();
      if (!trimmed) return;

      try {
        const msg = JSON.parse(trimmed);
        this.handleIncomingMessage(msg);
      } catch (err) {
        if (
          trimmed.includes('Traceback (most recent call last):') ||
          trimmed.includes('Error:') ||
          trimmed.includes('Exception:')
        ) {
          this.stderrTail = (this.stderrTail + '\n' + trimmed).slice(-4096);
        }
      }
    });

    this.proc.stderr?.on('data', (chunk: Buffer) => {
      const text = chunk.toString();
      this.stderrTail = (this.stderrTail + text).slice(-4096);
    });

    this.proc.on('error', (err: Error) => {
      if (!this.isReady) {
        this.readyRejecter(err);
      }
      this.emit('error', err);
    });

    this.proc.on('close', (code: number | null) => {
      if (!this.isReady) {
        const errMsg = this.stderrTail.trim() || `Agent process exited with code ${code} before becoming ready`;
        const err = new Error(errMsg);
        this.readyRejecter(err);
        this.emit('error', err);
      } else if (!this.isClosing) {
        const errMsg = this.stderrTail.trim() || `Agent backend exited unexpectedly (code ${code ?? 'unknown'})`;
        this.emit('error', new Error(errMsg));
      }
      this.isReady = false;
      this.proc = null;
      this.emit('close', code);
    });

    return this.readyPromise;
  }

  private handleIncomingMessage(msg: Record<string, unknown>): void {
    const type = msg.type as string;

    switch (type) {
      case 'ready': {
        this.isReady = true;
        const payload: IPCReadyPayload = {
          active_model: (msg.active_model as string) || '',
          theme: (msg.theme as string) || 'dark',
          models: (msg.models as ModelOption[]) || [],
          pid: (msg.pid as number) || 0,
          accept_mode: typeof msg.accept_mode === 'boolean' ? msg.accept_mode : undefined,
        };
        this.readyResolver(payload);
        this.emit('ready', payload);
        break;
      }

      case 'bridge_event': {
        const event = msg.event as JuliusBridgeEvent;
        this.emit('bridge_event', event);
        break;
      }

      case 'status_update': {
        const status = (msg.status as string) || '';
        this.emit('status_update', status);
        break;
      }

      case 'model_switched': {
        const model = (msg.model as string) || '';
        this.emit('model_switched', model);
        break;
      }

      case 'models_list': {
        this.emit('models_list', {
          models: (msg.models as ModelOption[]) || [],
          active_model: (msg.active_model as string) || '',
        });
        break;
      }

      case 'models_updated': {
        this.emit('models_updated', {
          models: (msg.models as ModelOption[]) || [],
          active_model: (msg.active_model as string) || '',
        });
        break;
      }

      case 'prompt_finished': {
        const payload: IPCPromptFinishedPayload = {
          success: Boolean(msg.success),
          cancelled: Boolean(msg.cancelled),
          error: (msg.error as string) || undefined,
          stop_reason: (msg.stop_reason as string) || undefined,
        };
        this.emit('prompt_finished', payload);
        break;
      }

      case 'confirmation_ack': {
        this.emit('confirmation_ack', { allow: Boolean(msg.allow) });
        break;
      }

      case 'question_ack': {
        this.emit('question_ack', { answer: String(msg.answer || '') });
        break;
      }

      case 'action_cancelled': {
        this.emit('action_cancelled');
        break;
      }

      case 'pong': {
        this.emit('pong', Number(msg.timestamp || Date.now()));
        break;
      }

      case 'system_report': {
        this.emit('system_report', {
          command: String(msg.command || ''),
          report: String(msg.report || ''),
          toast: msg.toast ? String(msg.toast) : undefined,
        });
        break;
      }

      case 'session_cleared': {
        this.emit('session_cleared');
        break;
      }

      case 'task_waited': {
        this.emit('task_waited', {
          task_id: String(msg.task_id || ''),
          success: Boolean(msg.success),
          output: String(msg.output || ''),
          data: msg.data,
        });
        break;
      }

      case 'mode_switched': {
        this.emit('mode_switched', String(msg.mode || 'auto'));
        break;
      }

      case 'terminal_chunk':
      case 'command_streaming_finished':
      case 'process_lifecycle':
      case 'process_detached':
      case 'detached_status':
      case 'detached_output':
      case 'detached_terminated':
      case 'detached_reaped': {
        this.emit(type, msg);
        break;
      }

      default:
        // Ignore unhandled event types gracefully
        break;
    }
  }

  public static sendIpcMessage(msg: Record<string, unknown>): void {
    if (AgentBridge.activeInstance) {
      AgentBridge.activeInstance.sendIpcMessage(msg);
    }
  }

  public sendIpcMessage(msg: Record<string, unknown>): void {
    if (msg.type === 'switch_mode' && typeof msg.mode === 'string') {
      this.setMode(msg.mode);
    } else {
      this.sendCommand(msg);
    }
  }

  public isConnected(): boolean {
    return Boolean(this.isReady && this.proc && this.proc.stdin && this.proc.stdin.writable);
  }

  public sendCommand(cmd: Record<string, unknown>): void {
    if (!this.isConnected()) {
      const tail = this.stderrTail.trim();
      const detail = tail ? `: ${tail.split(/\r?\n/).slice(-4).join('\n')}` : '';
      const err = new Error(detail ? `Backend Error: ${detail}` : 'IPC Bridge is not connected to Python backend');
      this.emit('error', err);
      return;
    }

    const payload = JSON.stringify(cmd) + '\n';
    try {
      this.proc!.stdin!.write(payload);
    } catch (err) {
      this.emit('error', err instanceof Error ? err : new Error(String(err)));
    }
  }

  public submitPrompt(prompt: string, attachments?: AttachmentItem[]): void {
    this.sendCommand({ action: 'submit_prompt', prompt, attachments: attachments && attachments.length > 0 ? attachments : undefined });
  }

  public confirmAction(allow: boolean, alwaysAllow: boolean = false): void {
    this.sendCommand({ action: 'confirm_action', allow, always_allow: alwaysAllow });
  }

  public answerQuestion(answer: string): void {
    this.sendCommand({ action: 'answer_question', answer });
  }

  public sendInput(input: string): void {
    this.answerQuestion(input);
  }

  public clearSession(): void {
    this.sendCommand({ action: 'clear' });
  }

  public setMode(mode: string): void {
    this.sendCommand({ action: 'set_mode', mode });
  }

  public undo(): void {
    this.sendCommand({ action: 'undo' });
  }

  public doctor(): void {
    this.sendCommand({ action: 'doctor' });
  }

  public context(): void {
    this.sendCommand({ action: 'context' });
  }

  public cost(): void {
    this.sendCommand({ action: 'cost' });
  }

  public compact(): void {
    this.sendCommand({ action: 'compact' });
  }

  public switchModel(model: string): Promise<string> {
    return new Promise((resolve) => {
      const handler = (newModel: string) => {
        this.off('model_switched', handler);
        resolve(newModel);
      };
      this.on('model_switched', handler);
      this.sendCommand({ action: 'switch_model', model });
    });
  }

  public reloadConnectors(): void {
    this.sendCommand({ action: 'reload_connectors' });
  }

  public getModels(): Promise<{ models: ModelOption[]; active_model: string }> {
    return new Promise((resolve) => {
      const handler = (data: { models: ModelOption[]; active_model: string }) => {
        this.off('models_list', handler);
        resolve(data);
      };
      this.on('models_list', handler);
      this.sendCommand({ action: 'get_models' });
    });
  }

  public ping(): Promise<number> {
    return new Promise((resolve) => {
      const handler = (timestamp: number) => {
        this.off('pong', handler);
        resolve(timestamp);
      };
      this.on('pong', handler);
      this.sendCommand({ action: 'ping' });
    });
  }

  public taskWait(taskId?: string, timeout: number = 60): Promise<{ task_id: string; success: boolean; output: string; data?: unknown }> {
    return new Promise((resolve) => {
      const handler = (data: { task_id: string; success: boolean; output: string; data?: unknown }) => {
        this.off('task_waited', handler);
        resolve(data);
      };
      this.on('task_waited', handler);
      this.sendCommand({ action: 'task_wait', task_id: taskId, timeout });
    });
  }

  public cancelAction(): void {
    this.sendCommand({ action: 'cancel_action' });
  }

  public async close(): Promise<void> {
    this.isClosing = true;
    const proc = this.proc;
    if (proc && proc.stdin && proc.stdin.writable) {
      try {
        this.sendCommand({ action: 'exit' });
        proc.stdin.end();
      } catch {
        // Ignore write failures during exit
      }
    }

    if (proc && proc.exitCode === null && !proc.killed) {
      await new Promise<void>((resolveExit) => {
        const timer = setTimeout(() => {
          proc.removeListener('exit', onExit);
          resolveExit();
        }, 500);
        const onExit = () => {
          clearTimeout(timer);
          resolveExit();
        };
        proc.once('exit', onExit);
      });
    }

    if (this.rl) {
      this.rl.close();
      this.rl = null;
    }

    if (proc) {
      if (proc.exitCode === null && !proc.killed) {
        if (process.platform === 'win32' && proc.pid) {
          execFile('taskkill', ['/pid', String(proc.pid), '/T', '/F'], () => {});
        } else {
          try {
            proc.kill('SIGTERM');
          } catch {
            // Process already exited
          }
        }
      }
      this.proc = null;
    }

    this.isReady = false;
  }
}

