import { resolveGitHubToken } from './github.js';
import { decodeHtmlEntities, parseAtomEntries, parseRssItems, stripHtmlTags } from './html_utils.js';
import type { ConcreteSearchTopic, EngineRawResult, FetchLike, SearchFreshness } from './types.js';

export class EngineRateLimitError extends Error {
  public readonly statusCode: number;
  constructor(engine: string, statusCode: number, message?: string) {
    super(message || `${engine} rate limited (HTTP ${statusCode})`);
    this.name = 'EngineRateLimitError';
    this.statusCode = statusCode;
  }
}

export interface EngineContext {
  query: string;
  topic: ConcreteSearchTopic;
  freshness?: SearchFreshness | null;
  domains?: string[];
  searxngUrl?: string;
  fetchImpl?: FetchLike;
  timeoutMs?: number;
  skipHealthCache?: boolean;
}

const USER_AGENTS = [
  'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
  'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
  'Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) Gecko/20100101 Firefox/132.0',
];

function pickUserAgent(): string {
  return USER_AGENTS[Math.floor(Math.random() * USER_AGENTS.length)]!;
}

let searxngHealthCache: { url: string; online: boolean; checkedAt: number } | null = null;
const SEARXNG_HEALTH_TTL_MS = 60_000;

export function resetSearxngHealthCache(): void {
  searxngHealthCache = null;
}

export function getConfiguredSearxngUrl(override?: string): string {
  const raw = override?.trim() || process.env.SEARXNG_URL?.trim() || 'http://127.0.0.1:8888';
  return raw.replace(/\/$/, '');
}

