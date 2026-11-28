import dns from 'node:dns/promises';
import net from 'node:net';
import type { DnsLookupLike, FetchLike } from './types.js';

export interface UrlValidationResult {
  ok: boolean;
  reason: string;
  resolvedIps?: string[];
}

export interface SafeFetchOptions {
  method?: string;
  headers?: Record<string, string>;
  timeoutMs?: number;
  maxRedirects?: number;
  maxBytes?: number;
  allowLocalhostOrigins?: string[];
  fetchImpl?: FetchLike;
  dnsLookup?: DnsLookupLike;
  skipSsrf?: boolean;
}

export interface SafeFetchResponse {
  status: number;
  headers: Headers;
  finalUrl: string;
  redirects: number;
  bodyBytes: Uint8Array;
  bodyText: string;
  truncatedBytes: boolean;
}

const BLOCKED_HOSTNAMES = new Set([
  'localhost',
  'localhost.localdomain',
  'ip6-localhost',
  'ip6-loopback',
  'metadata.google.internal',
  'metadata',
]);

function parseIpv4Octets(ip: string): [number, number, number, number] | null {
  const parts = ip.split('.');
  if (parts.length !== 4) return null;
  const nums: number[] = [];
  for (const part of parts) {
    if (!/^\d{1,3}$/.test(part)) return null;
    const n = Number(part);
    if (!Number.isInteger(n) || n < 0 || n > 255) return null;
    nums.push(n);
  }
  return [nums[0]!, nums[1]!, nums[2]!, nums[3]!];
}

export function isDisallowedIp(rawIp: string): boolean {
  const clean = rawIp.trim().replace(/^\[|\]$/g, '').split('%', 1)[0]!.toLowerCase();
  if (!clean) return true;

  const ipType = net.isIP(clean);
  if (ipType === 4) {
    const octets = parseIpv4Octets(clean);
    if (!octets) return true;
    const [o1, o2, o3] = octets;

    if (o1 === 0) return true; // 0.0.0.0/8 unspecified
    if (o1 === 10) return true; // RFC1918 10.0.0.0/8
    if (o1 === 100 && o2 >= 64 && o2 <= 127) return true; // RFC6598 CGNAT
    if (o1 === 127) return true; // Loopback 127.0.0.0/8
    if (o1 === 169 && o2 === 254) return true; // Link-local & cloud metadata
    if (o1 === 172 && o2 >= 16 && o2 <= 31) return true; // RFC1918 172.16.0.0/12
    if (o1 === 192 && o2 === 0 && o3 === 0) return true; // 192.0.0.0/24
    if (o1 === 192 && o2 === 0 && o3 === 2) return true; // TEST-NET-1
    if (o1 === 192 && o2 === 168) return true; // RFC1918 192.168.0.0/16
    if (o1 === 198 && (o2 === 18 || o2 === 19)) return true; // Benchmark 198.18.0.0/15
    if (o1 === 198 && o2 === 51 && o3 === 100) return true; // TEST-NET-2
    if (o1 === 203 && o2 === 0 && o3 === 113) return true; // TEST-NET-3
    if (o1 >= 224) return true; // Multicast & reserved/broadcast
    return false;
  }

  if (ipType === 6) {
    if (clean === '::' || clean === '::1' || /^0{0,4}(:0{0,4}){6}:0{0,3}[01]$/.test(clean)) {
      return true;
    }
    // IPv4-mapped IPv6 (::ffff:a.b.c.d or ::ffff:xxxx:yyyy)
    const v4MappedDotted = clean.match(/^::ffff:(\d+\.\d+\.\d+\.\d+)$/);
    if (v4MappedDotted?.[1]) {
      return isDisallowedIp(v4MappedDotted[1]);
    }
    const v4MappedHex = clean.match(/^::ffff:([0-9a-f]{1,4}):([0-9a-f]{1,4})$/);
    if (v4MappedHex?.[1] && v4MappedHex?.[2]) {
      const hi = parseInt(v4MappedHex[1], 16);
      const lo = parseInt(v4MappedHex[2], 16);
      const ipv4 = `${(hi >> 8) & 0xff}.${hi & 0xff}.${(lo >> 8) & 0xff}.${lo & 0xff}`;
      return isDisallowedIp(ipv4);
    }
    // NAT64 prefix 64:ff9b::/96
    if (clean.startsWith('64:ff9b:')) {
      const tailMatch = clean.match(/(\d+\.\d+\.\d+\.\d+)$/);
      if (tailMatch?.[1]) return isDisallowedIp(tailMatch[1]);
    }
    // fe80::/10 link-local, fc00::/7 unique local, ff00::/8 multicast
    const firstHextet = clean.split(':', 1)[0] || '';
    if (/^(fe[89ab]|fc|fd|ff)/i.test(firstHextet)) {
      return true;
    }
    return false;
  }

  return true;
}

async function defaultDnsLookup(hostname: string): Promise<Array<{ address: string; family: number }>> {
  const res = await dns.lookup(hostname, { all: true });
  return res.map((entry) => ({ address: entry.address, family: entry.family }));
}

