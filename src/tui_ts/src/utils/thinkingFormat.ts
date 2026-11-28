/**
 * Shared thinking-label normalization, deduplication, and single-line clamping helpers.
 */

const THINKING_PREFIX_RE = /^\s*(?:(?:thinking(?:\s+process)?|thought|reasoning)\s*[-–—:·]\s*)+/i;
const BARE_THINKING_RE = /^(?:thinking(?:\.{2,3}|…)?|thought|reasoning)$/i;

/**
 * Strip repeated leading "Thinking -", "Thinking ·", "Thought:", or "Reasoning -" prefixes.
 */
export function stripThinkingPrefix(text: string): string {
  if (!text || typeof text !== 'string') return '';
  const cleaned = text
    .replace(THINKING_PREFIX_RE, '')
    .replace(/\s+/g, ' ')
    .trim();
  if (!cleaned || BARE_THINKING_RE.test(cleaned)) {
    return '';
  }
  return cleaned;
}

/**
 * Clamp a label cleanly to a single terminal line within maxWidth without wrapping.
 */
export function clampSingleLine(text: string, maxWidth: number): string {
  const single = (text || '').replace(/[\r\n\t]+/g, ' ').replace(/\s+/g, ' ').trim();
  const limit = Math.max(8, maxWidth);
  if (single.length <= limit) return single;
  if (limit <= 1) return single.slice(0, limit);
  return single.slice(0, limit - 1).trimEnd() + '…';
}

/**
 * Clean raw thought text into a concise raw summary WITHOUT baking in a "Thinking -" prefix.
 */
export function cleanThinkingLabel(raw: string, maxLen: number = 65): string {
  if (!raw || typeof raw !== 'string') return '';
  let clean = raw
    .replace(/<\/?(?:think|thought|reasoning)>/gi, '')
    .replace(/```[a-zA-Z0-9_-]*/g, '')
    .replace(/```/g, '')
    .replace(/json\{[\s\S]*/gi, '')
    .trim();

  clean = stripThinkingPrefix(clean);
  if (!clean) return '';

  // Strip wrapper noise & conversational intentions
  clean = clean
    .replace(/Reasoning Flow/gi, '')
    .replace(/^(?:The user (?:wants|asked|is asking)(?: me)? to|The goal is to|The task is to)\s+/i, '')
    .replace(/^(?:I will|I'll|I am going to|I need to|Let's|Now I will)\s+/i, '')
    .replace(/^(?:use|run|execute)\s+(?:run_bash|bash)\s+to\s+/i, '')
    .replace(/^(?:use|call)\s+(?:list_dir|the\s+tool)\s+to\s+/i, '');

  clean = stripThinkingPrefix(clean);
  if (!clean) return '';

  if (
    clean.startsWith('`') ||
    clean.startsWith('{') ||
    clean.startsWith('}') ||
    clean.startsWith('[') ||
    /^(?:executing|running|executed|tool_call)\b/i.test(clean)
  ) {
    return '';
  }

  const firstLine = clean.split('\n')[0]?.trim().replace(/^[`"':\s—–-]+|[`"':\s—–-]+$/g, '') || '';
  if (!firstLine || BARE_THINKING_RE.test(firstLine) || firstLine.toLowerCase() === 'json') {
    return '';
  }

  const capitalized = firstLine[0] ? firstLine[0].toUpperCase() + firstLine.slice(1) : firstLine;
  const m = capitalized.match(/^(.*?[.!?])(?:\s|$)/);
  if (m && m[1] && m[1].length <= maxLen) {
    const sentence = m[1].replace(/[.!?]+$/, '').trim();
    if (sentence && !BARE_THINKING_RE.test(sentence)) return sentence;
  }

  if (capitalized.length <= maxLen) {
    const trimmed = capitalized.replace(/[.!?]+$/, '').trim();
    return BARE_THINKING_RE.test(trimmed) ? '' : trimmed;
  }

  let truncated = capitalized.slice(0, maxLen);
  if (truncated.includes(' ')) {
    truncated = truncated.slice(0, truncated.lastIndexOf(' '));
  }
  const cleanTrunc = truncated.replace(/[.!?,—–\s-]+$/, '').replace(/[\s—–-]+(?:and|or|because|but)?$/, '').trim();
  return BARE_THINKING_RE.test(cleanTrunc) ? '' : cleanTrunc;
}

/**
 * Format a single "Thinking · <clean label>" header in one place, clamped to maxWidth.
 */
export function formatThinkingHeader(
  rawLabel: string | undefined,
  maxWidth: number = 70,
  durationS?: number,
): string {
  const clean = stripThinkingPrefix(
    (rawLabel || '')
      .replace(/Reasoning Flow/gi, '')
      .replace(/^(?:The user (?:wants|asked|is asking)(?: me)? to|The goal is to|The task is to)\s+/i, ''),
  );
  const durStr = durationS && durationS > 0 ? ` (${durationS.toFixed(1)}s)` : '';
  const bodyBudget = Math.max(8, maxWidth - durStr.length);
  const base = clean ? `Thinking · ${clean}` : 'Thinking';
  const clampedBase = clampSingleLine(base, bodyBudget);
  return `${clampedBase}${durStr}`;
}

/**
 * Deduplicate adjacent identical thought lines and repeated sentences within a thought block.
 */
export function dedupeThoughtLines(input: string | string[]): string[] {
  const rawParagraphs = Array.isArray(input)
    ? input.flatMap((item) => String(item || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n').split(/\n+/))
    : String(input || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n').split(/\n+/);

  const result: string[] = [];
  let prevNorm = '';

  for (const raw of rawParagraphs) {
    const cleaned = raw.replace(/\t/g, '  ').replace(/\s+/g, ' ').trim();
    if (!cleaned) continue;

    // Deduplicate adjacent repeated sentences inside a single paragraph (e.g. "Foo. Foo.")
    const sentences = cleaned.split(/(?<=[.!?])\s+/);
    const dedupedSentences: string[] = [];
    let prevSentenceNorm = '';
    for (const s of sentences) {
      const sTrim = s.trim();
      if (!sTrim) continue;
      const sNorm = sTrim.toLowerCase().replace(/\s+/g, ' ');
      if (sNorm === prevSentenceNorm) continue;
      prevSentenceNorm = sNorm;
      dedupedSentences.push(sTrim);
    }

    const joined = dedupedSentences.join(' ').trim();
    if (!joined) continue;

    const norm = joined.toLowerCase().replace(/\s+/g, ' ');
    if (norm === prevNorm) continue;
    prevNorm = norm;
    result.push(joined);
  }

  return result;
}
