import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { getDefaultSearchCache, SearchCache, TTL_GITHUB_LINK_MS } from './cache.js';
import { parseAtomEntries } from './html_utils.js';
import type { FetchLike, GitHubInspectMode, GitHubInspectOptions, GitHubInspectResult } from './types.js';

const execFileAsync = promisify(execFile);

let cachedGhCliToken: string | null | undefined;
let cachedGhTokenCheckedAt = 0;
const GH_TOKEN_CACHE_MS = 5 * 60 * 1000;

export function resetGitHubTokenCache(): void {
  cachedGhCliToken = undefined;
  cachedGhTokenCheckedAt = 0;
}

export async function resolveGitHubToken(): Promise<string | null> {
  const envToken = process.env.GITHUB_TOKEN?.trim() || process.env.GH_TOKEN?.trim();
  if (envToken) return envToken;

  const now = Date.now();
  if (cachedGhCliToken !== undefined && now - cachedGhTokenCheckedAt < GH_TOKEN_CACHE_MS) {
    return cachedGhCliToken;
  }

  try {
    const { stdout } = await execFileAsync('gh', ['auth', 'token'], {
      shell: false,
      timeout: 1500,
      windowsHide: true,
    });
    const tok = stdout.trim();
    cachedGhCliToken = tok || null;
  } catch {
    cachedGhCliToken = null;
  }
  cachedGhTokenCheckedAt = now;
  return cachedGhCliToken;
}

export interface ParsedGitHubTarget {
  owner: string;
  repo: string;
  inferredMode: GitHubInspectMode;
  ref?: string;
  path?: string;
  issueNumber?: number;
}

export function parseGitHubTarget(rawTarget: string): ParsedGitHubTarget | null {
  const trimmed = rawTarget.trim().replace(/[.,;:!?)]+$/, '');
  if (!trimmed) return null;

  // Accept "owner/repo" or "owner/repo/..."
  if (!trimmed.includes('://')) {
    const clean = trimmed.replace(/^github\.com\//i, '').replace(/\.git$/i, '');
    const parts = clean.split('/').filter(Boolean);
    if (parts.length >= 2) {
      return {
        owner: parts[0]!,
        repo: parts[1]!,
        inferredMode: parts.length > 2 ? 'file' : 'overview',
        path: parts.length > 2 ? parts.slice(2).join('/') : undefined,
      };
    }
    return null;
  }

  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return null;
  }
  if (!parsed.hostname.toLowerCase().endsWith('github.com')) {
    return null;
  }

  const parts = parsed.pathname.split('/').filter(Boolean);
  if (parts.length < 2) return null;

  const owner = parts[0]!;
  const repo = parts[1]!.replace(/\.git$/i, '');
  const sub = parts[2]?.toLowerCase();

  if (sub === 'blob' && parts.length >= 5) {
    return {
      owner,
      repo,
      inferredMode: 'file',
      ref: parts[3],
      path: parts.slice(4).join('/'),
    };
  }
  if (sub === 'tree' && parts.length >= 4) {
    return {
      owner,
      repo,
      inferredMode: 'tree',
      ref: parts[3],
      path: parts.slice(4).join('/'),
    };
  }
  if (sub === 'releases') {
    return { owner, repo, inferredMode: 'releases' };
  }
  if (sub === 'issues' || sub === 'pull') {
    const num = parts[3] && /^\d+$/.test(parts[3]) ? Number(parts[3]) : undefined;
    return { owner, repo, inferredMode: 'issues', issueNumber: num };
  }

  return { owner, repo, inferredMode: 'overview' };
}

export interface GitHubClientConfig {
  webBaseUrl?: string;
  apiBaseUrl?: string;
  rawBaseUrl?: string;
  fetchImpl?: FetchLike;
  cache?: SearchCache;
  token?: string | null;
}

async function fetchWithTimeout(
  url: string,
  headers: Record<string, string>,
  timeoutMs: number,
  fetchImpl: FetchLike
): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(new Error(`Timeout after ${timeoutMs}ms`)), timeoutMs);
  try {
    return await fetchImpl(url, { method: 'GET', headers, signal: controller.signal });
  } finally {
    clearTimeout(timer);
  }
}

