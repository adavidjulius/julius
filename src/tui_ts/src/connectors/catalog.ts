import { existsSync, mkdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { homedir } from 'node:os';
import { fileURLToPath } from 'node:url';
import { type CatalogEntry, type CatalogIndex, normalizeConnectorKey } from './schema.js';

export const DEFAULT_CONNECTOR_REGISTRY =
  'https://raw.githubusercontent.com/adavidjulius/julius-connector/main/index.min.json';

const CACHE_TTL_MS = 10 * 60 * 1000;

export function getConnectorsRoot(): string {
  const override = process.env.JULIUS_CONNECTORS_DIR?.trim();
  if (override) return resolve(override);
  return join(homedir(), '.julius', 'connectors');
}

export function getRegistryUrl(): string {
  return (
    process.env.JULIUS_CONNECTOR_INDEX_URL?.trim() ||
    process.env.JULIUS_CONNECTOR_REGISTRY?.trim() ||
    DEFAULT_CONNECTOR_REGISTRY
  );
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

export async function fetchTextWithTimeout(
  urlOrPath: string,
  timeoutMs = 15000,
  headers?: Record<string, string>,
): Promise<{
  status: number;
  text: string;
  etag?: string;
}> {
  if (urlOrPath.startsWith('file://')) {
    return { status: 200, text: readFileSync(fileURLToPath(urlOrPath), 'utf8') };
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

/** Normalize both legacy index.json and enriched index.min.json payloads into CatalogIndex. */
export function normalizeCatalogIndex(raw: unknown): CatalogIndex {
  const obj = (raw && typeof raw === 'object' ? raw : {}) as Record<string, any>;
  const list = Array.isArray(obj.connectors) ? obj.connectors : [];
  const connectors: CatalogEntry[] = list.map((item: Record<string, any>) => {
    const relPath = typeof item.path === 'string' ? item.path.replace(/^\/+|\/+$/g, '') : '';
    const manifestPath =
      typeof item.manifest_path === 'string' && item.manifest_path
        ? item.manifest_path
        : relPath
          ? `${relPath}/connector.json`
          : `connectors/${String(item.id)}/connector.json`;

    const files: Record<string, string> = {};
    if (item.files && typeof item.files === 'object') {
      for (const [k, v] of Object.entries(item.files as Record<string, unknown>)) {
        if (typeof v === 'string') files[k] = v;
        else if (v && typeof v === 'object' && typeof (v as { sha256?: unknown }).sha256 === 'string') {
          files[k] = (v as { sha256: string }).sha256;
        }
      }
    }

    return {
      id: String(item.id || ''),
      display_name: String(item.display_name || item.id || ''),
      version: String(item.version || '1.0.0'),
      kind: item.kind,
      description: String(item.description || ''),
      aliases: Array.isArray(item.aliases) ? item.aliases.map(String) : undefined,
      tags: Array.isArray(item.tags) ? item.tags.map(String) : undefined,
      homepage: typeof item.homepage === 'string' ? item.homepage : undefined,
      trust_tier: item.trust_tier || 'community',
      notice: typeof item.notice === 'string' ? item.notice : undefined,
      runtime: typeof item.runtime === 'string' ? item.runtime : undefined,
      tools: Array.isArray(item.tools) ? item.tools.map(String) : undefined,
      models: Array.isArray(item.models) ? item.models.map(String) : undefined,
      total_bytes: typeof item.total_bytes === 'number' ? item.total_bytes : undefined,
      estimated_schema_tokens:
        typeof item.estimated_schema_tokens === 'number' ? item.estimated_schema_tokens : undefined,
      path: relPath || undefined,
      manifest_path: manifestPath,
      files,
    };
  });

  return {
    schema_version: String(obj.schema_version || '1.0'),
    repo: typeof obj.repo === 'string' ? obj.repo : undefined,
    repository: typeof obj.repository === 'string' ? obj.repository : undefined,
    commit: typeof obj.commit === 'string' ? obj.commit : undefined,
    generated_at: typeof obj.generated_at === 'string' ? obj.generated_at : undefined,
    count: typeof obj.count === 'number' ? obj.count : connectors.length,
    connectors,
  };
}

/** Rewrite raw.githubusercontent.com/<owner>/<repo>/<ref> to pin exact commit SHA when valid. */
export function resolveCommitPinnedBaseUrl(baseUrl: string, commit?: string): string {
  if (!commit || !/^[0-9a-f]{40}$/i.test(commit)) return baseUrl;
  const m = /^(https:\/\/raw\.githubusercontent\.com\/[^/]+\/[^/]+)\/[^/]+$/i.exec(baseUrl.replace(/\/+$/, ''));
  return m ? `${m[1]}/${commit}` : baseUrl;
}

export interface LoadedCatalog {
  index: CatalogIndex;
  baseUrl: string;
}

interface CatalogCacheFile {
  registry: string;
  fetchedAt: number;
  etag?: string;
  rawIndex: unknown;
}

export async function loadCatalog(forceRefresh = false): Promise<LoadedCatalog> {
  const regUrl = getRegistryUrl();
  const baseUrl = regUrl
    .replace(/\/index(?:\.min)?\.json$/i, '')
    .replace(/\/+$/, '');

  if (!/^https?:\/\//i.test(regUrl) && !regUrl.startsWith('file://')) {
    let localIndex = regUrl;
    if (existsSync(regUrl) && statSync(regUrl).isDirectory()) {
      const minCand = join(regUrl, 'index.min.json');
      localIndex = existsSync(minCand) ? minCand : join(regUrl, 'index.json');
    }
    return {
      index: normalizeCatalogIndex(JSON.parse(readFileSync(localIndex, 'utf8'))),
      baseUrl: dirname(resolve(localIndex)),
    };
  }
  if (regUrl.startsWith('file://')) {
    const filePath = fileURLToPath(regUrl);
    return {
      index: normalizeCatalogIndex(JSON.parse(readFileSync(filePath, 'utf8'))),
      baseUrl: dirname(filePath),
    };
  }

  const root = getConnectorsRoot();
  const cacheFile = join(root, 'catalog-cache.json');
  let cached: CatalogCacheFile | undefined;
  if (existsSync(cacheFile)) {
    try {
      const parsed = JSON.parse(readFileSync(cacheFile, 'utf8')) as CatalogCacheFile;
      if (parsed && parsed.registry === regUrl && parsed.rawIndex) {
        cached = parsed;
        if (!forceRefresh && typeof parsed.fetchedAt === 'number' && Date.now() - parsed.fetchedAt < CACHE_TTL_MS) {
          return { index: normalizeCatalogIndex(parsed.rawIndex), baseUrl };
        }
      }
    } catch {
      // Ignore corrupt cache file
    }
  }

  try {
    const res = await fetchTextWithTimeout(
      regUrl,
      15000,
      !forceRefresh && cached?.etag ? { 'If-None-Match': cached.etag } : undefined,
    );
    if (res.status === 304 && cached) {
      const refreshed: CatalogCacheFile = {
        registry: regUrl,
        fetchedAt: Date.now(),
        etag: cached.etag,
        rawIndex: cached.rawIndex,
      };
      mkdirSync(root, { recursive: true });
      writeFileSync(cacheFile, JSON.stringify(refreshed), 'utf8');
      return { index: normalizeCatalogIndex(cached.rawIndex), baseUrl };
    }
    if (res.status < 200 || res.status >= 300) {
      throw new Error(`HTTP ${res.status} fetching ${regUrl}`);
    }
    const rawJson = JSON.parse(res.text);
    const entry: CatalogCacheFile = {
      registry: regUrl,
      fetchedAt: Date.now(),
      etag: res.etag,
      rawIndex: rawJson,
    };
    mkdirSync(root, { recursive: true });
    writeFileSync(cacheFile, JSON.stringify(entry), 'utf8');
    return { index: normalizeCatalogIndex(rawJson), baseUrl };
  } catch (err) {
    if (cached) {
      return { index: normalizeCatalogIndex(cached.rawIndex), baseUrl };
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
  const normNeedle = normalizeConnectorKey(needle);

  for (const entry of index.connectors) {
    if (entry.id.toLowerCase() === needle || normalizeConnectorKey(entry.id) === normNeedle) {
      return { matchType: 'exact', matchedToken: entry.id, entry };
    }
  }
  for (const entry of index.connectors) {
    for (const alias of entry.aliases || []) {
      if (alias.toLowerCase() === needle || normalizeConnectorKey(alias) === normNeedle) {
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
      const d = levenshteinDistance(normNeedle, normalizeConnectorKey(cand));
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
