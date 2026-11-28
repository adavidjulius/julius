import { computeSearchTtl, getDefaultSearchCache, SearchCache } from './cache.js';
import { CircuitBreaker, defaultCircuitBreaker } from './circuit_breaker.js';
import {
  checkSearxngHealth,
  ENGINE_REGISTRY,
  EngineRateLimitError,
  expandFactualQuery,
  type EngineContext,
} from './engines.js';
import type {
  ConcreteSearchTopic,
  EngineRawResult,
  FetchLike,
  SearchQuery,
  SearchResponse,
  SearchResult,
  SearchTopic,
} from './types.js';

const TRACKING_PARAMS = new Set([
  'ref',
  'fbclid',
  'gclid',
  'mc_cid',
  'mc_eid',
  'igshid',
  'yclid',
  '_hsenc',
  '_hsmi',
]);

const ENGINE_WEIGHTS: Record<string, number> = {
  searxng: 1.25,
  github_search: 1.15,
  package_registries: 1.15,
  google_news_rss: 1.1,
  scholarly_free: 1.1,
  hn_algolia: 1.0,
  wikipedia: 1.0,
  bing_rss: 0.95,
  ddg_web: 0.9,
};

export function canonicalizeUrl(rawUrl: string): string {
  try {
    const parsed = new URL(rawUrl.trim());
    parsed.protocol = parsed.protocol.toLowerCase();
    parsed.hostname = parsed.hostname.toLowerCase();
    parsed.hash = '';
    for (const key of Array.from(parsed.searchParams.keys())) {
      const kLow = key.toLowerCase();
      if (kLow.startsWith('utm_') || TRACKING_PARAMS.has(kLow)) {
        parsed.searchParams.delete(key);
      }
    }
    parsed.searchParams.sort();
    let out = parsed.toString();
    if (parsed.pathname !== '/' && out.endsWith('/')) {
      out = out.slice(0, -1);
    }
    return out;
  } catch {
    return rawUrl.trim();
  }
}

export function extractDomain(rawUrl: string): string {
  try {
    return new URL(rawUrl).hostname.replace(/^www\./i, '').toLowerCase();
  } catch {
    return '';
  }
}

export function classifyTopic(query: string, explicitTopic?: SearchTopic): ConcreteSearchTopic {
  if (explicitTopic && explicitTopic !== 'auto') {
    return explicitTopic;
  }
  const q = query.toLowerCase();

  if (/\b(npm|pypi|pip|crates\.io|crate|package|semver|version of|latest version|install)\b/.test(q)) {
    return 'packages';
  }
  if (/\b(arxiv|paper|papers|research|benchmark|algorithm|theorem|citation|dataset|openalex|sota)\b/.test(q)) {
    return 'research';
  }
  if (/\b(today|breaking|news|announcement|announced|launched|released|yesterday|this week|this month|latest)\b/.test(q)) {
    return 'news';
  }
  if (/\b(github|repo|error|exception|stack trace|typescript|python|rust|react|node\.?js|framework|sdk|library|api|docs|bug|fix|cli)\b/.test(q)) {
    return 'code';
  }
  return 'general';
}

export function selectEnginesForTopic(
  topic: ConcreteSearchTopic,
  searxngOnline: boolean
): string[] {
  const byTopic: Record<ConcreteSearchTopic, string[]> = {
    news: ['searxng', 'google_news_rss', 'bing_rss', 'hn_algolia', 'ddg_web'],
    code: ['searxng', 'github_search', 'hn_algolia', 'bing_rss', 'ddg_web'],
    packages: ['package_registries', 'github_search', 'searxng', 'ddg_web'],
    research: ['scholarly_free', 'wikipedia', 'searxng', 'hn_algolia', 'ddg_web'],
    general: ['searxng', 'google_news_rss', 'bing_rss', 'wikipedia', 'ddg_web', 'hn_algolia'],
  };

  return byTopic[topic].filter((name) => (name === 'searxng' ? searxngOnline : true));
}

function getAuthorityBoost(domain: string): number {
  if (!domain) return 0;
  if (
    domain === 'github.com' ||
    domain === 'en.wikipedia.org' ||
    domain === 'arxiv.org' ||
    domain === 'npmjs.com' ||
    domain === 'pypi.org' ||
    domain === 'crates.io' ||
    domain.startsWith('docs.') ||
    domain.endsWith('.gov') ||
    domain.endsWith('.edu')
  ) {
    return 0.0015;
  }
  return 0;
}

