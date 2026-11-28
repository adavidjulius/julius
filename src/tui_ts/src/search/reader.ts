import { CircuitBreaker, defaultCircuitBreaker } from './circuit_breaker.js';
import { decodeHtmlEntities, extractHtmlTitle, stripHtmlTags } from './html_utils.js';
import { safeFetch } from './ssrf.js';
import type { DnsLookupLike, FetchLike, FetchMarkdownOptions, FetchMarkdownResult } from './types.js';

function convertTableToMarkdown(tableHtml: string): string {
  const rows: string[][] = [];
  const trRe = /<tr\b[^>]*>([\s\S]*?)<\/tr>/gi;
  let trMatch: RegExpExecArray | null;
  while ((trMatch = trRe.exec(tableHtml)) !== null) {
    const cells: string[] = [];
    const cellRe = /<(t[hd])\b[^>]*>([\s\S]*?)<\/\1>/gi;
    let cellMatch: RegExpExecArray | null;
    while ((cellMatch = cellRe.exec(trMatch[1] ?? '')) !== null) {
      cells.push(stripHtmlTags(cellMatch[2] ?? '').replace(/\|/g, '\\|'));
    }
    if (cells.length > 0) rows.push(cells);
  }
  if (rows.length === 0) return '';
  const colCount = Math.max(...rows.map((r) => r.length));
  const norm = rows.map((r) => [...r, ...Array(colCount - r.length).fill('')]);
  const header = `| ${norm[0]!.join(' | ')} |`;
  const sep = `| ${norm[0]!.map(() => '---').join(' | ')} |`;
  const body = norm.slice(1).map((r) => `| ${r.join(' | ')} |`);
  return `\n\n${[header, sep, ...body].join('\n')}\n\n`;
}

function resolveHref(href: string, baseUrl?: string): string {
  const clean = decodeHtmlEntities(href).trim();
  if (!clean || clean.startsWith('#') || /^javascript:/i.test(clean)) return '';
  if (!baseUrl) return clean;
  try {
    return new URL(clean, baseUrl).toString();
  } catch {
    return clean;
  }
}

