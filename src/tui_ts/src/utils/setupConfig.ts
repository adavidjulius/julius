import { existsSync, readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { resolve, join } from 'node:path';
import { homedir, platform, arch } from 'node:os';

export type KeyProbeStatus = 'idle' | 'verifying' | 'valid' | 'invalid' | 'unknown';

export interface ProviderItem {
  id: string;
  name: string;
  subtitle: string;
  envVar: string;
  modelId: string;
  url: string;
  requiresKey: boolean;
}

export const SETUP_PROVIDERS: readonly ProviderItem[] = [
  {
    id: 'nvidia',
    name: 'NVIDIA Nemotron 550B',
    subtitle: 'Free · 1,000 credits · Recommended',
    envVar: 'NVIDIA_API_KEY',
    modelId: 'nvidia/nemotron-3-ultra-550b-a55b',
    url: 'https://build.nvidia.com/explore/discover',
    requiresKey: true,
  },
  {
    id: 'anthropic',
    name: 'Anthropic API',
    subtitle: 'Official Messages API (ANTHROPIC_API_KEY)',
    envVar: 'ANTHROPIC_API_KEY',
    modelId: 'anthropic',
    url: 'https://console.anthropic.com/keys',
    requiresKey: true,
  },
  {
    id: 'openai',
    name: 'OpenAI ChatGPT',
    subtitle: 'gpt-4o / o3-mini',
    envVar: 'OPENAI_API_KEY',
    modelId: 'gpt-4o',
    url: 'https://platform.openai.com/api-keys',
    requiresKey: true,
  },
  {
    id: 'deepseek',
    name: 'DeepSeek',
    subtitle: 'deepseek-chat / deepseek-reasoner',
    envVar: 'DEEPSEEK_API_KEY',
    modelId: 'deepseek-chat',
    url: 'https://platform.deepseek.com/api_keys',
    requiresKey: true,
  },
  {
    id: 'gemini',
    name: 'Google AI API',
    subtitle: 'Official Generative API (GEMINI_API_KEY)',
    envVar: 'GEMINI_API_KEY',
    modelId: 'gemini',
    url: 'https://aistudio.google.com/app/apikey',
    requiresKey: true,
  },
  {
    id: 'xai',
    name: 'xAI Grok',
    subtitle: 'grok-2 / grok-3',
    envVar: 'XAI_API_KEY',
    modelId: 'grok-2',
    url: 'https://console.x.ai/',
    requiresKey: true,
  },
  {
    id: 'ollama',
    name: 'Local Ollama',
    subtitle: '100% Private Offline · No API key needed',
    envVar: '',
    modelId: 'ollama',
    url: '',
    requiresKey: false,
  },
  {
    id: 'skip',
    name: 'Skip setup',
    subtitle: 'Configure .env manually later',
    envVar: '',
    modelId: '',
    url: '',
    requiresKey: false,
  },
];

/** Read active keys from .env files or process.env */
export function readExistingEnvKey(envVar: string, workspaceDir?: string): string | null {
  if (!envVar) return null;
  const repoRoot = process.env.JULIUS_REPO_ROOT;
  const candidates = [
    workspaceDir ? resolve(workspaceDir, '.env') : resolve(process.cwd(), '.env'),
    join(homedir(), '.julius', '.env'),
    join(homedir(), '.Julius', '.env'),
    ...(repoRoot ? [resolve(repoRoot, '.env')] : []),
  ];

  const varNames = envVar === 'NVIDIA_API_KEY' ? ['NVIDIA_API_KEY', 'NVIDIA_NIM_API_KEY'] : [envVar];

  for (const envPath of candidates) {
    if (existsSync(envPath)) {
      try {
        const content = readFileSync(envPath, 'utf-8');
        const lines = content.split(/\r?\n/);
        for (const line of lines) {
          const trimmed = line.trim();
          for (const vName of varNames) {
            if (trimmed.startsWith(`${vName}=`)) {
              const raw = trimmed.slice(vName.length + 1).replace(/^["']|["']$/g, '').trim();
              if (raw && !raw.includes('YOUR_') && !raw.includes('placeholder')) {
                return raw;
              }
            }
          }
        }
      } catch {
        // Continue search
      }
    }
  }

  for (const vName of varNames) {
    const envVal = (process.env[vName] || '').trim();
    if (envVal && !envVal.includes('YOUR_') && !envVal.includes('placeholder')) {
      return envVal;
    }
  }
  return null;
}

/** Update or append key to process.env, workspace .env, ~/.julius/.env, and repo .env */
export function saveEnvKey(envVar: string, value: string, workspaceDir?: string): void {
  if (!envVar) return;
  // Immediately update current Node.js process environment so child IPC spawns inherit it without restart
  process.env[envVar] = value;

  const repoRoot = process.env.JULIUS_REPO_ROOT;
  const rawTargets = [
    workspaceDir ? resolve(workspaceDir, '.env') : resolve(process.cwd(), '.env'),
    join(homedir(), '.julius', '.env'),
    join(homedir(), '.Julius', '.env'),
    ...(repoRoot ? [resolve(repoRoot, '.env')] : []),
  ];
  const targets = Array.from(new Set(rawTargets));

  for (const envPath of targets) {
    try {
      const dir = resolve(envPath, '..');
      mkdirSync(dir, { recursive: true });

      let lines: string[] = [];
      if (existsSync(envPath)) {
        lines = readFileSync(envPath, 'utf-8').split(/\r?\n/);
      }

      let found = false;
      const newLines: string[] = [];
      for (const line of lines) {
        if (line.trim().startsWith(`${envVar}=`)) {
          newLines.push(`${envVar}=${value}`);
          found = true;
        } else {
          newLines.push(line);
        }
      }
      if (!found) {
        newLines.push(`${envVar}=${value}`);
      }
      writeFileSync(envPath, newLines.join('\n').trimEnd() + '\n', 'utf-8');
    } catch {
      // Ignore write failures in read-only folders
    }
  }
}

/** Update ~/.julius/config.toml (migrating legacy ~/.config/julius/config.toml and mirroring only if it exists) */
export function updateConfigTomlModel(modelId: string): void {
  const juliusHome = process.env.JULIUS_HOME || join(homedir(), '.julius');
  const cfgDir = juliusHome;
  const cfgPath = join(cfgDir, 'config.toml');
  const legacyPath = join(homedir(), '.config', 'julius', 'config.toml');
  try {
    mkdirSync(cfgDir, { recursive: true });

    if (!existsSync(cfgPath) && existsSync(legacyPath)) {
      writeFileSync(cfgPath, readFileSync(legacyPath, 'utf-8'), 'utf-8');
    }

    let updatedContent = '';
    if (existsSync(cfgPath)) {
      let content = readFileSync(cfgPath, 'utf-8');
      if (/^model\s*=\s*/m.test(content)) {
        content = content.replace(/^model\s*=.*$/m, `model = "${modelId}"`);
      } else {
        content += `\nmodel = "${modelId}"\n`;
      }
      if (/^onboarding_completed\s*=\s*/m.test(content)) {
        content = content.replace(/^onboarding_completed\s*=.*$/m, 'onboarding_completed = true');
      } else {
        content += 'onboarding_completed = true\n';
      }
      updatedContent = content;
    } else {
      updatedContent = `# Julius Configuration\ntheme = "dark"\nmodel = "${modelId}"\nreduce_motion = false\nonboarding_completed = true\n`;
    }
    writeFileSync(cfgPath, updatedContent, 'utf-8');
    if (legacyPath !== cfgPath && existsSync(legacyPath)) {
      writeFileSync(legacyPath, updatedContent, 'utf-8');
    }
  } catch {
    // Ignore config write failures
  }
}

/** Probe API key with 5s timeout using native fetch */
export async function probeApiKey(providerId: string, key: string): Promise<KeyProbeStatus> {
  if (!key || key.length < 8) {
    return 'invalid';
  }

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), 5000);

  try {
    let url = '';
    const headers: Record<string, string> = {
      'User-Agent': 'Julius-Setup/2.0',
    };

    switch (providerId) {
      case 'nvidia':
        url = 'https://integrate.api.nvidia.com/v1/models';
        headers['Authorization'] = `Bearer ${key}`;
        break;
      case 'openai':
        url = 'https://api.openai.com/v1/models';
        headers['Authorization'] = `Bearer ${key}`;
        break;
      case 'anthropic':
        url = 'https://api.anthropic.com/v1/models';
        headers['x-api-key'] = key;
        headers['anthropic-version'] = '2023-06-01';
        break;
      case 'deepseek':
        url = 'https://api.deepseek.com/models';
        headers['Authorization'] = `Bearer ${key}`;
        break;
      case 'gemini':
        url = `https://generativelanguage.googleapis.com/v1beta/models?key=${key}`;
        break;
      case 'xai':
        url = 'https://api.x.ai/v1/models';
        headers['Authorization'] = `Bearer ${key}`;
        break;
      default:
        clearTimeout(timeoutId);
        return 'valid';
    }

    const res = await fetch(url, {
      method: 'GET',
      headers,
      signal: controller.signal,
    });

    clearTimeout(timeoutId);

    if (res.status === 200 || res.status === 201) {
      return 'valid';
    }
    if (res.status === 401 || res.status === 403) {
      return 'invalid';
    }
    // 404 or 429 indicates endpoint reached and key format accepted
    return 'valid';
  } catch {
    clearTimeout(timeoutId);
    return 'unknown';
  }
}

/** Detected runtime diagnostic info */
export function getSystemInfo(workspaceDir?: string) {
  const isWin = platform() === 'win32';
  const osName =
    platform() === 'darwin'
      ? `macOS (${arch() === 'arm64' ? 'Apple Silicon' : 'Intel'})`
      : platform() === 'linux'
        ? `Linux (${arch()})`
        : isWin
          ? `Windows (${arch()})`
          : `${platform()} (${arch()})`;

  const venvPy = isWin
    ? join('.venv', 'Scripts', 'python.exe')
    : join('.venv', 'bin', 'python');
  const runtimePy = isWin
    ? join(homedir(), '.julius', 'runtime', 'Scripts', 'python.exe')
    : join(homedir(), '.julius', 'runtime', 'bin', 'python3');

  const pyRuntime =
    process.env.JULIUS_PYTHON_EXE ||
    (workspaceDir && existsSync(resolve(workspaceDir, venvPy))
      ? resolve(workspaceDir, venvPy)
      : runtimePy);

  const nodeRuntime = process.execPath;

  return {
    osName,
    pyRuntime,
    nodeRuntime,
    workspace: workspaceDir ? resolve(workspaceDir) : process.cwd(),
  };
}
