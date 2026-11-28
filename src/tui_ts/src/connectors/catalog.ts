import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { homedir } from 'node:os';
import { fileURLToPath } from 'node:url';
import type { CatalogEntry, CatalogIndex } from './schema.js';

export const DEFAULT_CONNECTOR_REGISTRY =
  'https://raw.githubusercontent.com/adavidjulius/julius-connector/main/index.json';

const CACHE_TTL_MS = 10 * 60 * 1000;

export function getConnectorsRoot(): string {
  const override = process.env.JULIUS_CONNECTORS_DIR?.trim();
  if (override) return resolve(override);
  return join(homedir(), '.julius', 'connectors');
}

export function getRegistryUrl(): string {
  const envUrl = process.env.JULIUS_CONNECTOR_REGISTRY?.trim();
  return envUrl || DEFAULT_CONNECTOR_REGISTRY;
}

export function levenshteinDistance(a: string, b: string): number {
  const m = a.length;
  const n = b.length;
  const dp: number[][] = Array.from({ length: m + 1 }, () => Array<number>(n + 1).fill(0));
  for (let i = 0; i <= m; i++) dp[i][0] = i;
  for (let j = 0; j <= n; j++) dp[0][j] = j;
  for (let i = 1; i <= m; i++) {
    for (let j = 1; j <= n; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      dp[i][j] = Math.min(dp[i - 1][j] + 1, dp[i][j - 1] + 1, dp[i - 1][j - 1] + cost);
    }
  }
  return dp[m][n];
}

export async function fetchTextWithTimeout(urlOrPath: string, timeoutMs = 15000, headers?: Record<string, string>): Promise<{
  status: number;
  text: string;
  etag?: string;
}> {
  if (urlOrPath.startsWith('file://')) {
    const filePath = fileURLToPath(urlOrPath);
    return { status: 200, text: readFileSync(filePath, 'utf8') };
  }
  if (!/^https?:\/\//i.test(urlOrPath)) {
    return { status: 200, text: readFileSync(resolve(urlOrPath), 'utf8') };
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const resp = await fetch(urlOrPath, {
      headers: {
        'User-Agent': 'Julius-Connector-CLI/1.0',
        Accept: 'application/json, text/plain, */*',
        ...(headers || {}),
      },
      signal: controller.signal,
    });
    const text = resp.status === 304 ? '' : await resp.text();
    return {
      status: resp.status,
      text,
      etag: resp.headers.get('etag') || undefined,
    };
  } finally {
    clearTimeout(timer);
  }
}

export interface LoadedCatalog {
  index: CatalogIndex;
  baseUrl: string;
}