export function htmlToMarkdown(html: string, baseUrl?: string): { title: string; markdown: string } {
  const title = extractHtmlTitle(html);

  // Extract main content region when available and substantive
  let body = html;
  const mainMatch = html.match(/<(?:main|article)\b[^>]*>([\s\S]*?)<\/(?:main|article)>/i);
  if (mainMatch?.[1] && mainMatch[1].length > 200) {
    body = mainMatch[1];
  } else {
    const bodyMatch = html.match(/<body\b[^>]*>([\s\S]*?)<\/body>/i);
    if (bodyMatch?.[1]) body = bodyMatch[1];
  }

  // Strip non-content boilerplate tags & comments
  body = body
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/<(script|style|noscript|template|svg|nav|footer|aside|iframe)\b[^>]*>[\s\S]*?<\/\1>/gi, '');

  // Preserve <pre> fenced code blocks with placeholder tokens
  const codePlaceholders: string[] = [];
  body = body.replace(/<pre\b([^>]*)>([\s\S]*?)<\/pre>/gi, (_full, preAttrs: string, inner: string) => {
    const codeMatch = inner.match(/<code\b([^>]*)>([\s\S]*?)<\/code>/i);
    const attrs = `${preAttrs || ''} ${codeMatch?.[1] || ''}`;
    const langMatch = attrs.match(/(?:language-|lang-)([a-zA-Z0-9_+-]+)/i);
    const lang = langMatch?.[1] || '';
    const rawCode = decodeHtmlEntities((codeMatch?.[2] ?? inner).replace(/<br\s*\/?>/gi, '\n').replace(/<[^>]+>/g, ''))
      .replace(/\r\n/g, '\n')
      .trimEnd();
    const token = `___JULIUS_CODE_BLOCK_${codePlaceholders.length}___`;
    codePlaceholders.push(`\n\n\`\`\`${lang}\n${rawCode}\n\`\`\`\n\n`);
    return token;
  });

  // Convert tables
  body = body.replace(/<table\b[^>]*>[\s\S]*?<\/table>/gi, (tbl) => convertTableToMarkdown(tbl));

  // Headings h1..h6
  for (let level = 1; level <= 6; level++) {
    const re = new RegExp(`<h${level}\\b[^>]*>([\\s\\S]*?)<\\/h${level}>`, 'gi');
    body = body.replace(re, (_m, content: string) => {
      const text = stripHtmlTags(content);
      return text ? `\n\n${'#'.repeat(level)} ${text}\n\n` : '\n';
    });
  }

  // Inline code
  body = body.replace(/<code\b[^>]*>([\s\S]*?)<\/code>/gi, (_m, c: string) => {
    const txt = decodeHtmlEntities(c.replace(/<[^>]+>/g, '')).trim();
    return txt ? `\`${txt}\`` : '';
  });

  // Bold & italic
  body = body.replace(/<(?:strong|b)\b[^>]*>([\s\S]*?)<\/(?:strong|b)>/gi, (_m, c: string) => {
    const txt = stripHtmlTags(c);
    return txt ? `**${txt}**` : '';
  });
  body = body.replace(/<(?:em|i)\b[^>]*>([\s\S]*?)<\/(?:em|i)>/gi, (_m, c: string) => {
    const txt = stripHtmlTags(c);
    return txt ? `*${txt}*` : '';
  });

  // Links
  body = body.replace(/<a\b[^>]*href="([^"]*)"[^>]*>([\s\S]*?)<\/a>/gi, (_m, href: string, textHtml: string) => {
    const label = stripHtmlTags(textHtml);
    const resolved = resolveHref(href, baseUrl);
    if (!label) return '';
    return resolved ? `[${label}](${resolved})` : label;
  });

  // Blockquotes, list items, horizontal rules, paragraphs, breaks
  body = body
    .replace(/<blockquote\b[^>]*>([\s\S]*?)<\/blockquote>/gi, (_m, inner: string) => {
      const txt = stripHtmlTags(inner);
      return txt ? `\n\n> ${txt}\n\n` : '\n';
    })
    .replace(/<li\b[^>]*>([\s\S]*?)<\/li>/gi, (_m, inner: string) => {
      const txt = decodeHtmlEntities(inner.replace(/<[^>]+>/g, ' ')).replace(/\s+/g, ' ').trim();
      return txt ? `\n- ${txt}` : '';
    })
    .replace(/<hr\b[^>]*\/?>/gi, '\n\n---\n\n')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(?:p|div|section|tr|ul|ol|header)>/gi, '\n\n')
    .replace(/<[^>]+>/g, ' ');

  let md = decodeHtmlEntities(body)
    .replace(/[ \t]+\n/g, '\n')
    .replace(/\n[ \t]+/g, '\n')
    .replace(/[ \t]{2,}/g, ' ')
    .replace(/\n{3,}/g, '\n\n')
    .trim();

  // Restore protected code blocks cleanly
  for (let i = 0; i < codePlaceholders.length; i++) {
    md = md.replace(`___JULIUS_CODE_BLOCK_${i}___`, codePlaceholders[i]!);
  }
  md = md.replace(/\n{3,}/g, '\n\n').trim();

  return { title, markdown: md };
}