async function timedFetch(
  url: string,
  headers: Record<string, string>,
  timeoutMs: number,
  fetchImpl: FetchLike
): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(new Error(`Timeout after ${timeoutMs}ms`)), timeoutMs);
  try {
    return await fetchImpl(url, {
      method: 'GET',
      headers,
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }
}

export async function checkSearxngHealth(
  searxngUrl?: string,
  options?: { fetchImpl?: FetchLike; skipCache?: boolean; timeoutMs?: number }
): Promise<boolean> {
  const baseUrl = getConfiguredSearxngUrl(searxngUrl);
  const now = Date.now();
  if (
    !options?.skipCache &&
    !options?.fetchImpl &&
    searxngHealthCache &&
    searxngHealthCache.url === baseUrl &&
    now - searxngHealthCache.checkedAt < SEARXNG_HEALTH_TTL_MS
  ) {
    return searxngHealthCache.online;
  }

  const fetchFn = options?.fetchImpl ?? fetch;
  let online = false;
  try {
    const resp = await timedFetch(
      `${baseUrl}/search?q=ping&format=json`,
      { Accept: 'application/json', 'User-Agent': 'JuliusSearch/2.0' },
      options?.timeoutMs ?? 650,
      fetchFn
    );
    if (resp.ok) {
      const data = (await resp.json()) as Record<string, unknown>;
      online = Array.isArray(data?.results);
    }
  } catch {
    online = false;
  }

  if (!options?.fetchImpl) {
    searxngHealthCache = { url: baseUrl, online, checkedAt: now };
  }
  return online;
}

function buildDomainQuery(query: string, domains?: string[]): string {
  if (!domains || domains.length === 0) return query;
  const siteFilter = domains
    .map((d) => d.trim().replace(/^https?:\/\//i, '').replace(/\/.*$/, ''))
    .filter(Boolean)
    .slice(0, 3)
    .map((d) => `site:${d}`)
    .join(' OR ');
  return siteFilter ? `${query} (${siteFilter})` : query;
}

export async function querySearxng(ctx: EngineContext): Promise<EngineRawResult[]> {
  const fetchFn = ctx.fetchImpl ?? fetch;
  const baseUrl = getConfiguredSearxngUrl(ctx.searxngUrl);
  const q = buildDomainQuery(ctx.query, ctx.domains);
  const params = new URLSearchParams({
    q,
    format: 'json',
  });
  if (ctx.topic === 'news') params.set('categories', 'news');
  else if (ctx.topic === 'code') params.set('categories', 'it');
  else if (ctx.topic === 'research') params.set('categories', 'science');

  if (ctx.freshness && ['day', 'week', 'month', 'year'].includes(ctx.freshness)) {
    params.set('time_range', ctx.freshness);
  }

  const resp = await timedFetch(
    `${baseUrl}/search?${params.toString()}`,
    { Accept: 'application/json', 'User-Agent': 'JuliusSearch/2.0' },
    ctx.timeoutMs ?? 4500,
    fetchFn
  );
  if (resp.status === 429) throw new EngineRateLimitError('searxng', 429);
  if (!resp.ok) throw new Error(`SearXNG HTTP ${resp.status}`);

  const payload = (await resp.json()) as { results?: Array<Record<string, unknown>> };
  const rows = payload.results ?? [];
  const out: EngineRawResult[] = [];

  for (const r of rows.slice(0, 12)) {
    const title = stripHtmlTags(String(r.title || ''));
    const url = String(r.url || '').trim();
    const snippet = stripHtmlTags(String(r.content || r.snippet || ''));
    if (!title || !url) continue;
    out.push({
      title,
      url,
      snippet: snippet.slice(0, 500),
      publishedAt: r.publishedDate ? String(r.publishedDate) : undefined,
      engine: 'searxng',
    });
  }
  return out;
}

function cleanKeywordQuery(raw: string): string {
  const cleaned = raw
    .replace(/\b(today|right\s+now|currently|current|latest|recent|recently|newest|202[4-9])\b/gi, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  return cleaned.length >= 3 ? cleaned : raw.trim();
}

const REGION_ABBREV_MAP: Record<string, string> = {
  tn: 'Tamil Nadu',
  ap: 'Andhra Pradesh',
  up: 'Uttar Pradesh',
  mp: 'Madhya Pradesh',
  wb: 'West Bengal',
  mh: 'Maharashtra',
  ka: 'Karnataka',
  kl: 'Kerala',
  dl: 'Delhi',
  tg: 'Telangana',
  ts: 'Telangana',
  uk: 'United Kingdom',
  us: 'United States',
};

/**
 * Expand unambiguous political/officeholder shorthand & typos on general/news queries
 * so free engines don't misinterpret e.g. "cm of tn" as "Centimetre / True Negative".
 */
export function expandFactualQuery(rawQuery: string, topic?: ConcreteSearchTopic): string {
  const original = rawQuery.trim();
  if (!original) return '';
  if (topic && topic !== 'general' && topic !== 'news') {
    return original;
  }

  let q = original
    .replace(/\bcheif\b/gi, 'chief')
    .replace(/\bminiter\b/gi, 'minister')
    .replace(/\bgovt\b/gi, 'government');

  // Expand "cm" only in clear officeholder context (not "10 cm")
  const hasOfficeContext =
    /\b(cm\s+of|who\s+is\s+(?:the\s+)?cm|is\s+(?:the\s+)?cm|(?:current|new|present|former|next|tn|tamil\s+nadu|state)\s+cm)\b/i.test(q);
  if (hasOfficeContext) {
    q = q.replace(/\bcm\b/gi, 'Chief Minister');
  }

  // Expand "pm" only in clear officeholder context (not "5 pm")
  const hasPmContext =
    /\b(pm\s+of|who\s+is\s+(?:the\s+)?pm|is\s+(?:the\s+)?pm|(?:current|new|present|former|next)\s+pm)\b/i.test(q);
  if (hasPmContext) {
    q = q.replace(/\bpm\b/gi, 'Prime Minister');
  }

  // Expand region shorthand when paired with officeholder / government / politics cues
  if (/\b(chief\s+minister|prime\s+minister|governor|minister|capital|election|assembly|tvk|dmk|aiadmk|government|state|party|politics|cm)\b/i.test(q)) {
    q = q.replace(/\b(tn|ap|up|mp|wb|mh|ka|kl|dl|tg|ts)\b/gi, (match) => {
      return REGION_ABBREV_MAP[match.toLowerCase()] ?? match;
    });
  }

  return q.replace(/\s+/g, ' ').trim();
}

function cleanWikiSearchQuery(raw: string): string {
  const stripped = raw
    .replace(/^(?:who|what|which)\s+(?:is|was|are|were)\s+(?:the\s+)?(?:current\s+|present\s+|new\s+)?/i, '')
    .replace(/[?!.]+$/g, '')
    .trim();
  return stripped.length >= 3 ? stripped : raw.trim();
}

function cleanWikiMarkup(rawVal: string): string {
  let text = rawVal
    .replace(/<!--[\s\S]*?-->/g, ' ')
    .replace(/<ref[^>]*>[\s\S]*?<\/ref>/gi, ' ')
    .replace(/<ref[^>]*\/>/gi, ' ')
    .replace(/<br\s*\/?>/gi, ' ')
    .replace(/\[\[([^|\]]+)\|([^\]]+)\]\]/g, '$2')
    .replace(/\[\[([^\]]+)\]\]/g, '$1')
    .replace(/\{\{(?:nowrap|small|big|lang|abbr)\|([^|}]+)(?:\|[^}]*)?\}\}/gi, '$1')
    .replace(/\{\{[^}]*\}\}/g, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/'''?/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  if (text.length > 90) {
    text = text.slice(0, 87).trimEnd() + '...';
  }
  return text;
}

const WIKI_INFOBOX_KEYS = new Set([
  'incumbent',
  'incumbentsince',
  'officeholder',
  'leader_name',
  'leader_name1',
  'chief_minister',
  'prime_minister',
  'president',
  'governor',
  'mayor',
  'ceo',
  'chairperson',
  'chairman',
  'founder',
  'party',
  'latest_release_version',
  'office',
]);

export function parseWikipediaInfoboxSummary(wikitext: string): string {
  if (!wikitext) return '';
  const pairs: string[] = [];
  const lines = wikitext.split(/\r?\n/);
  for (const line of lines) {
    const m = /^\s*\|\s*([A-Za-z0-9_]+)\s*=\s*(.+)$/.exec(line);
    if (!m) continue;
    const key = m[1]!.toLowerCase();
    if (!WIKI_INFOBOX_KEYS.has(key)) continue;
    const cleaned = cleanWikiMarkup(m[2]!);
    if (!cleaned || /^[-–—?]+$/.test(cleaned)) continue;
    pairs.push(`${key}=${cleaned}`);
    if (pairs.length >= 4) break;
  }
  return pairs.length > 0 ? `[Infobox: ${pairs.join('; ')}]` : '';
}

export async function queryHnAlgolia(ctx: EngineContext): Promise<EngineRawResult[]> {
  const fetchFn = ctx.fetchImpl ?? fetch;
  const useDateSort = ctx.freshness === 'day' || ctx.freshness === 'week';
  const endpoint = useDateSort ? 'search_by_date' : 'search';
  const params = new URLSearchParams({
    query: cleanKeywordQuery(ctx.query),
    tags: 'story',
    hitsPerPage: '8',
  });

  const asksRecent =
    ctx.topic === 'news' ||
    /\b(latest|current|currently|today|recent|recently|newest|202[5-9])\b/i.test(ctx.query);
  const explicitOldYear = /\b(200\d|201\d|202[0-3])\b/.test(ctx.query);
  const effectiveFreshness: SearchFreshness | null =
    ctx.freshness ?? (asksRecent && !explicitOldYear ? 'year' : null);

  if (effectiveFreshness) {
    const secondsByFreshness: Record<SearchFreshness, number> = {
      day: 86400,
      week: 7 * 86400,
      month: 30 * 86400,
      year: 450 * 86400,
    };
    const cutoff = Math.floor(Date.now() / 1000) - secondsByFreshness[effectiveFreshness];
    params.set('numericFilters', `created_at_i>${cutoff}`);
  }

  const resp = await timedFetch(
    `https://hn.algolia.com/api/v1/${endpoint}?${params.toString()}`,
    { Accept: 'application/json', 'User-Agent': 'JuliusSearch/2.0' },
    ctx.timeoutMs ?? 4000,
    fetchFn
  );
  if (resp.status === 429) throw new EngineRateLimitError('hn_algolia', 429);
  if (!resp.ok) throw new Error(`HN Algolia HTTP ${resp.status}`);

  const data = (await resp.json()) as { hits?: Array<Record<string, unknown>> };
  const out: EngineRawResult[] = [];
  for (const hit of data.hits ?? []) {
    const title = stripHtmlTags(String(hit.title || hit.story_title || ''));
    const objectId = String(hit.objectID || '');
    const url = String(hit.url || hit.story_url || (objectId ? `https://news.ycombinator.com/item?id=${objectId}` : '')).trim();
    if (!title || !url) continue;

    const rawText = stripHtmlTags(String(hit.story_text || hit.comment_text || ''));
    const points = hit.points ?? 0;
    const comments = hit.num_comments ?? 0;
    const snippet = rawText
      ? rawText.slice(0, 350)
      : `Hacker News discussion (${points} points, ${comments} comments)`;

    out.push({
      title,
      url,
      snippet,
      publishedAt: hit.created_at ? String(hit.created_at) : undefined,
      engine: 'hn_algolia',
    });
  }
  return out;
}

export async function queryWikipedia(ctx: EngineContext): Promise<EngineRawResult[]> {
  const fetchFn = ctx.fetchImpl ?? fetch;
  const expanded = expandFactualQuery(ctx.query, ctx.topic);
  const wikiSearchQuery = cleanWikiSearchQuery(expanded);
  const params = new URLSearchParams({
    action: 'query',
    list: 'search',
    srsearch: wikiSearchQuery,
    srlimit: '5',
    format: 'json',
    utf8: '1',
  });
  const resp = await timedFetch(
    `https://en.wikipedia.org/w/api.php?${params.toString()}`,
    { Accept: 'application/json', 'User-Agent': 'JuliusSearch/2.0 (engineering-agent)' },
    ctx.timeoutMs ?? 4000,
    fetchFn
  );
  if (resp.status === 429) throw new EngineRateLimitError('wikipedia', 429);
  if (!resp.ok) throw new Error(`Wikipedia HTTP ${resp.status}`);

  const data = (await resp.json()) as { query?: { search?: Array<Record<string, unknown>> } };
  const hits = data.query?.search ?? [];

  // Enrich top 2 hits with REST summary + section-0 infobox data (incumbent/officeholder/version)
  const out: EngineRawResult[] = [];
  const enrichedTop = await Promise.all(
    hits.slice(0, 5).map(async (h, idx) => {
      const title = String(h.title || '').trim();
      const snippet = stripHtmlTags(String(h.snippet || ''));
      if (!title) return null;
      const slug = encodeURIComponent(title.replace(/ /g, '_'));
      let extract = snippet;
      let infoboxNote = '';
      if (idx < 2) {
        const [sumRes, revRes] = await Promise.allSettled([
          timedFetch(
            `https://en.wikipedia.org/api/rest_v1/page/summary/${slug}`,
            { Accept: 'application/json', 'User-Agent': 'JuliusSearch/2.0' },
            2200,
            fetchFn
          ),
          timedFetch(
            `https://en.wikipedia.org/w/api.php?action=query&titles=${slug}&prop=revisions&rvprop=content&rvsection=0&format=json&utf8=1`,
            { Accept: 'application/json', 'User-Agent': 'JuliusSearch/2.0' },
            2200,
            fetchFn
          ),
        ]);

        if (sumRes.status === 'fulfilled' && sumRes.value.ok) {
          try {
            const sumData = (await sumRes.value.json()) as { extract?: string };
            if (sumData.extract) extract = sumData.extract.slice(0, 480);
          } catch {
            // keep search snippet
          }
        }
        if (revRes.status === 'fulfilled' && revRes.value.ok) {
          try {
            const revData = (await revRes.value.json()) as {
              query?: {
                pages?: Record<string, { revisions?: Array<Record<string, unknown>> }>;
              };
            };
            const pages = revData.query?.pages ? Object.values(revData.query.pages) : [];
            const firstRev = pages[0]?.revisions?.[0];
            const wikitext = String(firstRev?.['*'] ?? firstRev?.content ?? '');
            infoboxNote = parseWikipediaInfoboxSummary(wikitext);
          } catch {
            // infobox enrichment is best-effort
          }
        }
      }

      const finalSnippet = infoboxNote
        ? `${infoboxNote} ${extract || title}`.slice(0, 620)
        : (extract || title);

      return {
        title,
        url: `https://en.wikipedia.org/wiki/${slug}`,
        snippet: finalSnippet,
        publishedAt: h.timestamp ? String(h.timestamp) : undefined,
        engine: 'wikipedia',
      } satisfies EngineRawResult;
    })
  );

  for (const item of enrichedTop) {
    if (item) out.push(item);
  }
  return out;
}

export async function queryGoogleNewsRss(ctx: EngineContext): Promise<EngineRawResult[]> {
  const fetchFn = ctx.fetchImpl ?? fetch;
  let q = buildDomainQuery(expandFactualQuery(ctx.query, ctx.topic), ctx.domains);
  if (ctx.freshness === 'day') q += ' when:1d';
  else if (ctx.freshness === 'week') q += ' when:7d';
  else if (ctx.freshness === 'month') q += ' when:30d';

  const params = new URLSearchParams({
    q,
    hl: 'en',
    gl: 'US',
    ceid: 'US:en',
  });
  const resp = await timedFetch(
    `https://news.google.com/rss/search?${params.toString()}`,
    { Accept: 'application/rss+xml, application/xml, text/xml', 'User-Agent': pickUserAgent() },
    ctx.timeoutMs ?? 4500,
    fetchFn
  );
  if (resp.status === 429) throw new EngineRateLimitError('google_news_rss', 429);
  if (!resp.ok) throw new Error(`Google News RSS HTTP ${resp.status}`);

  const xml = await resp.text();
  const items = parseRssItems(xml, 10);
  return items.map((it) => ({
    title: it.title,
    url: it.link,
    snippet: it.description || (it.source ? `Source: ${it.source}` : it.title),
    publishedAt: it.pubDate || undefined,
    engine: 'google_news_rss',
  }));
}

export async function queryGitHubSearch(ctx: EngineContext): Promise<EngineRawResult[]> {
  const fetchFn = ctx.fetchImpl ?? fetch;
  const token = await resolveGitHubToken();
  const headers: Record<string, string> = {
    Accept: 'application/vnd.github+json',
    'User-Agent': 'JuliusSearch/2.0',
  };
  if (token) headers.Authorization = `Bearer ${token}`;

  const qEncoded = encodeURIComponent(cleanKeywordQuery(ctx.query));
  const wantsIssues = /\b(error|bug|issue|exception|fix|crash|fail|warning|broken)\b/i.test(ctx.query);

  const [repoRes, issueRes] = await Promise.allSettled([
    timedFetch(
      `https://api.github.com/search/repositories?q=${qEncoded}&per_page=5`,
      headers,
      ctx.timeoutMs ?? 4500,
      fetchFn
    ),
    wantsIssues
      ? timedFetch(
          `https://api.github.com/search/issues?q=${qEncoded}&per_page=4`,
          headers,
          ctx.timeoutMs ?? 4500,
          fetchFn
        )
      : Promise.resolve(null),
  ]);

  const out: EngineRawResult[] = [];
  if (repoRes.status === 'fulfilled') {
    const resp = repoRes.value;
    if (resp.status === 429 || resp.status === 403) {
      throw new EngineRateLimitError('github_search', resp.status);
    }
    if (resp.ok) {
      const data = (await resp.json()) as { items?: Array<Record<string, unknown>> };
      for (const r of data.items ?? []) {
        const name = String(r.full_name || r.name || '');
        const url = String(r.html_url || '');
        if (!name || !url) continue;
        const desc = String(r.description || 'GitHub repository');
        const stars = r.stargazers_count ?? 0;
        const lang = r.language ? ` · ${r.language}` : '';
        out.push({
          title: `${name} (${stars} stars${lang})`,
          url,
          snippet: desc.slice(0, 400),
          publishedAt: r.pushed_at ? String(r.pushed_at) : undefined,
          engine: 'github_search',
        });
      }
    }
  }

  if (issueRes.status === 'fulfilled' && issueRes.value) {
    const resp = issueRes.value;
    if (resp.ok) {
      const data = (await resp.json()) as { items?: Array<Record<string, unknown>> };
      for (const it of data.items ?? []) {
        const title = String(it.title || '');
        const url = String(it.html_url || '');
        if (!title || !url) continue;
        const state = String(it.state || 'open');
        const body = stripHtmlTags(String(it.body || '')).slice(0, 260);
        out.push({
          title: `[GitHub ${state}] ${title}`,
          url,
          snippet: body || `GitHub issue (${state})`,
          publishedAt: it.updated_at ? String(it.updated_at) : undefined,
          engine: 'github_search',
        });
      }
    }
  }

  return out;
}

export async function queryPackageRegistries(ctx: EngineContext): Promise<EngineRawResult[]> {
  const fetchFn = ctx.fetchImpl ?? fetch;
  const qLower = ctx.query.toLowerCase();
  const timeout = ctx.timeoutMs ?? 4500;

  const isPython = /\b(pypi|pip|python|django|fastapi|pytest|pydantic|pytorch)\b/.test(qLower);
  const isRust = /\b(rust|cargo|crate|crates|tokio|serde)\b/.test(qLower);
  const isJs = /\b(npm|node|typescript|ts|react|next|vite|express|pnpm)\b/.test(qLower);

  const runNpm = isJs || (!isPython && !isRust);
  const runPypi = isPython || (!isJs && !isRust);
  const runCrates = isRust || (!isJs && !isPython);

  // Extract probable package slug for PyPI direct JSON endpoint
  const tokens = ctx.query
    .replace(/\b(npm|pypi|pip|crates\.io|crate|package|latest|version|install)\b/gi, ' ')
    .trim()
    .split(/\s+/)
    .filter((t) => /^[a-zA-Z0-9._-]+$/.test(t));
  const pkgSlug = (tokens[0] || '').toLowerCase();

  const tasks: Array<Promise<EngineRawResult[]>> = [];

  if (runNpm) {
    tasks.push(
      (async () => {
        const resp = await timedFetch(
          `https://registry.npmjs.org/-/v1/search?text=${encodeURIComponent(ctx.query)}&size=5`,
          { Accept: 'application/json', 'User-Agent': 'JuliusSearch/2.0' },
          timeout,
          fetchFn
        );
        if (resp.status === 429) throw new EngineRateLimitError('package_registries', 429);
        if (!resp.ok) return [];
        const data = (await resp.json()) as { objects?: Array<{ package?: Record<string, unknown> }> };
        const items: EngineRawResult[] = [];
        for (const obj of data.objects ?? []) {
          const pkg = obj.package;
          if (!pkg?.name) continue;
          const name = String(pkg.name);
          const version = String(pkg.version || '');
          const desc = String(pkg.description || '');
          const links = (pkg.links as Record<string, unknown> | undefined) ?? {};
          const url = String(links.npm || `https://www.npmjs.com/package/${encodeURIComponent(name)}`);
          items.push({
            title: `npm: ${name}@${version}`,
            url,
            snippet: desc || `npm package ${name} v${version}`,
            publishedAt: pkg.date ? String(pkg.date) : undefined,
            engine: 'package_registries',
          });
        }
        return items;
      })()
    );
  }

  if (runPypi && pkgSlug) {
    tasks.push(
      (async () => {
        const resp = await timedFetch(
          `https://pypi.org/pypi/${encodeURIComponent(pkgSlug)}/json`,
          { Accept: 'application/json', 'User-Agent': 'JuliusSearch/2.0' },
          timeout,
          fetchFn
        );
        if (!resp.ok) return [];
        const data = (await resp.json()) as { info?: Record<string, unknown> };
        const info = data.info;
        if (!info?.name) return [];
        const name = String(info.name);
        const version = String(info.version || '');
        const summary = String(info.summary || '');
        const url = String(info.package_url || `https://pypi.org/project/${encodeURIComponent(name)}/`);
        return [
          {
            title: `PyPI: ${name}==${version}`,
            url,
            snippet: summary || `PyPI package ${name} v${version}`,
            engine: 'package_registries',
          },
        ];
      })()
    );
  }

  if (runCrates) {
    tasks.push(
      (async () => {
        const resp = await timedFetch(
          `https://crates.io/api/v1/crates?q=${encodeURIComponent(ctx.query)}&per_page=5`,
          { Accept: 'application/json', 'User-Agent': 'JuliusSearch/2.0 (https://github.com/adavidjulius/julius)' },
          timeout,
          fetchFn
        );
        if (resp.status === 429) throw new EngineRateLimitError('package_registries', 429);
        if (!resp.ok) return [];
        const data = (await resp.json()) as { crates?: Array<Record<string, unknown>> };
        const items: EngineRawResult[] = [];
        for (const c of data.crates ?? []) {
          const name = String(c.name || '');
          if (!name) continue;
          const ver = String(c.newest_version || c.max_version || '');
          const desc = String(c.description || '').replace(/\s+/g, ' ').trim();
          items.push({
            title: `crates.io: ${name} v${ver}`,
            url: `https://crates.io/crates/${encodeURIComponent(name)}`,
            snippet: desc || `Rust crate ${name} v${ver}`,
            publishedAt: c.updated_at ? String(c.updated_at) : undefined,
            engine: 'package_registries',
          });
        }
        return items;
      })()
    );
  }

  const settled = await Promise.allSettled(tasks);
  const out: EngineRawResult[] = [];
  for (const s of settled) {
    if (s.status === 'fulfilled') out.push(...s.value);
    else if (s.reason instanceof EngineRateLimitError) throw s.reason;
  }
  return out;
}

function reconstructOpenAlexAbstract(inverted: unknown): string {
  if (!inverted || typeof inverted !== 'object') return '';
  const words: Array<[number, string]> = [];
  for (const [token, positions] of Object.entries(inverted as Record<string, unknown>)) {
    if (!Array.isArray(positions)) continue;
    for (const pos of positions) {
      if (typeof pos === 'number') words.push([pos, token]);
    }
  }
  words.sort((a, b) => a[0] - b[0]);
  return words.slice(0, 80).map(([, w]) => w).join(' ');
}

export async function queryScholarlyFree(ctx: EngineContext): Promise<EngineRawResult[]> {
  const fetchFn = ctx.fetchImpl ?? fetch;
  const timeout = ctx.timeoutMs ?? 4500;

  const [arxivSettled, openAlexSettled] = await Promise.allSettled([
    (async (): Promise<EngineRawResult[]> => {
      const url = `https://export.arxiv.org/api/query?search_query=all:${encodeURIComponent(ctx.query)}&start=0&max_results=5&sortBy=relevance`;
      const resp = await timedFetch(url, { Accept: 'application/atom+xml', 'User-Agent': 'JuliusSearch/2.0' }, timeout, fetchFn);
      if (resp.status === 429) throw new EngineRateLimitError('scholarly_free', 429);
      if (!resp.ok) return [];
      const xml = await resp.text();
      return parseAtomEntries(xml, 5).map((e) => ({
        title: `[arXiv] ${e.title}`,
        url: e.link || e.id,
        snippet: e.summary.slice(0, 420),
        publishedAt: e.published || e.updated || undefined,
        engine: 'scholarly_free',
      }));
    })(),
    (async (): Promise<EngineRawResult[]> => {
      const url = `https://api.openalex.org/works?search=${encodeURIComponent(ctx.query)}&per-page=5&select=id,title,publication_year,doi,primary_location,cited_by_count,abstract_inverted_index`;
      const resp = await timedFetch(url, { Accept: 'application/json', 'User-Agent': 'JuliusSearch/2.0' }, timeout, fetchFn);
      if (resp.status === 429) throw new EngineRateLimitError('scholarly_free', 429);
      if (!resp.ok) return [];
      const data = (await resp.json()) as { results?: Array<Record<string, unknown>> };
      const out: EngineRawResult[] = [];
      for (const w of data.results ?? []) {
        const title = stripHtmlTags(String(w.title || ''));
        const primLoc = w.primary_location as { landing_page_url?: string } | undefined;
        const link = String(primLoc?.landing_page_url || w.doi || w.id || '').trim();
        if (!title || !link) continue;
        const abs = reconstructOpenAlexAbstract(w.abstract_inverted_index);
        const year = w.publication_year ?? '';
        const cites = w.cited_by_count ?? 0;
        out.push({
          title: `[OpenAlex ${year}] ${title}`,
          url: link,
          snippet: abs || `Cited by ${cites} (${year})`,
          publishedAt: year ? `${year}-01-01` : undefined,
          engine: 'scholarly_free',
        });
      }
      return out;
    })(),
  ]);

  const out: EngineRawResult[] = [];
  if (arxivSettled.status === 'fulfilled') out.push(...arxivSettled.value);
  if (openAlexSettled.status === 'fulfilled') out.push(...openAlexSettled.value);
  return out;
}

function unwrapDuckDuckGoUrl(rawHref: string): string {
  const decoded = decodeHtmlEntities(rawHref).trim();
  if (!decoded) return '';
  if (decoded.startsWith('//')) {
    return unwrapDuckDuckGoUrl(`https:${decoded}`);
  }
  try {
    const parsed = new URL(decoded, 'https://html.duckduckgo.com');
    const uddg = parsed.searchParams.get('uddg');
    if (uddg && (uddg.startsWith('http://') || uddg.startsWith('https://'))) {
      return uddg;
    }
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      if (!parsed.hostname.includes('duckduckgo.com') || parsed.pathname !== '/l/') {
        return parsed.toString();
      }
    }
  } catch {
    // ignore invalid URL
  }
  return '';
}

function parseDdgHtml(html: string): EngineRawResult[] {
  const out: EngineRawResult[] = [];
  // Match result__a anchor + optional result__snippet
  const blocks = html.split(/<div\b[^>]*class="[^"]*result(?:__body|\s+results_links)[^"]*"[^>]*>/i);
  for (const blk of blocks.slice(1)) {
    const linkMatch = blk.match(/<a\b[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>([\s\S]*?)<\/a>/i);
    if (!linkMatch?.[1]) continue;
    const url = unwrapDuckDuckGoUrl(linkMatch[1]);
    const title = stripHtmlTags(linkMatch[2] ?? '');
    const snippetMatch = blk.match(/<(?:a|div|span)\b[^>]*class="[^"]*result__snippet[^"]*"[^>]*>([\s\S]*?)<\/(?:a|div|span)>/i);
    const snippet = stripHtmlTags(snippetMatch?.[1] ?? '');
    if (title && url) {
      out.push({ title, url, snippet: snippet || title, engine: 'ddg_web' });
    }
    if (out.length >= 10) break;
  }

  // Fallback Lite table parser if HTML parser matched 0
  if (out.length === 0) {
    const liteRe = /<a\b[^>]*rel="nofollow"[^>]*class="[^"]*result-link[^"]*"[^>]*href="([^"]+)"[^>]*>([\s\S]*?)<\/a>/gi;
    let m: RegExpExecArray | null;
    while ((m = liteRe.exec(html)) !== null && out.length < 10) {
      const url = unwrapDuckDuckGoUrl(m[1] ?? '');
      const title = stripHtmlTags(m[2] ?? '');
      if (title && url) {
        out.push({ title, url, snippet: title, engine: 'ddg_web' });
      }
    }
  }

  return out;
}

export async function queryDdgWeb(ctx: EngineContext): Promise<EngineRawResult[]> {
  const fetchFn = ctx.fetchImpl ?? fetch;
  const timeout = ctx.timeoutMs ?? 4500;
  const expanded = expandFactualQuery(ctx.query, ctx.topic);
  const q = buildDomainQuery(expanded, ctx.domains);
  const dfMap: Record<SearchFreshness, string> = { day: 'd', week: 'w', month: 'm', year: 'y' };
  const df = ctx.freshness ? `&df=${dfMap[ctx.freshness]}` : '';

  const headers = {
    'User-Agent': pickUserAgent(),
    Accept: 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
    'Accept-Language': 'en-US,en;q=0.9',
  };

  let results: EngineRawResult[] = [];

  // 1. HTML endpoint
  const htmlResp = await timedFetch(
    `https://html.duckduckgo.com/html/?q=${encodeURIComponent(q)}${df}`,
    headers,
    timeout,
    fetchFn
  );
  if (htmlResp.status === 429 || htmlResp.status === 202) {
    throw new EngineRateLimitError('ddg_web', htmlResp.status);
  }
  if (htmlResp.ok) {
    const html = await htmlResp.text();
    if (/anomaly\.js|challenge-form|bots use duckduckgo/i.test(html)) {
      throw new EngineRateLimitError('ddg_web', 429, 'DuckDuckGo anti-bot challenge detected');
    }
    results = parseDdgHtml(html);
  }

  // 2. Lite endpoint fallback if HTML returned 0
  if (results.length === 0) {
    const liteResp = await timedFetch(
      `https://lite.duckduckgo.com/lite/?q=${encodeURIComponent(q)}${df}`,
      headers,
      timeout,
      fetchFn
    );
    if (liteResp.status === 429 || liteResp.status === 202) {
      throw new EngineRateLimitError('ddg_web', liteResp.status);
    }
    if (liteResp.ok) {
      const liteHtml = await liteResp.text();
      if (/anomaly\.js|challenge-form|bots use duckduckgo/i.test(liteHtml)) {
        throw new EngineRateLimitError('ddg_web', 429, 'DuckDuckGo Lite anti-bot challenge detected');
      }
      results = parseDdgHtml(liteHtml);
    }
  }

  // 3. Instant Answer JSON enrichment
  if (results.length < 3) {
    try {
      const iaResp = await timedFetch(
        `https://api.duckduckgo.com/?q=${encodeURIComponent(expanded)}&format=json&no_html=1&skip_disambig=1`,
        { Accept: 'application/json', 'User-Agent': 'JuliusSearch/2.0' },
        2500,
        fetchFn
      );
      if (iaResp.ok) {
        const ia = (await iaResp.json()) as Record<string, unknown>;
        const absUrl = String(ia.AbstractURL || '').trim();
        const absText = String(ia.AbstractText || '').trim();
        const heading = String(ia.Heading || expanded).trim();
        if (absUrl && absText) {
          results.push({ title: heading, url: absUrl, snippet: absText.slice(0, 400), engine: 'ddg_web' });
        }
        const related = Array.isArray(ia.RelatedTopics) ? (ia.RelatedTopics as Array<Record<string, unknown>>) : [];
        for (const rt of related.slice(0, 4)) {
          const fu = String(rt.FirstURL || '').trim();
          const txt = String(rt.Text || '').trim();
          if (fu && txt) {
            results.push({ title: txt.split(' - ')[0] || expanded, url: fu, snippet: txt.slice(0, 350), engine: 'ddg_web' });
          }
        }
      }
    } catch {
      // non-fatal
    }
  }

  return results;
}

function unwrapBingUrl(rawUrl: string): string {
  const clean = decodeHtmlEntities(rawUrl).trim();
  try {
    const parsed = new URL(clean);
    if (parsed.hostname.endsWith('bing.com') && parsed.pathname.includes('apiclick')) {
      const target = parsed.searchParams.get('url');
      if (target && (target.startsWith('http://') || target.startsWith('https://'))) {
        return target;
      }
    }
    return parsed.toString();
  } catch {
    return clean;
  }
}

export async function queryBingRss(ctx: EngineContext): Promise<EngineRawResult[]> {
  const fetchFn = ctx.fetchImpl ?? fetch;
  const q = buildDomainQuery(expandFactualQuery(ctx.query, ctx.topic), ctx.domains);
  // Bing News RSS returns genuine live results; bing.com/search?format=rss frequently serves unrelated promo links.
  const endpoint = `https://www.bing.com/news/search?format=rss&q=${encodeURIComponent(q)}`;

  const resp = await timedFetch(
    endpoint,
    { Accept: 'application/rss+xml, application/xml, text/xml', 'User-Agent': pickUserAgent() },
    ctx.timeoutMs ?? 4500,
    fetchFn
  );
  if (resp.status === 429) throw new EngineRateLimitError('bing_rss', 429);
  if (!resp.ok) throw new Error(`Bing RSS HTTP ${resp.status}`);

  const xml = await resp.text();
  const items = parseRssItems(xml, 10);
  return items
    .map((it) => ({
      title: it.title,
      url: unwrapBingUrl(it.link),
      snippet: it.description || it.title,
      publishedAt: it.pubDate || undefined,
      engine: 'bing_rss',
    }))
    .filter((it) => !/free-office-online-for-the-web|officeonlineserver|microsoft\.com\/en-us\/microsoft-365/i.test(it.url));
}

export const ENGINE_REGISTRY: Record<string, (ctx: EngineContext) => Promise<EngineRawResult[]>> = {
  searxng: querySearxng,
  hn_algolia: queryHnAlgolia,
  wikipedia: queryWikipedia,
  google_news_rss: queryGoogleNewsRss,
  github_search: queryGitHubSearch,
  package_registries: queryPackageRegistries,
  scholarly_free: queryScholarlyFree,
  ddg_web: queryDdgWeb,
  bing_rss: queryBingRss,
};

export const ALL_ENGINE_NAMES = Object.keys(ENGINE_REGISTRY);
