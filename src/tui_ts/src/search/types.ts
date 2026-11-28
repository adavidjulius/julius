export type SearchTopic = 'auto' | 'general' | 'news' | 'code' | 'packages' | 'research';
export type ConcreteSearchTopic = Exclude<SearchTopic, 'auto'>;
export type SearchFreshness = 'day' | 'week' | 'month' | 'year';

export interface SearchQuery {
  query: string;
  maxResults?: number;
  freshness?: SearchFreshness | null;
  topic?: SearchTopic;
  domains?: string[];
  searxngUrl?: string;
  skipCache?: boolean;
  softTimeoutMs?: number;
}

export interface EngineRawResult {
  title: string;
  url: string;
  snippet: string;
  publishedAt?: string;
  engine: string;
}

export interface SearchResult {
  title: string;
  url: string;
  canonicalUrl: string;
  snippet: string;
  engine: string;
  engines: string[];
  score: number;
  publishedAt?: string;
  domain: string;
}

export interface SearchResponse {
  query: string;
  topic: ConcreteSearchTopic;
  freshness?: SearchFreshness | null;
  results: SearchResult[];
  enginesUsed: string[];
  engineErrors: Record<string, string>;
  cacheHit: boolean;
  latencyMs: number;
  searxngOnline: boolean;
}

export interface LinkVerifyResult {
  url: string;
  reachable: boolean;
  statusCode: number | null;
  finalUrl: string;
  contentType: string;
  title: string;
  lastModified: string | null;
  latencyMs: number;
  redirects: number;
  cacheHit?: boolean;
  error?: string;
}

export type GitHubInspectMode = 'overview' | 'file' | 'releases' | 'issues' | 'tree';

export interface GitHubInspectOptions {
  target: string;
  mode?: GitHubInspectMode;
  path?: string;
  query?: string;
  ref?: string;
  maxItems?: number;
  skipCache?: boolean;
}

export interface GitHubInspectResult {
  owner: string;
  repo: string;
  mode: GitHubInspectMode;
  url: string;
  data: Record<string, unknown>;
  markdown: string;
  zeroQuota: boolean;
  rateLimitRemaining?: number | null;
  cacheHit: boolean;
  latencyMs: number;
  error?: string;
}

export interface FetchMarkdownOptions {
  url: string;
  maxChars?: number;
  preferLlmsTxt?: boolean;
  allowJinaFallback?: boolean;
}

export interface FetchMarkdownResult {
  url: string;
  finalUrl: string;
  statusCode: number;
  title: string;
  markdown: string;
  source: 'llms.txt' | 'local_html' | 'raw_text' | 'r.jina.ai';
  truncated: boolean;
  contentType: string;
  latencyMs: number;
  error?: string;
}

export type FetchLike = (input: string | URL | Request, init?: RequestInit) => Promise<Response>;
export type DnsLookupLike = (hostname: string) => Promise<Array<{ address: string; family: number }>>;