export function isLikelyJsSpaShell(rawHtml: string, extractedMarkdown: string): boolean {
  if (extractedMarkdown.trim().length >= 250) return false;
  return /(<div\s+id=["'](?:root|app|__next)["']\s*>\s*<\/div>|__NEXT_DATA__|enable javascript|you need to enable javascript)/i.test(
    rawHtml
  );
}

export interface ReaderDeps {
  fetchImpl?: FetchLike;
  dnsLookup?: DnsLookupLike;
  circuitBreaker?: CircuitBreaker;
  skipSsrf?: boolean;
}

export async function readUrlAsMarkdown(
  options: FetchMarkdownOptions,
  deps?: ReaderDeps
): Promise<FetchMarkdownResult> {
  const startMs = Date.now();
  const maxChars = options.maxChars && options.maxChars > 0 ? options.maxChars : 16000;
  const breaker = deps?.circuitBreaker ?? defaultCircuitBreaker;

  const truncate = (txt: string): { text: string; truncated: boolean } => {
    if (txt.length <= maxChars) return { text: txt, truncated: false };
    return { text: `${txt.slice(0, maxChars)}\n\n[Truncated at ${maxChars} characters]`, truncated: true };
  };

  try {
    // 1. Optional llms.txt fast-path for doc sites when preferLlmsTxt is enabled
    if (options.preferLlmsTxt) {
      try {
        const parsed = new URL(options.url);
        const llmsUrl = `${parsed.origin}/llms.txt`;
        const llmsResp = await safeFetch(llmsUrl, {
          timeoutMs: 2500,
          maxBytes: 512 * 1024,
          headers: { Accept: 'text/plain, text/markdown;q=0.9', 'User-Agent': 'JuliusReader/2.0' },
          fetchImpl: deps?.fetchImpl,
          dnsLookup: deps?.dnsLookup,
          skipSsrf: deps?.skipSsrf,
        });
        const ct = (llmsResp.headers.get('content-type') || '').toLowerCase();
        if (
          llmsResp.status >= 200 &&
          llmsResp.status < 300 &&
          llmsResp.bodyText.trim().length > 80 &&
          !/<!doctype\s+html|<html\b/i.test(llmsResp.bodyText.slice(0, 300)) &&
          (!ct || ct.includes('text/') || ct.includes('markdown'))
        ) {
          const { text, truncated } = truncate(llmsResp.bodyText.trim());
          return {
            url: options.url,
            finalUrl: llmsResp.finalUrl,
            statusCode: llmsResp.status,
            title: `${parsed.hostname} (llms.txt)`,
            markdown: text,
            source: 'llms.txt',
            truncated,
            contentType: ct || 'text/markdown',
            latencyMs: Date.now() - startMs,
          };
        }
      } catch {
        // Proceed with normal fetch
      }
    }

    // 2. Direct SSRF-guarded fetch (2 MiB cap)
    const resp = await safeFetch(options.url, {
      timeoutMs: 12000,
      maxBytes: 2 * 1024 * 1024,
      headers: {
        Accept: 'text/markdown, text/html;q=0.9, application/json;q=0.8, text/plain;q=0.8',
        'User-Agent': 'JuliusReader/2.0 (Engineering Agent)',
      },
      fetchImpl: deps?.fetchImpl,
      dnsLookup: deps?.dnsLookup,
      skipSsrf: deps?.skipSsrf,
    });

    if (resp.truncatedBytes && resp.bodyBytes.byteLength >= 2 * 1024 * 1024) {
      return {
        url: options.url,
        finalUrl: resp.finalUrl,
        statusCode: resp.status,
        title: '',
        markdown: '',
        source: 'local_html',
        truncated: true,
        contentType: resp.headers.get('content-type') || '',
        latencyMs: Date.now() - startMs,
        error: `Response exceeded 2 MiB size limit for '${options.url}'.`,
      };
    }

    const contentType = (resp.headers.get('content-type') || '').toLowerCase();
    const isHtml = contentType.includes('html') || /^\s*<!doctype|^\s*<html/i.test(resp.bodyText.slice(0, 300));

    if (!isHtml) {
      const { text, truncated } = truncate(resp.bodyText.trim());
      return {
        url: options.url,
        finalUrl: resp.finalUrl,
        statusCode: resp.status,
        title: '',
        markdown: text,
        source: 'raw_text',
        truncated,
        contentType,
        latencyMs: Date.now() - startMs,
      };
    }

    const { title, markdown } = htmlToMarkdown(resp.bodyText, resp.finalUrl);

    // 3. Optional keyless r.jina.ai fallback ONLY on empty JS SPA shells
    if (
      options.allowJinaFallback !== false &&
      isLikelyJsSpaShell(resp.bodyText, markdown) &&
      breaker.canExecute('r.jina.ai')
    ) {
      try {
        const jinaUrl = `https://r.jina.ai/${options.url}`;
        const jinaResp = await safeFetch(jinaUrl, {
          timeoutMs: 8000,
          maxBytes: 1024 * 1024,
          headers: { Accept: 'text/plain, text/markdown', 'User-Agent': 'JuliusReader/2.0' },
          fetchImpl: deps?.fetchImpl,
          dnsLookup: deps?.dnsLookup,
          skipSsrf: deps?.skipSsrf,
        });
        if (jinaResp.status === 429) {
          breaker.recordFailure('r.jina.ai', 'HTTP 429', true);
        } else if (jinaResp.status >= 200 && jinaResp.status < 300 && jinaResp.bodyText.trim().length > markdown.length) {
          breaker.recordSuccess('r.jina.ai');
          const { text, truncated } = truncate(jinaResp.bodyText.trim());
          return {
            url: options.url,
            finalUrl: resp.finalUrl,
            statusCode: jinaResp.status,
            title,
            markdown: text,
            source: 'r.jina.ai',
            truncated,
            contentType: 'text/markdown',
            latencyMs: Date.now() - startMs,
          };
        }
      } catch (err) {
        breaker.recordFailure('r.jina.ai', err instanceof Error ? err.message : String(err));
      }
    }

    const { text, truncated } = truncate(markdown);
    return {
      url: options.url,
      finalUrl: resp.finalUrl,
      statusCode: resp.status,
      title,
      markdown: text,
      source: 'local_html',
      truncated,
      contentType,
      latencyMs: Date.now() - startMs,
    };
  } catch (err) {
    return {
      url: options.url,
      finalUrl: options.url,
      statusCode: 0,
      title: '',
      markdown: '',
      source: 'local_html',
      truncated: false,
      contentType: '',
      latencyMs: Date.now() - startMs,
      error: err instanceof Error ? err.message : String(err),
    };
  }
}
