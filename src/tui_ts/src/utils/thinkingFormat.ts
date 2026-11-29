/**
 * Shared thinking-label normalization, deduplication, and single-line clamping helpers.
 */

const THINKING_PREFIX_RE = /^\s*(?:(?:thinking(?:\s+process)?|thought|reasoning)\s*[-–—:·]\s*)+/i;
const BARE_THINKING_RE = /^(?:thinking(?:\.{2,3}|…)?|thought|reasoning)$/i;
const DANGLING_STOPWORDS_RE = /[\s—–-]+(?:and|or|because|but|with|to|for|from|in|on|at|by|of|into|as|the|a|an)$/i;

export interface StripThinkingPrefixOptions {
  preserveNewlines?: boolean;
}

/**
 * Strip repeated leading "Thinking -", "Thinking ·", "Thought:", or "Reasoning -" prefixes.
 */
export function stripThinkingPrefix(
  text: string,
  options: StripThinkingPrefixOptions = {},
): string {
  if (!text || typeof text !== 'string') return '';
  const withoutPrefix = text.replace(THINKING_PREFIX_RE, '');
  const cleaned = options.preserveNewlines
    ? withoutPrefix
        .replace(/\r\n/g, '\n')
        .replace(/\r/g, '\n')
        .split('\n')
        .map((line) => line.replace(THINKING_PREFIX_RE, '').replace(/[ \t]+/g, ' ').trim())
        .filter(Boolean)
        .join('\n')
    : withoutPrefix.replace(/\s+/g, ' ').trim();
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
    .replace(/(?:^|\s)json\{[\s\S]*/gi, '')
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

  const budget = Math.max(8, maxLen - 1);
  let truncated = capitalized.slice(0, budget);
  if (truncated.includes(' ')) {
    truncated = truncated.slice(0, truncated.lastIndexOf(' '));
  }
  let cleanTrunc = truncated.replace(/[.!?,—–\s-]+$/, '').trim();
  // Strip trailing dangling articles/prepositions/conjunctions when truncating mid-sentence
  for (let i = 0; i < 2; i++) {
    const stripped = cleanTrunc.replace(DANGLING_STOPWORDS_RE, '').replace(/[.!?,—–\s-]+$/, '').trim();
    if (!stripped || stripped === cleanTrunc) break;
    cleanTrunc = stripped;
  }
  if (!cleanTrunc || BARE_THINKING_RE.test(cleanTrunc)) return '';
  return `${cleanTrunc}…`;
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

function normalizeThoughtKey(text: string): string {
  return text.toLowerCase().replace(/\s+/g, ' ').trim();
}

function isProgressivePrefixOf(shorterNorm: string, longerNorm: string): boolean {
  if (!shorterNorm || !longerNorm || longerNorm.length <= shorterNorm.length) {
    return false;
  }
  if (!longerNorm.startsWith(shorterNorm)) {
    return false;
  }
  if (/[.!?]$/.test(shorterNorm)) {
    return longerNorm.startsWith(shorterNorm + ' ');
  }
  if (shorterNorm.length < 3) {
    return longerNorm.startsWith(shorterNorm + ' ');
  }
  return true;
}

/**
 * Deduplicate adjacent identical thought lines, progressive prefix fragments,
 * and repeated sentences within a thought block.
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
      const sNorm = normalizeThoughtKey(sTrim);
      if (sNorm === prevSentenceNorm) continue;
      prevSentenceNorm = sNorm;
      dedupedSentences.push(sTrim);
    }

    const joined = dedupedSentences.join(' ').trim();
    if (!joined) continue;

    const norm = normalizeThoughtKey(joined);
    if (norm === prevNorm) continue;
    if (prevNorm && isProgressivePrefixOf(norm, prevNorm)) {
      continue;
    }
    if (prevNorm && isProgressivePrefixOf(prevNorm, norm)) {
      result[result.length - 1] = joined;
      prevNorm = norm;
      continue;
    }
    prevNorm = norm;
    result.push(joined);
  }

  return result;
}

export interface MergeThoughtOptions {
  /** When true, the previous thought line belongs to a prior step/phase and should not be overwritten mid-word. */
  sealed?: boolean;
}

/**
 * Merge a newly arrived thought snapshot into an existing array of thought lines,
 * replacing progressive streaming prefixes in-place and skipping duplicates/truncations.
 */
export function mergeThoughtLines(
  existingThoughts: string[],
  incomingThought: string,
  options: MergeThoughtOptions = {},
): string[] {
  const existingLines = dedupeThoughtLines(existingThoughts);
  const incomingLines = dedupeThoughtLines(incomingThought);
  if (incomingLines.length === 0) return existingLines;
  if (existingLines.length === 0) return incomingLines;

  const sealed = Boolean(options.sealed);
  const prevJoinedNorm = normalizeThoughtKey(existingLines.join('\n'));
  const nextJoinedNorm = normalizeThoughtKey(incomingLines.join('\n'));

  if (nextJoinedNorm === prevJoinedNorm) {
    return existingLines;
  }
  if (!sealed) {
    if (isProgressivePrefixOf(prevJoinedNorm, nextJoinedNorm)) {
      return incomingLines;
    }
    if (prevJoinedNorm.startsWith(nextJoinedNorm)) {
      return existingLines;
    }
  }

  const result = [...existingLines];
  for (const inLine of incomingLines) {
    const inNorm = normalizeThoughtKey(inLine);
    if (!inNorm) continue;

    // Skip if already present (exact match, longer prefix match, or substantial substring)
    const alreadyCovered = result.some((ex) => {
      const exNorm = normalizeThoughtKey(ex);
      if (exNorm === inNorm) return true;
      if (exNorm.startsWith(inNorm) && (exNorm.startsWith(inNorm + ' ') || inNorm.length >= 12 || !sealed)) {
        return true;
      }
      if (inNorm.length >= 18 && exNorm.includes(inNorm)) {
        return true;
      }
      return false;
    });
    if (alreadyCovered) {
      continue;
    }

    const lastIdx = result.length - 1;
    const lastLine = result[lastIdx] || '';
    const lastNorm = normalizeThoughtKey(lastLine);
    const lastNormClean = lastNorm.replace(/[\\`]+$/, '').trim();

    const shouldReplaceLast =
      Boolean(lastNorm) &&
      (sealed
        ? (!/[.!?]$/.test(lastNorm) && inNorm.startsWith(lastNorm + ' '))
        : (isProgressivePrefixOf(lastNorm, inNorm) ||
            (lastNorm.length >= 2 && inNorm.startsWith(lastNorm)) ||
            (lastNormClean.length >= 4 && inNorm.startsWith(lastNormClean))));

    if (shouldReplaceLast) {
      result[lastIdx] = inLine;
    } else {
      result.push(inLine);
    }
  }

  return dedupeThoughtLines(result);
}

/**
 * Merge a newly arrived thought snapshot into an existing multi-line thought content string.
 */
export function mergeThoughtContent(
  prevContent: string,
  incomingThought: string,
  options: MergeThoughtOptions = {},
): string {
  return mergeThoughtLines(prevContent ? [prevContent] : [], incomingThought, options).join('\n');
}
