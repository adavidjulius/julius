const NAMED_ENTITIES: Record<string, string> = {
  amp: '&',
  lt: '<',
  gt: '>',
  quot: '"',
  apos: "'",
  nbsp: ' ',
  ndash: '–',
  mdash: '—',
  hellip: '…',
  copy: '©',
  reg: '®',
  trade: '™',
  laquo: '«',
  raquo: '»',
  lsquo: '‘',
  rsquo: '’',
  ldquo: '“',
  rdquo: '”',
  bull: '•',
  middot: '·',
  times: '×',
  divide: '÷',
};

export function decodeHtmlEntities(input: string): string {
  if (!input) return '';
  return input.replace(/&(#x[0-9a-fA-F]+|#\d+|[a-zA-Z]+);/g, (full, entity: string) => {
    if (entity.startsWith('#x') || entity.startsWith('#X')) {
      const code = parseInt(entity.slice(2), 16);
      return Number.isFinite(code) && code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : full;
    }
    if (entity.startsWith('#')) {
      const code = parseInt(entity.slice(1), 10);
      return Number.isFinite(code) && code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : full;
    }
    return NAMED_ENTITIES[entity.toLowerCase()] ?? full;
  });
}

export function stripCdata(input: string): string {
  return input.replace(/<!\[CDATA\[([\s\S]*?)\]\]>/g, '$1');
}

export function stripHtmlTags(input: string): string {
  if (!input) return '';
  return decodeHtmlEntities(stripCdata(input).replace(/<[^>]+>/g, ' '))
    .replace(/\s+/g, ' ')
    .trim();
}

export function extractTagValue(xmlBlock: string, tagName: string): string {
  const re = new RegExp(`<${tagName}(?:\\s[^>]*)?>([\\s\\S]*?)<\\/${tagName}>`, 'i');
  const m = xmlBlock.match(re);
  if (!m?.[1]) return '';
  return decodeHtmlEntities(stripCdata(m[1]).trim());
}

export function extractAttrValue(tagStr: string, attrName: string): string {
  const re = new RegExp(`\\b${attrName}\\s*=\\s*(?:"([^"]*)"|'([^']*)'|([^\\s>]+))`, 'i');
  const m = tagStr.match(re);
  return decodeHtmlEntities((m?.[1] ?? m?.[2] ?? m?.[3] ?? '').trim());
}

export interface ParsedFeedItem {
  title: string;
  link: string;
  description: string;
  pubDate: string;
  source?: string;
}

export function parseRssItems(xml: string, limit = 10): ParsedFeedItem[] {
  const items: ParsedFeedItem[] = [];
  const itemRe = /<item\b[^>]*>([\s\S]*?)<\/item>/gi;
  let m: RegExpExecArray | null;

  while ((m = itemRe.exec(xml)) !== null && items.length < limit) {
    const block = m[1] ?? '';
    const title = stripHtmlTags(extractTagValue(block, 'title'));
    let link = extractTagValue(block, 'link');
    if (!link) {
      const guid = extractTagValue(block, 'guid');
      if (guid.startsWith('http://') || guid.startsWith('https://')) {
        link = guid;
      }
    }
    const description = stripHtmlTags(extractTagValue(block, 'description'));
    const pubDate = extractTagValue(block, 'pubDate');
    const source = stripHtmlTags(extractTagValue(block, 'source'));

    if (title && link) {
      items.push({ title, link, description, pubDate, source: source || undefined });
    }
  }
  return items;
}

export interface ParsedAtomEntry {
  title: string;
  link: string;
  updated: string;
  published: string;
  summary: string;
  author: string;
  id: string;
}

export function parseAtomEntries(xml: string, limit = 10): ParsedAtomEntry[] {
  const entries: ParsedAtomEntry[] = [];
  const entryRe = /<entry\b[^>]*>([\s\S]*?)<\/entry>/gi;
  let m: RegExpExecArray | null;

  while ((m = entryRe.exec(xml)) !== null && entries.length < limit) {
    const block = m[1] ?? '';
    const title = stripHtmlTags(extractTagValue(block, 'title'));
    const updated = extractTagValue(block, 'updated');
    const published = extractTagValue(block, 'published');
    const id = extractTagValue(block, 'id');
    const summaryRaw = extractTagValue(block, 'summary') || extractTagValue(block, 'content');
    const summary = stripHtmlTags(summaryRaw);
    const author = stripHtmlTags(extractTagValue(block, 'name'));

    let link = '';
    const linkTagMatches = block.match(/<link\b[^>]*>/gi) ?? [];
    for (const tag of linkTagMatches) {
      const rel = extractAttrValue(tag, 'rel');
      const href = extractAttrValue(tag, 'href');
      if (href && (!rel || rel === 'alternate')) {
        link = href;
        break;
      }
    }
    if (!link && id.startsWith('http')) {
      link = id;
    }

    if (title || link) {
      entries.push({ title, link, updated, published, summary, author, id });
    }
  }

  return entries;
}

export function extractHtmlTitle(html: string): string {
  const m = html.match(/<title\b[^>]*>([\s\S]*?)<\/title>/i);
  if (!m?.[1]) return '';
  return stripHtmlTags(m[1]).slice(0, 240);
}