const STOPWORDS = new Set([
  'the',
  'and',
  'for',
  'with',
  'who',
  'what',
  'when',
  'where',
  'which',
  'how',
  'are',
  'was',
  'were',
  'from',
  'into',
  'that',
  'this',
  'latest',
  'today',
  'current',
  'news',
  'release',
  '2024',
  '2025',
  '2026',
  '2027',
]);

export function mergeWithRrf(
  engineOutputs: Array<{ engine: string; items: EngineRawResult[] }>,
  options: {
    maxResults: number;
    domains?: string[];
    hasFreshness: boolean;
    query?: string;
    topic?: ConcreteSearchTopic;
  }
): SearchResult[] {
  const k = 60;
  const map = new Map<string, SearchResult>();
  const domainFilters = (options.domains ?? []).map((d) => d.trim().toLowerCase().replace(/^www\./, '')).filter(Boolean);
  const expanded = options.query ? expandFactualQuery(options.query, options.topic) : '';
  const combinedForTerms = `${options.query || ''} ${expanded}`.toLowerCase();
  const queryTerms = Array.from(
    new Set(
      combinedForTerms
        .split(/[^a-z0-9.+#_-]+/)
        .filter((t) => t.length >= 3 && !STOPWORDS.has(t))
    )
  );

  for (const { engine, items } of engineOutputs) {
    const weight = ENGINE_WEIGHTS[engine] ?? 1.0;
    items.forEach((raw, idx) => {
      if (!raw.url || !raw.title) return;
      const canon = canonicalizeUrl(raw.url);
      const domain = extractDomain(canon);
      if (domainFilters.length > 0 && !domainFilters.some((d) => domain === d || domain.endsWith(`.${d}`))) {
        return;
      }

      const rankContrib = weight / (k + idx + 1);
      const existing = map.get(canon);
      if (existing) {
        existing.score += rankContrib;
        if (!existing.engines.includes(engine)) {
          existing.engines.push(engine);
        }
        if (raw.snippet.length > existing.snippet.length) {
          existing.snippet = raw.snippet;
        }
        if (!existing.publishedAt && raw.publishedAt) {
          existing.publishedAt = raw.publishedAt;
        }
      } else {
        let boost = getAuthorityBoost(domain);
        if (queryTerms.length > 0) {
          const hay = `${raw.title} ${raw.snippet}`.toLowerCase();
          const matchedCount = queryTerms.filter((term) => hay.includes(term)).length;
          if (matchedCount === 0 && queryTerms.length >= 2) {
            boost -= 0.012;
          } else {
            boost += (matchedCount / queryTerms.length) * 0.014;
          }
        }
        if (raw.publishedAt) {
          const ts = Date.parse(raw.publishedAt);
          if (Number.isFinite(ts)) {
            const ageDays = (Date.now() - ts) / 86_400_000;
            const asksFresh =
              options.hasFreshness ||
              options.topic === 'news' ||
              /\b(latest|current|currently|today|recent|newest|202[5-9])\b/i.test(options.query || '');
            if (ageDays >= -1 && ageDays <= 14) {
              boost += options.hasFreshness ? 0.004 : 0.002;
            } else if (asksFresh && ageDays > 730) {
              // Demote stale multi-year-old posts when the user asked for current/latest results
              boost -= 0.015;
            }
          }
        }
        map.set(canon, {
          title: raw.title,
          url: raw.url,
          canonicalUrl: canon,
          snippet: raw.snippet,
          engine,
          engines: [engine],
          score: Number(Math.max(0.0001, rankContrib + boost).toFixed(6)),
          publishedAt: raw.publishedAt,
          domain,
        });
      }
    });
  }

  const merged = Array.from(map.values());
  merged.sort((a, b) => b.score - a.score);

  // Soft domain-diversity adjustment so multiple low-signal pages from one domain don't crowd top hits
  const domainCounts = new Map<string, number>();
  for (const item of merged) {
    const d = item.domain || '';
    const seen = domainCounts.get(d) ?? 0;
    if (seen > 0) {
      item.score = Number(Math.max(0.0001, item.score - Math.min(0.009, seen * 0.003)).toFixed(6));
    }
    domainCounts.set(d, seen + 1);
  }
  merged.sort((a, b) => b.score - a.score);
  return merged.slice(0, options.maxResults);
}

export interface FederatorDeps {
  cache?: SearchCache;
  circuitBreaker?: CircuitBreaker;
  fetchImpl?: FetchLike;
  engineOverrides?: Partial<Record<string, (ctx: EngineContext) => Promise<EngineRawResult[]>>>;
  searxngOnlineOverride?: boolean;
}

export async function federatedSearch(
  queryInput: SearchQuery,
  deps?: FederatorDeps
): Promise<SearchResponse> {
  const startedAt = Date.now();
  const cleanQuery = queryInput.query.trim();
  const maxResults = Math.min(20, Math.max(1, queryInput.maxResults ?? 6));
  const topic = classifyTopic(cleanQuery, queryInput.topic);
  const freshness = queryInput.freshness ?? null;
  const domains = queryInput.domains?.filter((d) => d.trim().length > 0);
  const softTimeoutMs = Math.max(50, queryInput.softTimeoutMs ?? 4200);

  const cache = deps?.cache ?? getDefaultSearchCache();
  const breaker = deps?.circuitBreaker ?? defaultCircuitBreaker;

  if (!cleanQuery) {
    return {
      query: '',
      topic,
      freshness,
      results: [],
      enginesUsed: [],
      engineErrors: {},
      cacheHit: false,
      latencyMs: 0,
      searxngOnline: false,
    };
  }

  const cacheKey = cache.makeKey('web_search', {
    query: cleanQuery,
    maxResults,
    freshness,
    topic,
    domains: domains ?? [],
  });

  if (!queryInput.skipCache) {
    const hit = cache.get<SearchResponse>(cacheKey);
    if (hit) {
      return {
        ...hit,
        cacheHit: true,
        latencyMs: Math.max(1, Date.now() - startedAt),
      };
    }
  }

  const searxngOnline =
    deps?.searxngOnlineOverride !== undefined
      ? deps.searxngOnlineOverride
      : breaker.canExecute('searxng')
        ? await checkSearxngHealth(queryInput.searxngUrl, { fetchImpl: deps?.fetchImpl })
        : false;

  const candidateEngines = selectEnginesForTopic(topic, searxngOnline).filter((name) =>
    breaker.canExecute(name)
  );

  const engineErrors: Record<string, string> = {};
  const completedOutputs: Array<{ engine: string; items: EngineRawResult[] }> = [];
  const enginesUsed: string[] = [];

  const ctx: EngineContext = {
    query: cleanQuery,
    topic,
    freshness,
    domains,
    searxngUrl: queryInput.searxngUrl,
    fetchImpl: deps?.fetchImpl,
    timeoutMs: Math.max(softTimeoutMs + 800, 4500),
  };

  const pendingPromises = candidateEngines.map((engineName) => {
    const runner = deps?.engineOverrides?.[engineName] ?? ENGINE_REGISTRY[engineName];
    if (!runner) return Promise.resolve();

    return runner(ctx)
      .then((items) => {
        breaker.recordSuccess(engineName);
        if (items.length > 0) {
          completedOutputs.push({ engine: engineName, items });
          enginesUsed.push(engineName);
        }
      })
      .catch((err: unknown) => {
        const msg = err instanceof Error ? err.message : String(err);
        engineErrors[engineName] = msg;
        const immediate =
          err instanceof EngineRateLimitError || /\b(429|202|rate\s*limit)\b/i.test(msg);
        breaker.recordFailure(engineName, msg, immediate);
      });
  });

  // Wait for all engines OR soft deadline — whichever happens first
  let timerId: ReturnType<typeof setTimeout> | undefined;
  const allDone = Promise.allSettled(pendingPromises);
  const softTimer = new Promise<'timeout'>((resolve) => {
    timerId = setTimeout(() => resolve('timeout'), softTimeoutMs);
  });

  const raceResult = await Promise.race([allDone.then(() => 'done' as const), softTimer]);
  if (timerId !== undefined) clearTimeout(timerId);

  // If soft deadline hit and 0 results arrived yet, allow a brief 800ms grace for stragglers
  if (raceResult === 'timeout' && completedOutputs.length === 0) {
    let graceTimer: ReturnType<typeof setTimeout> | undefined;
    await Promise.race([
      allDone,
      new Promise<void>((resolve) => {
        graceTimer = setTimeout(resolve, 800);
      }),
    ]);
    if (graceTimer !== undefined) clearTimeout(graceTimer);
  }

  // Snapshot completed outputs cleanly (any still-pending engine keeps running detached without unhandled rejection)
  const snapshotOutputs = [...completedOutputs];
  const results = mergeWithRrf(snapshotOutputs, {
    maxResults,
    domains,
    hasFreshness: Boolean(freshness),
    query: cleanQuery,
    topic,
  });

  const response: SearchResponse = {
    query: cleanQuery,
    topic,
    freshness,
    results,
    enginesUsed: [...enginesUsed],
    engineErrors: { ...engineErrors },
    cacheHit: false,
    latencyMs: Date.now() - startedAt,
    searxngOnline,
  };

  if (results.length > 0) {
    cache.set(cacheKey, response, computeSearchTtl(topic, freshness));
  }

  return response;
}