export async function validatePublicUrl(
  rawUrl: string,
  options?: { allowLocalhostOrigins?: string[]; dnsLookup?: DnsLookupLike }
): Promise<UrlValidationResult> {
  let parsed: URL;
  try {
    parsed = new URL(rawUrl);
  } catch {
    return { ok: false, reason: `Invalid URL '${rawUrl}'. Must start with http:// or https://` };
  }

  if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
    return {
      ok: false,
      reason: `Invalid URL scheme '${parsed.protocol.replace(':', '')}'. Must start with http:// or https://`,
    };
  }

  const host = parsed.hostname.trim().replace(/^\[|\]$/g, '').replace(/\.$/, '').toLowerCase();
  if (!host) {
    return { ok: false, reason: `URL '${rawUrl}' is missing a valid hostname.` };
  }

  if (process.env.JULIUS_ALLOW_PRIVATE_FETCH === '1') {
    return { ok: true, reason: '' };
  }

  if (options?.allowLocalhostOrigins?.some((origin) => origin.toLowerCase() === parsed.origin.toLowerCase())) {
    return { ok: true, reason: '' };
  }

  if (BLOCKED_HOSTNAMES.has(host) || host.endsWith('.local') || host.endsWith('.internal')) {
    return { ok: false, reason: `Blocked private/local metadata host '${host}' (SSRF policy).` };
  }

  const stripped = host.split('%', 1)[0]!;
  if (net.isIP(stripped) !== 0) {
    if (isDisallowedIp(stripped)) {
      return { ok: false, reason: `Blocked non-public IP address '${host}' (SSRF policy).` };
    }
    return { ok: true, reason: '', resolvedIps: [stripped] };
  }

  const lookupFn = options?.dnsLookup ?? defaultDnsLookup;
  let records: Array<{ address: string; family: number }>;
  try {
    records = await lookupFn(host);
  } catch (err) {
    return {
      ok: false,
      reason: `DNS resolution failed for '${host}': ${err instanceof Error ? err.message : String(err)}`,
    };
  }

  if (!records || records.length === 0) {
    return { ok: false, reason: `No IP addresses resolved for '${host}'.` };
  }

  const resolvedIps: string[] = [];
  for (const rec of records) {
    if (isDisallowedIp(rec.address)) {
      return {
        ok: false,
        reason: `Blocked DNS target '${host}' resolving to private/internal IP '${rec.address}' (SSRF policy).`,
      };
    }
    resolvedIps.push(rec.address);
  }

  return { ok: true, reason: '', resolvedIps };
}

async function readResponseWithCap(
  response: Response,
  maxBytes: number
): Promise<{ bytes: Uint8Array; truncated: boolean }> {
  if (!response.body) {
    return { bytes: new Uint8Array(0), truncated: false };
  }
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  let truncated = false;

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      if (!value || value.byteLength === 0) continue;
      if (total + value.byteLength > maxBytes) {
        const remaining = maxBytes - total;
        if (remaining > 0) {
          chunks.push(value.subarray(0, remaining));
          total += remaining;
        }
        truncated = true;
        await reader.cancel().catch(() => {});
        break;
      }
      chunks.push(value);
      total += value.byteLength;
    }
  } finally {
    reader.releaseLock();
  }

  const merged = new Uint8Array(total);
  let offset = 0;
  for (const c of chunks) {
    merged.set(c, offset);
    offset += c.byteLength;
  }
  return { bytes: merged, truncated };
}

export async function safeFetch(rawUrl: string, options: SafeFetchOptions = {}): Promise<SafeFetchResponse> {
  const fetchFn: FetchLike = options.fetchImpl ?? fetch;
  const maxRedirects = options.maxRedirects ?? 5;
  const maxBytes = options.maxBytes ?? 2 * 1024 * 1024;
  const timeoutMs = options.timeoutMs ?? 8000;
  const method = (options.method ?? 'GET').toUpperCase();

  let currentUrl = rawUrl;
  let redirects = 0;

  while (true) {
    if (!options.skipSsrf) {
      const validation = await validatePublicUrl(currentUrl, {
        allowLocalhostOrigins: options.allowLocalhostOrigins,
        dnsLookup: options.dnsLookup,
      });
      if (!validation.ok) {
        throw new Error(validation.reason);
      }
    }

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(new Error(`Request timeout after ${timeoutMs}ms`)), timeoutMs);
    let resp: Response;
    try {
      resp = await fetchFn(currentUrl, {
        method,
        headers: options.headers,
        redirect: 'manual',
        signal: controller.signal,
      });
    } finally {
      clearTimeout(timer);
    }

    if (resp.status >= 300 && resp.status < 400) {
      const location = resp.headers.get('location');
      if (!location) {
        const { bytes, truncated } = await readResponseWithCap(resp, maxBytes);
        return {
          status: resp.status,
          headers: resp.headers,
          finalUrl: currentUrl,
          redirects,
          bodyBytes: bytes,
          bodyText: new TextDecoder('utf-8', { fatal: false }).decode(bytes),
          truncatedBytes: truncated,
        };
      }
      if (redirects >= maxRedirects) {
        throw new Error(`Exceeded maximum redirect hops (${maxRedirects}) starting from '${rawUrl}'`);
      }
      currentUrl = new URL(location, currentUrl).toString();
      redirects += 1;
      await resp.body?.cancel().catch(() => {});
      continue;
    }

    const { bytes, truncated } =
      method === 'HEAD' ? { bytes: new Uint8Array(0), truncated: false } : await readResponseWithCap(resp, maxBytes);

    return {
      status: resp.status,
      headers: resp.headers,
      finalUrl: currentUrl,
      redirects,
      bodyBytes: bytes,
      bodyText: new TextDecoder('utf-8', { fatal: false }).decode(bytes),
      truncatedBytes: truncated,
    };
  }
}