export async function inspectGitHub(
  options: GitHubInspectOptions,
  config?: GitHubClientConfig
): Promise<GitHubInspectResult> {
  const startMs = Date.now();
  const parsed = parseGitHubTarget(options.target);
  if (!parsed) {
    return {
      owner: '',
      repo: '',
      mode: options.mode ?? 'overview',
      url: options.target,
      data: {},
      markdown: `Invalid GitHub target '${options.target}'. Expected 'owner/repo' or 'https://github.com/owner/repo'.`,
      zeroQuota: false,
      cacheHit: false,
      latencyMs: Date.now() - startMs,
      error: 'invalid_target',
    };
  }

  const mode: GitHubInspectMode = options.mode ?? parsed.inferredMode ?? 'overview';
  const owner = parsed.owner;
  const repo = parsed.repo;
  const targetPath = (options.path || parsed.path || '').replace(/^\/+/, '');
  const ref = options.ref || parsed.ref || '';
  const query = (options.query || '').trim();
  const maxItems = Math.min(20, Math.max(1, options.maxItems ?? 10));

  const webBase = (config?.webBaseUrl ?? 'https://github.com').replace(/\/$/, '');
  const apiBase = (config?.apiBaseUrl ?? 'https://api.github.com').replace(/\/$/, '');
  const rawBase = (config?.rawBaseUrl ?? 'https://raw.githubusercontent.com').replace(/\/$/, '');
  const fetchImpl = config?.fetchImpl ?? fetch;
  const cache = config?.cache ?? getDefaultSearchCache();

  const cacheKey = cache.makeKey('github_inspect', {
    owner,
    repo,
    mode,
    targetPath,
    ref,
    query,
    issueNumber: parsed.issueNumber,
    maxItems,
  });

  if (!options.skipCache) {
    const cached = cache.get<GitHubInspectResult>(cacheKey);
    if (cached) {
      return {
        ...cached,
        cacheHit: true,
        latencyMs: Math.max(1, Date.now() - startMs),
      };
    }
  }

  const token = config?.token !== undefined ? config.token : await resolveGitHubToken();
  const apiHeaders: Record<string, string> = {
    Accept: 'application/vnd.github+json',
    'User-Agent': 'Julius-GitHub-Inspector/2.0',
    'X-GitHub-Api-Version': '2022-11-28',
  };
  if (token) {
    apiHeaders.Authorization = `Bearer ${token}`;
  }

  const rawHeaders: Record<string, string> = {
    'User-Agent': 'Julius-GitHub-Inspector/2.0',
    Accept: 'text/plain, text/markdown, application/atom+xml, */*',
  };

  let rateLimitRemaining: number | null = null;
  const updateRateLimit = (resp: Response) => {
    const hdr = resp.headers.get('x-ratelimit-remaining');
    if (hdr !== null && /^\d+$/.test(hdr)) {
      rateLimitRemaining = Number(hdr);
    }
  };

  try {
    // 1. RELEASES MODE — Zero-quota Atom feed first!
    if (mode === 'releases') {
      const atomUrl = `${webBase}/${owner}/${repo}/releases.atom`;
      let atomEntries: ReturnType<typeof parseAtomEntries> = [];
      try {
        const atomResp = await fetchWithTimeout(atomUrl, rawHeaders, 4500, fetchImpl);
        if (atomResp.ok) {
          const atomXml = await atomResp.text();
          atomEntries = parseAtomEntries(atomXml, maxItems);
        }
      } catch {
        // fallback to REST API below
      }

      if (atomEntries.length > 0) {
        const lines = [
          `# ${owner}/${repo} — Latest Releases (Zero-Quota Atom Feed)`,
          `Source: ${webBase}/${owner}/${repo}/releases`,
          '',
        ];
        for (const e of atomEntries) {
          const dateStr = e.updated || e.published || '';
          const summary = e.summary ? ` — ${e.summary.slice(0, 200)}` : '';
          lines.push(`- **${e.title || 'Release'}** (${dateStr || 'n/a'}): ${e.link}${summary}`);
        }
        const out: GitHubInspectResult = {
          owner,
          repo,
          mode,
          url: `${webBase}/${owner}/${repo}/releases`,
          data: { releases: atomEntries, source: 'releases.atom' },
          markdown: lines.join('\n'),
          zeroQuota: true,
          rateLimitRemaining: null,
          cacheHit: false,
          latencyMs: Date.now() - startMs,
        };
        cache.set(cacheKey, out, TTL_GITHUB_LINK_MS);
        return out;
      }

      // Fallback to GitHub REST releases API
      const apiUrl = `${apiBase}/repos/${owner}/${repo}/releases?per_page=${maxItems}`;
      const resp = await fetchWithTimeout(apiUrl, apiHeaders, 5000, fetchImpl);
      updateRateLimit(resp);
      if (!resp.ok) {
        throw new Error(`GitHub releases HTTP ${resp.status}`);
      }
      const releases = (await resp.json()) as Array<Record<string, unknown>>;
      const lines = [
        `# ${owner}/${repo} — Releases`,
        `Source: ${webBase}/${owner}/${repo}/releases`,
        '',
      ];
      for (const r of releases.slice(0, maxItems)) {
        const tag = String(r.tag_name || r.name || '');
        const dt = String(r.published_at || r.created_at || '');
        const htmlUrl = String(r.html_url || `${webBase}/${owner}/${repo}/releases`);
        const body = String(r.body || '').replace(/\s+/g, ' ').slice(0, 200);
        lines.push(`- **${tag}** (${dt}): ${htmlUrl}${body ? ` — ${body}` : ''}`);
      }
      const out: GitHubInspectResult = {
        owner,
        repo,
        mode,
        url: `${webBase}/${owner}/${repo}/releases`,
        data: { releases, source: 'api' },
        markdown: lines.join('\n'),
        zeroQuota: false,
        rateLimitRemaining,
        cacheHit: false,
        latencyMs: Date.now() - startMs,
      };
      cache.set(cacheKey, out, TTL_GITHUB_LINK_MS);
      return out;
    }

    // 2. FILE MODE — Zero-quota raw.githubusercontent.com direct fetch!
    if (mode === 'file') {
      const filePath = targetPath || 'README.md';
      const candidateRefs = ref ? [ref] : ['HEAD', 'main', 'master'];
      let fetchedContent = '';
      let fetchedUrl = '';
      let found = false;

      for (const candRef of candidateRefs) {
        const rawUrl = `${rawBase}/${owner}/${repo}/${candRef}/${filePath}`;
        try {
          const resp = await fetchWithTimeout(rawUrl, rawHeaders, 4500, fetchImpl);
          if (resp.ok) {
            fetchedContent = await resp.text();
            fetchedUrl = rawUrl;
            found = true;
            break;
          }
        } catch {
          // try next ref
        }
      }

      if (!found) {
        // Try REST API default branch lookup
        const repoResp = await fetchWithTimeout(`${apiBase}/repos/${owner}/${repo}`, apiHeaders, 4500, fetchImpl);
        updateRateLimit(repoResp);
        if (repoResp.ok) {
          const meta = (await repoResp.json()) as Record<string, unknown>;
          const defBranch = String(meta.default_branch || 'main');
          const rawUrl = `${rawBase}/${owner}/${repo}/${defBranch}/${filePath}`;
          const resp = await fetchWithTimeout(rawUrl, rawHeaders, 4500, fetchImpl);
          if (resp.ok) {
            fetchedContent = await resp.text();
            fetchedUrl = rawUrl;
            found = true;
          }
        }
      }

      if (!found) {
        return {
          owner,
          repo,
          mode,
          url: `${webBase}/${owner}/${repo}/blob/${ref || 'main'}/${filePath}`,
          data: {},
          markdown: `File '${filePath}' not found in ${owner}/${repo}.`,
          zeroQuota: true,
          rateLimitRemaining,
          cacheHit: false,
          latencyMs: Date.now() - startMs,
          error: 'not_found',
        };
      }

      const maxPreview = 16000;
      const truncated = fetchedContent.length > maxPreview;
      const body = truncated
        ? fetchedContent.slice(0, maxPreview) + `\n\n[Truncated at ${maxPreview} characters]`
        : fetchedContent;
      const blobUrl = `${webBase}/${owner}/${repo}/blob/${ref || 'HEAD'}/${filePath}`;
      const md = `# ${owner}/${repo}: \`${filePath}\`\nRaw URL: ${fetchedUrl}\nWeb URL: ${blobUrl}\n\n\`\`\`\n${body}\n\`\`\``;
      const out: GitHubInspectResult = {
        owner,
        repo,
        mode,
        url: blobUrl,
        data: { path: filePath, rawUrl: fetchedUrl, length: fetchedContent.length, truncated },
        markdown: md,
        zeroQuota: true,
        rateLimitRemaining,
        cacheHit: false,
        latencyMs: Date.now() - startMs,
      };
      cache.set(cacheKey, out, TTL_GITHUB_LINK_MS);
      return out;
    }

    // 3. ISSUES MODE
    if (mode === 'issues') {
      let apiUrl: string;
      let webUrl = `${webBase}/${owner}/${repo}/issues`;
      if (parsed.issueNumber) {
        apiUrl = `${apiBase}/repos/${owner}/${repo}/issues/${parsed.issueNumber}`;
        webUrl = `${webBase}/${owner}/${repo}/issues/${parsed.issueNumber}`;
      } else if (query) {
        const q = encodeURIComponent(`repo:${owner}/${repo} ${query}`);
        apiUrl = `${apiBase}/search/issues?q=${q}&per_page=${maxItems}`;
      } else {
        apiUrl = `${apiBase}/repos/${owner}/${repo}/issues?state=open&per_page=${maxItems}`;
      }

      const resp = await fetchWithTimeout(apiUrl, apiHeaders, 5000, fetchImpl);
      updateRateLimit(resp);
      if (!resp.ok) {
        throw new Error(`GitHub issues HTTP ${resp.status}`);
      }
      const payload = (await resp.json()) as unknown;
      const items: Array<Record<string, unknown>> = Array.isArray(payload)
        ? (payload as Array<Record<string, unknown>>)
        : payload && typeof payload === 'object' && Array.isArray((payload as Record<string, unknown>).items)
          ? ((payload as Record<string, unknown>).items as Array<Record<string, unknown>>)
          : [payload as Record<string, unknown>];

      const lines = [`# ${owner}/${repo} — Issues${query ? ` (query: "${query}")` : ''}`, `URL: ${webUrl}`, ''];
      for (const it of items.slice(0, maxItems)) {
        const num = it.number ?? '';
        const title = String(it.title || '');
        const state = String(it.state || 'open');
        const htmlUrl = String(it.html_url || webUrl);
        const bodyPreview = String(it.body || '').replace(/\s+/g, ' ').slice(0, 180);
        lines.push(`- **#${num} [${state}] ${title}** — ${htmlUrl}${bodyPreview ? `\n  ${bodyPreview}` : ''}`);
      }
      const out: GitHubInspectResult = {
        owner,
        repo,
        mode,
        url: webUrl,
        data: { issues: items.slice(0, maxItems) },
        markdown: lines.join('\n'),
        zeroQuota: false,
        rateLimitRemaining,
        cacheHit: false,
        latencyMs: Date.now() - startMs,
      };
      cache.set(cacheKey, out, TTL_GITHUB_LINK_MS);
      return out;
    }

    // 4. TREE MODE
    if (mode === 'tree') {
      const cleanPath = targetPath ? `/${targetPath}` : '';
      const refSuffix = ref ? `?ref=${encodeURIComponent(ref)}` : '';
      const apiUrl = `${apiBase}/repos/${owner}/${repo}/contents${cleanPath}${refSuffix}`;
      const resp = await fetchWithTimeout(apiUrl, apiHeaders, 5000, fetchImpl);
      updateRateLimit(resp);
      if (!resp.ok) {
        throw new Error(`GitHub tree HTTP ${resp.status}`);
      }
      const payload = (await resp.json()) as unknown;
      const entries = Array.isArray(payload) ? (payload as Array<Record<string, unknown>>) : [payload as Record<string, unknown>];
      const webUrl = `${webBase}/${owner}/${repo}${targetPath ? `/tree/${ref || 'HEAD'}/${targetPath}` : ''}`;
      const lines = [`# ${owner}/${repo} — Directory Tree \`${targetPath || '/'}\``, `URL: ${webUrl}`, ''];
      for (const entry of entries.slice(0, 60)) {
        const kind = entry.type === 'dir' ? 'dir ' : 'file';
        const name = String(entry.name || entry.path || '');
        lines.push(`- [${kind}] \`${name}\`${entry.size ? ` (${entry.size} B)` : ''}`);
      }
      const out: GitHubInspectResult = {
        owner,
        repo,
        mode,
        url: webUrl,
        data: { entries: entries.slice(0, 60) },
        markdown: lines.join('\n'),
        zeroQuota: false,
        rateLimitRemaining,
        cacheHit: false,
        latencyMs: Date.now() - startMs,
      };
      cache.set(cacheKey, out, TTL_GITHUB_LINK_MS);
      return out;
    }

    // 5. OVERVIEW MODE (Combines REST repo metadata + zero-quota Atom latest release + raw README excerpt)
    const [repoResult, atomResult, readmeResult] = await Promise.allSettled([
      fetchWithTimeout(`${apiBase}/repos/${owner}/${repo}`, apiHeaders, 4500, fetchImpl),
      fetchWithTimeout(`${webBase}/${owner}/${repo}/releases.atom`, rawHeaders, 3500, fetchImpl),
      fetchWithTimeout(`${rawBase}/${owner}/${repo}/HEAD/README.md`, rawHeaders, 3500, fetchImpl),
    ]);

    let repoMeta: Record<string, unknown> | null = null;
    if (repoResult.status === 'fulfilled') {
      updateRateLimit(repoResult.value);
      if (repoResult.value.ok) {
        repoMeta = (await repoResult.value.json()) as Record<string, unknown>;
      }
    }

    let latestReleases: ReturnType<typeof parseAtomEntries> = [];
    if (atomResult.status === 'fulfilled' && atomResult.value.ok) {
      latestReleases = parseAtomEntries(await atomResult.value.text(), 3);
    }

    let readmeExcerpt = '';
    if (readmeResult.status === 'fulfilled' && readmeResult.value.ok) {
      readmeExcerpt = (await readmeResult.value.text()).slice(0, 3000);
    }

    if (!repoMeta && latestReleases.length === 0 && !readmeExcerpt) {
      throw new Error(`Could not inspect GitHub repository ${owner}/${repo}`);
    }

    const repoUrl = String(repoMeta?.html_url || `${webBase}/${owner}/${repo}`);
    const lines = [`# ${owner}/${repo}`, `URL: ${repoUrl}`];
    if (repoMeta) {
      if (repoMeta.description) lines.push(`Description: ${String(repoMeta.description)}`);
      lines.push(
        `Stars: ${repoMeta.stargazers_count ?? '?'} | Forks: ${repoMeta.forks_count ?? '?'} | Open Issues: ${repoMeta.open_issues_count ?? '?'} | Language: ${repoMeta.language ?? 'n/a'} | Default Branch: ${repoMeta.default_branch ?? 'main'}`
      );
      if (repoMeta.pushed_at) lines.push(`Last Pushed: ${String(repoMeta.pushed_at)}`);
    }
    if (latestReleases.length > 0) {
      lines.push('', '## Latest Releases');
      for (const r of latestReleases) {
        lines.push(`- **${r.title}** (${r.updated || r.published || ''}): ${r.link}`);
      }
    }
    if (readmeExcerpt) {
      lines.push('', '## README Excerpt', readmeExcerpt);
    }

    const out: GitHubInspectResult = {
      owner,
      repo,
      mode: 'overview',
      url: repoUrl,
      data: {
        meta: repoMeta,
        latestReleases,
        hasReadme: Boolean(readmeExcerpt),
      },
      markdown: lines.join('\n'),
      zeroQuota: repoMeta === null,
      rateLimitRemaining,
      cacheHit: false,
      latencyMs: Date.now() - startMs,
    };
    cache.set(cacheKey, out, TTL_GITHUB_LINK_MS);
    return out;
  } catch (err) {
    return {
      owner,
      repo,
      mode,
      url: `${webBase}/${owner}/${repo}`,
      data: {},
      markdown: `GitHub inspection failed for ${owner}/${repo}: ${err instanceof Error ? err.message : String(err)}`,
      zeroQuota: false,
      rateLimitRemaining,
      cacheHit: false,
      latencyMs: Date.now() - startMs,
      error: err instanceof Error ? err.message : String(err),
    };
  }
}
