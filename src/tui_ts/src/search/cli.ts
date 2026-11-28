import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { getDefaultSearchCache } from './cache.js';
import { federatedSearch } from './federator.js';
import { inspectGitHub } from './github.js';
import { readUrlAsMarkdown } from './reader.js';
import { getSearchStatus, setupLocalSearxng } from './searxng_setup.js';
import type { GitHubInspectMode, SearchFreshness, SearchTopic } from './types.js';
import { verifyLink } from './verify.js';

async function readStdinText(): Promise<string> {
  const chunks: Buffer[] = [];
  for await (const chunk of process.stdin) {
    chunks.push(Buffer.isBuffer(chunk) ? chunk : Buffer.from(String(chunk)));
  }
  return Buffer.concat(chunks).toString('utf8');
}

function parseJsonPayload(raw?: string): Record<string, unknown> {
  if (!raw || !raw.trim()) return {};
  const parsed = JSON.parse(raw);
  return parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : {};
}

export async function runSearchCli(argv: string[]): Promise<number> {
  const args = [...argv];
  const isJsonMode = args.includes('--json');
  const filtered = args.filter((a) => a !== '--json');
  const command = (filtered[0] || 'status').toLowerCase();

  try {
    if (isJsonMode) {
      let payloadRaw = filtered[1];
      if (payloadRaw === '--stdin') {
        payloadRaw = await readStdinText();
      } else if (payloadRaw === '--file' && filtered[2] && existsSync(filtered[2])) {
        payloadRaw = readFileSync(filtered[2], 'utf8');
      }
      const payload = parseJsonPayload(payloadRaw);

      if (command === 'web_search') {
        const res = await federatedSearch({
          query: String(payload.query || ''),
          maxResults: typeof payload.max_results === 'number' ? payload.max_results : typeof payload.maxResults === 'number' ? payload.maxResults : 6,
          freshness: (payload.freshness as SearchFreshness | null | undefined) ?? null,
          topic: (payload.topic as SearchTopic | undefined) ?? 'auto',
          domains: Array.isArray(payload.domains) ? payload.domains.map(String) : undefined,
          searxngUrl: typeof payload.searxng_url === 'string' ? payload.searxng_url : undefined,
          skipCache: Boolean(payload.skip_cache),
        });
        process.stdout.write(`${JSON.stringify({ ok: true, result: res })}\n`);
        return 0;
      }

      if (command === 'verify_link') {
        const res = await verifyLink(String(payload.url || ''), {
          skipCache: Boolean(payload.skip_cache),
        });
        process.stdout.write(`${JSON.stringify({ ok: true, result: res })}\n`);
        return 0;
      }

      if (command === 'github_inspect') {
        const res = await inspectGitHub({
          target: String(payload.target || ''),
          mode: payload.mode ? (String(payload.mode) as GitHubInspectMode) : undefined,
          path: payload.path ? String(payload.path) : undefined,
          query: payload.query ? String(payload.query) : undefined,
          ref: payload.ref ? String(payload.ref) : undefined,
          skipCache: Boolean(payload.skip_cache),
        });
        process.stdout.write(`${JSON.stringify({ ok: !res.error, result: res })}\n`);
        return res.error ? 1 : 0;
      }

      if (command === 'read_url') {
        const res = await readUrlAsMarkdown({
          url: String(payload.url || ''),
          maxChars: typeof payload.max_chars === 'number' ? payload.max_chars : typeof payload.maxChars === 'number' ? payload.maxChars : 16000,
          preferLlmsTxt: Boolean(payload.prefer_llms_txt ?? payload.preferLlmsTxt),
          allowJinaFallback: payload.allow_jina_fallback !== false && payload.allowJinaFallback !== false,
        });
        process.stdout.write(`${JSON.stringify({ ok: !res.error, result: res })}\n`);
        return res.error ? 1 : 0;
      }

      if (command === 'status') {
        const status = await getSearchStatus();
        process.stdout.write(`${JSON.stringify({ ok: true, result: status })}\n`);
        return 0;
      }

      process.stdout.write(`${JSON.stringify({ ok: false, error: `Unknown JSON search command: ${command}` })}\n`);
      return 1;
    }

    // Human-readable CLI commands (`julius search <subcommand>`)
    if (command === 'status') {
      const st = await getSearchStatus();
      console.log('Julius Free Federated Search Status');
      console.log(`  Local SearXNG : ${st.searxngOnline ? '[ONLINE]' : '[OFFLINE]'} (${st.searxngUrl})`);
      console.log(`  SearXNG Config: ${st.searxngSettingsExists ? 'present' : 'not generated'} (${st.searxngSettingsPath})`);
      console.log(`  GitHub Token  : ${st.ghTokenDetected ? '[DETECTED] (5,000 req/hr)' : 'unauthenticated (60 req/hr + 0-quota raw/atom)'}`);
      console.log(`  Active Engines: ${st.activeFreeEngines.join(', ')}`);
      console.log(`  Cache         : ${st.cache.diskEntries} disk entries (cap ${st.cache.maxEntries}) at ${st.cache.dir}`);
      return 0;
    }

    if (command === 'setup-local') {
      console.log('Setting up local SearXNG sidecar (100% free, unlimited, localhost-only)...');
      const res = await setupLocalSearxng();
      console.log(`  Config : ${res.settingsPath}`);
      console.log(`  Status : ${res.ok ? '[OK]' : '[!]'} ${res.message}`);
      return res.ok ? 0 : 1;
    }

    if (command === 'clear-cache') {
      const { removedDiskEntries } = getDefaultSearchCache().clear();
      console.log(`Cleared web search cache (${removedDiskEntries} disk entries removed).`);
      return 0;
    }

    if (command === 'query') {
      const q = filtered.slice(1).join(' ').trim();
      if (!q) {
        console.error('Usage: julius search query "<search terms>"');
        return 1;
      }
      const res = await federatedSearch({ query: q, maxResults: 6 });
      console.log(`Topic: ${res.topic} | Engines: ${res.enginesUsed.join(', ') || 'none'} | ${res.latencyMs}ms${res.cacheHit ? ' (cache hit)' : ''}`);
      res.results.forEach((r, idx) => {
        console.log(`${idx + 1}. ${r.title}`);
        console.log(`   ${r.url}`);
        if (r.snippet) console.log(`   ${r.snippet.slice(0, 180)}`);
      });
      return 0;
    }

    if (command === 'verify') {
      const targetUrl = filtered[1];
      if (!targetUrl) {
        console.error('Usage: julius search verify "<url>"');
        return 1;
      }
      const res = await verifyLink(targetUrl);
      console.log(JSON.stringify(res, null, 2));
      return res.reachable ? 0 : 1;
    }

    if (command === 'github') {
      const target = filtered[1];
      if (!target) {
        console.error('Usage: julius search github "<owner/repo|url>" [overview|releases|file|issues|tree]');
        return 1;
      }
      const mode = (filtered[2] as GitHubInspectMode | undefined) ?? undefined;
      const res = await inspectGitHub({ target, mode });
      console.log(res.markdown);
      return res.error ? 1 : 0;
    }

    console.error('Usage: julius search <status|setup-local|clear-cache|query|verify|github>');
    return 1;
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    if (isJsonMode) {
      process.stdout.write(`${JSON.stringify({ ok: false, error: msg })}\n`);
    } else {
      console.error(`Search CLI error: ${msg}`);
    }
    return 1;
  }
}

const isMain =
  Boolean(process.argv[1]) &&
  path.resolve(process.argv[1]!) === path.resolve(fileURLToPath(import.meta.url));

if (isMain && !process.env.JULIUS_SEARCH_CLI_NO_AUTO) {
  runSearchCli(process.argv.slice(2)).then((code) => process.exit(code));
}
