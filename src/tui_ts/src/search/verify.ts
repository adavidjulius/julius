import { getDefaultSearchCache, SearchCache, TTL_GITHUB_LINK_MS } from './cache.js';
import { extractHtmlTitle } from './html_utils.js';
import { safeFetch } from './ssrf.js';
import type { DnsLookupLike, FetchLike, LinkVerifyResult } from './types.js';

export interface VerifyLinkDeps {
  fetchImpl?: FetchLike;
  dnsLookup?: DnsLookupLike;
  cache?: SearchCache;
  skipCache?: boolean;
  skipSsrf?: boolean;
}

export async function verifyLink(rawUrl: string, deps?: VerifyLinkDeps): Promise<LinkVerifyResult> {
  const startMs = Date.now();
  const cache = deps?.cache ?? getDefaultSearchCache();
  const cacheKey = cache.makeKey('verify_link', { url: rawUrl.trim() });

  if (!deps?.skipCache) {
    const cached = cache.get<LinkVerifyResult>(cacheKey);
    if (cached) {
      return {
        ...cached,
        cacheHit: true,
        latencyMs: Math.max(1, Date.now() - startMs),
      };
    }
  }

  const baseHeaders = {
    'User-Agent': 'JuliusLinkVerifier/2.0 (Engineering Agent)',
    Accept: 'text/html,application/xhtml+xml,application/json,*/*;q=0.8',
  };

  try {
    let resp = await safeFetch(rawUrl, {
      method: 'HEAD',
      headers: baseHeaders,
      timeoutMs: 7000,
      maxRedirects: 5,
      maxBytes: 16384,
      fetchImpl: deps?.fetchImpl,
      dnsLookup: deps?.dnsLookup,
      skipSsrf: deps?.skipSsrf,
    });

    // Fallback to ranged GET when HEAD is rejected or unsupported (403 / 405 / 501)
    if (resp.status === 403 || resp.status === 405 || resp.status === 501) {
      resp = await safeFetch(rawUrl, {
        method: 'GET',
        headers: {
          ...baseHeaders,
          Range: 'bytes=0-4095',
        },
        timeoutMs: 7000,
        maxRedirects: 5,
        maxBytes: 16384,
        fetchImpl: deps?.fetchImpl,
        dnsLookup: deps?.dnsLookup,
        skipSsrf: deps?.skipSsrf,
      });
    }

    const contentType = resp.headers.get('content-type') || '';
    const lastModified = resp.headers.get('last-modified') || null;
    const title = resp.bodyText ? extractHtmlTitle(resp.bodyText) : '';
    const reachable = resp.status >= 200 && resp.status < 400;

    const result: LinkVerifyResult = {
      url: rawUrl,
      reachable,
      statusCode: resp.status,
      finalUrl: resp.finalUrl,
      contentType,
      title,
      lastModified,
      latencyMs: Date.now() - startMs,
      redirects: resp.redirects,
    };

    if (reachable) {
      cache.set(cacheKey, result, TTL_GITHUB_LINK_MS);
    }
    return result;
  } catch (err) {
    return {
      url: rawUrl,
      reachable: false,
      statusCode: null,
      finalUrl: rawUrl,
      contentType: '',
      title: '',
      lastModified: null,
      latencyMs: Date.now() - startMs,
      redirects: 0,
      error: err instanceof Error ? err.message : String(err),
    };
  }
}