export async function loadCatalog(forceRefresh = false): Promise<LoadedCatalog> {
  const regUrl = getRegistryUrl();
  const baseUrl = regUrl.endsWith('/index.json')
    ? regUrl.slice(0, -'/index.json'.length)
    : regUrl.replace(/\/+$/, '');

  const cacheDir = join(getConnectorsRoot(), 'cache');
  const cachePath = join(cacheDir, 'index.json');
  const metaPath = join(cacheDir, 'index.meta.json');

  // Local file or local directory registry skips stale remote cache
  if (!/^https?:\/\//i.test(regUrl) && !regUrl.startsWith('file://')) {
    const localIndex = existsSync(regUrl) && statSync(regUrl).isDirectory()
      ? join(regUrl, 'index.json')
      : regUrl;
    const raw = readFileSync(localIndex, 'utf8');
    return {
      index: JSON.parse(raw) as CatalogIndex,
      baseUrl: dirname(resolve(localIndex)),
    };
  }
  if (regUrl.startsWith('file://')) {
    const filePath = fileURLToPath(regUrl);
    return {
      index: JSON.parse(readFileSync(filePath, 'utf8')) as CatalogIndex,
      baseUrl: dirname(filePath),
    };
  }

  let cachedEtag: string | undefined;
  if (!forceRefresh && existsSync(cachePath) && existsSync(metaPath)) {
    try {
      const meta = JSON.parse(readFileSync(metaPath, 'utf8')) as {
        registry?: string;
        fetchedAt?: number;
        etag?: string;
      };
      if (meta.registry === regUrl && typeof meta.fetchedAt === 'number' && Date.now() - meta.fetchedAt < CACHE_TTL_MS) {
        return {
          index: JSON.parse(readFileSync(cachePath, 'utf8')) as CatalogIndex,
          baseUrl,
        };
      }
      if (meta.registry === regUrl) cachedEtag = meta.etag;
    } catch {
      // Ignore corrupt cache metadata
    }
  }

  try {
    const res = await fetchTextWithTimeout(
      regUrl,
      15000,
      cachedEtag ? { 'If-None-Match': cachedEtag } : undefined,
    );
    if (res.status === 304 && existsSync(cachePath)) {
      mkdirSync(cacheDir, { recursive: true });
      writeFileSync(
        metaPath,
        JSON.stringify({ registry: regUrl, fetchedAt: Date.now(), etag: cachedEtag }),
        'utf8',
      );
      return {
        index: JSON.parse(readFileSync(cachePath, 'utf8')) as CatalogIndex,
        baseUrl,
      };
    }
    if (res.status < 200 || res.status >= 300) {
      throw new Error(`HTTP ${res.status} fetching ${regUrl}`);
    }
    const parsed = JSON.parse(res.text) as CatalogIndex;
    mkdirSync(cacheDir, { recursive: true });
    writeFileSync(cachePath, res.text, 'utf8');
    writeFileSync(
      metaPath,
      JSON.stringify({ registry: regUrl, fetchedAt: Date.now(), etag: res.etag }),
      'utf8',
    );
    return { index: parsed, baseUrl };
  } catch (err) {
    if (existsSync(cachePath)) {
      return {
        index: JSON.parse(readFileSync(cachePath, 'utf8')) as CatalogIndex,
        baseUrl,
      };
    }
    throw err;
  }
}

export interface CatalogMatchResult {
  matchType: 'exact' | 'alias' | 'fuzzy' | 'none';
  matchedToken: string;
  entry?: CatalogEntry;
}

export function resolveCatalogEntry(index: CatalogIndex, query: string): CatalogMatchResult {
  const needle = query.trim().toLowerCase();
  for (const entry of index.connectors) {
    if (entry.id.toLowerCase() === needle) {
      return { matchType: 'exact', matchedToken: entry.id, entry };
    }
  }
  for (const entry of index.connectors) {
    for (const alias of entry.aliases || []) {
      if (alias.toLowerCase() === needle) {
        return { matchType: 'alias', matchedToken: alias, entry };
      }
    }
  }

  let bestEntry: CatalogEntry | undefined;
  let bestDist = Infinity;
  let bestToken = '';
  for (const entry of index.connectors) {
    const candidates = [entry.id, ...(entry.aliases || [])];
    for (const cand of candidates) {
      const d = levenshteinDistance(needle, cand.toLowerCase());
      if (d <= 2 && d < bestDist) {
        bestDist = d;
        bestEntry = entry;
        bestToken = entry.id;
      }
    }
  }

  if (bestEntry) {
    return { matchType: 'fuzzy', matchedToken: bestToken, entry: bestEntry };
  }
  return { matchType: 'none', matchedToken: query };
}

export function resolveFileUrl(baseUrl: string, relOrDir: string, fileRel: string): string {
  const cleanRel = fileRel.replace(/^\/+/, '');
  const trimmedDir = relOrDir.replace(/^\/+|\/+$/g, '');
  if (/^https?:\/\//i.test(baseUrl) || baseUrl.startsWith('file://')) {
    const base = baseUrl.replace(/\/+$/, '');
    return trimmedDir ? `${base}/${trimmedDir}/${cleanRel}` : `${base}/${cleanRel}`;
  }
  return trimmedDir ? join(baseUrl, trimmedDir, cleanRel) : join(baseUrl, cleanRel);
}
