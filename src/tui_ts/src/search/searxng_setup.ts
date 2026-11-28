import { execFile } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { promisify } from 'node:util';
import { getDefaultSearchCache } from './cache.js';
import { defaultCircuitBreaker } from './circuit_breaker.js';
import { ALL_ENGINE_NAMES, checkSearxngHealth, getConfiguredSearxngUrl } from './engines.js';
import { resolveGitHubToken } from './github.js';

const execFileAsync = promisify(execFile);

export function getSearxngDir(): string {
  const override = process.env.JULIUS_SEARXNG_DIR?.trim();
  if (override) return path.resolve(override);
  return path.join(os.homedir(), '.julius', 'searxng');
}

export function getSearxngSettingsPath(): string {
  return path.join(getSearxngDir(), 'settings.yml');
}

export function generateSearxngSettingsYaml(secretKey?: string): string {
  const key = secretKey || randomBytes(32).toString('hex');
  return [
    '# Julius Local SearXNG Sidecar Configuration',
    'use_default_settings: true',
    '',
    'general:',
    '  debug: false',
    '  instance_name: "Julius Local Search"',
    '',
    'server:',
    `  secret_key: "${key}"`,
    '  limiter: false',
    '  image_proxy: false',
    '  method: "GET"',
    '',
    'search:',
    '  safe_search: 0',
    '  autocomplete: ""',
    '  default_lang: "en-US"',
    '  formats:',
    '    - html',
    '    - json',
    '',
    'engines:',
    '  - name: google',
    '    disabled: true',
    '  - name: duckduckgo',
    '    disabled: false',
    '  - name: brave',
    '    disabled: false',
    '  - name: bing',
    '    disabled: false',
    '  - name: wikipedia',
    '    disabled: false',
    '  - name: github',
    '    disabled: false',
    '  - name: stackoverflow',
    '    disabled: false',
    '  - name: arxiv',
    '    disabled: false',
    '  - name: npm',
    '    disabled: false',
    '  - name: pypi',
    '    disabled: false',
    '',
  ].join('\n');
}

export function writeSearxngSettingsFile(force = false): string {
  const dir = getSearxngDir();
  const settingsPath = getSearxngSettingsPath();
  mkdirSync(dir, { recursive: true });
  if (force || !existsSync(settingsPath)) {
    writeFileSync(settingsPath, generateSearxngSettingsYaml(), 'utf8');
  }
  return settingsPath;
}

export interface SearxngSetupResult {
  ok: boolean;
  searxngUrl: string;
  settingsPath: string;
  containerName: string;
  dockerAvailable: boolean;
  verifiedJson200: boolean;
  message: string;
}

export async function setupLocalSearxng(): Promise<SearxngSetupResult> {
  const containerName = 'julius-searxng';
  const searxngUrl = getConfiguredSearxngUrl('http://127.0.0.1:8888');
  const settingsPath = writeSearxngSettingsFile(false);
  const configDir = path.dirname(settingsPath);

  // 1. Verify Docker CLI & daemon
  try {
    await execFileAsync('docker', ['info', '--format', '{{.ServerVersion}}'], {
      shell: false,
      timeout: 5000,
      windowsHide: true,
    });
  } catch (err) {
    return {
      ok: false,
      searxngUrl,
      settingsPath,
      containerName,
      dockerAvailable: false,
      verifiedJson200: false,
      message:
        `Docker daemon is not available (${err instanceof Error ? err.message : String(err)}). ` +
        `Settings template written to ${settingsPath}. ` +
        `Julius built-in Layers 2-5 (Wikipedia, HN Algolia, Google News RSS, arXiv/OpenAlex, GitHub, npm/PyPI/crates.io, Bing RSS, DDG) continue working 100% free without Docker.`,
    };
  }

  // 2. Check existing container state
  let existingState = '';
  try {
    const { stdout } = await execFileAsync(
      'docker',
      ['ps', '-a', '--filter', `name=^/${containerName}$`, '--format', '{{.State}}'],
      { shell: false, timeout: 5000, windowsHide: true }
    );
    existingState = stdout.trim().toLowerCase();
  } catch {
    existingState = '';
  }

  try {
    if (existingState === 'running') {
      // Already running
    } else if (existingState) {
      await execFileAsync('docker', ['start', containerName], {
        shell: false,
        timeout: 15000,
        windowsHide: true,
      });
    } else {
      await execFileAsync(
        'docker',
        [
          'run',
          '-d',
          '--name',
          containerName,
          '-p',
          '127.0.0.1:8888:8080',
          '-v',
          `${configDir}:/etc/searxng:ro`,
          'searxng/searxng:latest',
        ],
        { shell: false, timeout: 120000, windowsHide: true }
      );
    }
  } catch (err) {
    return {
      ok: false,
      searxngUrl,
      settingsPath,
      containerName,
      dockerAvailable: true,
      verifiedJson200: false,
      message: `Failed to launch SearXNG container: ${err instanceof Error ? err.message : String(err)}`,
    };
  }

  // 3. Poll /search?q=test&format=json for HTTP 200
  let verified = false;
  for (let attempt = 0; attempt < 20; attempt++) {
    try {
      const resp = await fetch(`${searxngUrl}/search?q=test&format=json`, {
        headers: { Accept: 'application/json' },
        signal: AbortSignal.timeout(1500),
      });
      if (resp.status === 200) {
        const data = (await resp.json()) as Record<string, unknown>;
        if (Array.isArray(data?.results)) {
          verified = true;
          break;
        }
      }
    } catch {
      // wait before retry
    }
    await new Promise((r) => setTimeout(r, 750));
  }

  return {
    ok: verified,
    searxngUrl,
    settingsPath,
    containerName,
    dockerAvailable: true,
    verifiedJson200: verified,
    message: verified
      ? `Local SearXNG sidecar is online at ${searxngUrl} (HTTP 200 JSON verified).`
      : `SearXNG container started, but ${searxngUrl}/search?q=test&format=json did not return HTTP 200 JSON within timeout.`,
  };
}

export interface SearchStatusReport {
  searxngUrl: string;
  searxngOnline: boolean;
  searxngSettingsExists: boolean;
  searxngSettingsPath: string;
  ghTokenDetected: boolean;
  activeFreeEngines: string[];
  circuitBreakers: Record<string, unknown>;
  cache: {
    dir: string;
    memoryEntries: number;
    diskEntries: number;
    maxEntries: number;
  };
}

export async function getSearchStatus(): Promise<SearchStatusReport> {
  const searxngUrl = getConfiguredSearxngUrl();
  const [searxngOnline, ghToken] = await Promise.all([
    checkSearxngHealth(searxngUrl, { skipCache: true, timeoutMs: 800 }),
    resolveGitHubToken(),
  ]);
  const cache = getDefaultSearchCache();
  const settingsPath = getSearxngSettingsPath();

  return {
    searxngUrl,
    searxngOnline,
    searxngSettingsExists: existsSync(settingsPath),
    searxngSettingsPath: settingsPath,
    ghTokenDetected: Boolean(ghToken),
    activeFreeEngines: ALL_ENGINE_NAMES.filter((name) => (name === 'searxng' ? searxngOnline : true)),
    circuitBreakers: defaultCircuitBreaker.getSnapshot(),
    cache: cache.stats(),
  };
}
