import { copyToClipboard, writeOsc52Clipboard } from './clipboard.js';

export const MOUSE_ENABLE_SEQ = '\x1b[?1000h\x1b[?1002h\x1b[?1006h';
export const MOUSE_DISABLE_SEQ = '\x1b[?1006l\x1b[?1002l\x1b[?1000l';
export const DOUBLE_CLICK_MS = 350;
export const SELECTION_HIGHLIGHT_CLEAR_MS = 250;

export interface MousePoint {
  lineIdx: number;
  col: number;
}

export interface SelectionRange {
  start: MousePoint;
  end: MousePoint;
}

export interface VirtualPlainLine {
  plainText: string;
  indent?: number;
}

export interface ViewportBounds {
  top: number;
  bottom: number;
  left: number;
  right: number;
  visibleStartIndex: number;
  lineCount: number;
}

export type ParsedMousePacket =
  | { kind: 'wheel'; direction: 'up' | 'down'; delta: number; cx: number; cy: number }
  | { kind: 'press'; button: number; cx: number; cy: number }
  | { kind: 'drag'; button: number; cx: number; cy: number }
  | { kind: 'release'; button: number; cx: number; cy: number };

const SGR_PACKET_RE = /(?:\x1b)?\[<(\d+);(\d+);(\d+)([Mm])/g;
const WORD_CHAR_RE = /[^\s"'`<>()[\]{}|,;]/;

/**
 * Strip ANSI CSI and OSC escape sequences from rendered text.
 */
export function stripAnsi(text: string): string {
  if (!text) return '';
  return text
    .replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g, '')
    .replace(/\x1b\[[0-9;?]*[a-zA-Z~]/g, '');
}

/**
 * Enable SGR press/release + button-motion mouse reporting on a TTY stream.
 */
export function enableSgrMouseTracking(
  stream?: { write: (chunk: string) => unknown; isTTY?: boolean },
): void {
  const target = stream || (typeof process !== 'undefined' ? process.stdout : undefined);
  if (target?.isTTY) {
    target.write(MOUSE_ENABLE_SEQ);
  }
}

/**
 * Restore terminal mouse tracking state cleanly on exit / unmount.
 */
export function disableSgrMouseTracking(
  stream?: { write: (chunk: string) => unknown; isTTY?: boolean },
): void {
  const target = stream || (typeof process !== 'undefined' ? process.stdout : undefined);
  if (target?.isTTY) {
    target.write(MOUSE_DISABLE_SEQ);
  }
}

/**
 * Parse SGR (`\x1b[<Cb;Cx;Cy(M|m)`) and fallback X10 (`\x1b[M...`) mouse packets.
 */
export function parseMousePackets(chunk: string | Buffer): ParsedMousePacket[] {
  const packets: ParsedMousePacket[] = [];
  const str = typeof chunk === 'string' ? chunk : chunk.toString('utf-8');

  SGR_PACKET_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = SGR_PACKET_RE.exec(str)) !== null) {
    const cb = parseInt(match[1] || '0', 10);
    const cx = parseInt(match[2] || '1', 10);
    const cy = parseInt(match[3] || '1', 10);
    const kindChar = match[4];

    if ((cb & 64) !== 0) {
      if (kindChar === 'M') {
        const isDown = (cb & 1) === 1;
        packets.push({
          kind: 'wheel',
          direction: isDown ? 'down' : 'up',
          delta: isDown ? -3 : 3,
          cx,
          cy,
        });
      }
      continue;
    }

    const button = cb & 3;
    const isMotion = (cb & 32) !== 0;

    if (kindChar === 'm') {
      packets.push({ kind: 'release', button, cx, cy });
    } else if (isMotion) {
      packets.push({ kind: 'drag', button, cx, cy });
    } else {
      packets.push({ kind: 'press', button, cx, cy });
    }
  }

  if (packets.length > 0) {
    return packets;
  }

  // Fallback X10 mouse sequences (\x1b[M + 3 bytes)
  if (Buffer.isBuffer(chunk)) {
    for (let i = 0; i <= chunk.length - 6; i++) {
      if (chunk[i] === 0x1b && chunk[i + 1] === 0x5b && chunk[i + 2] === 0x4d) {
        const cb = (chunk[i + 3] ?? 32) - 32;
        const cx = Math.max(1, (chunk[i + 4] ?? 33) - 32);
        const cy = Math.max(1, (chunk[i + 5] ?? 33) - 32);
        pushX10Packet(packets, cb, cx, cy);
      }
    }
  } else if (str.includes('\x1b[M')) {
    const matches = str.matchAll(/\x1b\[M([\s\S]{3})/g);
    for (const m of matches) {
      const payload = m[1];
      if (!payload) continue;
      const cb = payload.charCodeAt(0) - 32;
      const cx = Math.max(1, payload.charCodeAt(1) - 32);
      const cy = Math.max(1, payload.charCodeAt(2) - 32);
      pushX10Packet(packets, cb, cx, cy);
    }
  }

  return packets;
}

function pushX10Packet(
  packets: ParsedMousePacket[],
  cb: number,
  cx: number,
  cy: number,
): void {
  if (cb === 64 || cb === 96) {
    packets.push({ kind: 'wheel', direction: 'up', delta: 2, cx, cy });
  } else if (cb === 65 || cb === 97) {
    packets.push({ kind: 'wheel', direction: 'down', delta: -2, cx, cy });
  } else if ((cb & 32) !== 0 && (cb & 3) === 0) {
    packets.push({ kind: 'drag', button: 0, cx, cy });
  } else if ((cb & 3) === 3) {
    packets.push({ kind: 'release', button: 0, cx, cy });
  } else {
    packets.push({ kind: 'press', button: cb & 3, cx, cy });
  }
}

/**
 * Map 1-based terminal (Cx, Cy) coordinates into virtual line buffer coordinates.
 */
export function mapTerminalCoordToPoint(
  cx: number,
  cy: number,
  bounds: ViewportBounds,
): MousePoint {
  const maxRelRow = Math.max(0, bounds.bottom - bounds.top);
  const relRow = Math.max(0, Math.min(maxRelRow, cy - bounds.top));
  const maxLineIdx = Math.max(0, bounds.lineCount - 1);
  const lineIdx = Math.max(0, Math.min(maxLineIdx, bounds.visibleStartIndex + relRow));
  const col = Math.max(0, cx - bounds.left);
  return { lineIdx, col };
}

/**
 * Order two mouse points chronologically so start <= end.
 */
export function normalizeSelectionRange(a: MousePoint, b: MousePoint): SelectionRange {
  if (a.lineIdx < b.lineIdx || (a.lineIdx === b.lineIdx && a.col <= b.col)) {
    return { start: { ...a }, end: { ...b } };
  }
  return { start: { ...b }, end: { ...a } };
}

export function isSelectionEmpty(range: SelectionRange | null | undefined): boolean {
  if (!range) return true;
  return range.start.lineIdx === range.end.lineIdx && range.start.col === range.end.col;
}

/**
 * Locate word, file-path, or URL boundaries around a clicked column.
 */
export function findWordBoundsAt(
  rawLineText: string,
  col: number,
): { start: number; end: number } {
  const line = stripAnsi(rawLineText || '');
  if (!line) return { start: 0, end: 0 };
  const clampedCol = Math.max(0, Math.min(line.length - 1, col));
  let idx = clampedCol;

  if (!WORD_CHAR_RE.test(line[idx] || '')) {
    if (idx > 0 && WORD_CHAR_RE.test(line[idx - 1] || '')) {
      idx--;
    } else if (idx + 1 < line.length && WORD_CHAR_RE.test(line[idx + 1] || '')) {
      idx++;
    } else {
      return { start: col, end: col };
    }
  }

  let start = idx;
  let end = idx + 1;
  while (start > 0 && WORD_CHAR_RE.test(line[start - 1] || '')) {
    start--;
  }
  while (end < line.length && WORD_CHAR_RE.test(line[end] || '')) {
    end++;
  }
  return { start, end };
}

/**
 * Compute selection bounds covering the non-margin content of a single line.
 */
export function findFullLineBounds(line: VirtualPlainLine): { start: number; end: number } {
  const clean = stripAnsi(line.plainText || '').replace(/\s+$/, '');
  if (!clean) return { start: 0, end: 0 };
  const firstNonSpace = clean.search(/\S/);
  const start = firstNonSpace >= 0 ? firstNonSpace : 0;
  return { start, end: clean.length };
}

/**
 * Strip decorative tree-gutter / box-gutter prefixes when an entire line is selected cleanly.
 */
export function stripDecorativeLineGutter(content: string): string {
  let out = content.replace(/^\s+/, '');
  // Boxed code / user message lines: "│ content   │"
  const boxMatch = out.match(/^│\s([\s\S]*?)\s│$/);
  if (boxMatch && boxMatch[1] !== undefined) {
    return boxMatch[1].replace(/\s+$/, '');
  }
  if (/^│\s{1,4}(?=[+\-@]|…|\s*$)/.test(out)) {
    out = out.replace(/^│\s{1,4}/, '');
  } else {
    out = out.replace(
      /^(?:[╭╰├└]─\s*(?:[✓✗⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]\s*)?|│\s{1,2}|[◦›⌄]\s+)/,
      '',
    );
  }
  return out.replace(/\s+$/, '');
}

/**
 * Extract plain, ANSI-stripped text for a normalized selection range.
 */
export function extractSelectedText(
  lines: VirtualPlainLine[],
  range: SelectionRange,
): string {
  const norm = normalizeSelectionRange(range.start, range.end);
  if (isSelectionEmpty(norm) || lines.length === 0) return '';

  const startIdx = Math.max(0, Math.min(lines.length - 1, norm.start.lineIdx));
  const endIdx = Math.max(startIdx, Math.min(lines.length - 1, norm.end.lineIdx));
  const extracted: string[] = [];

  for (let i = startIdx; i <= endIdx; i++) {
    const entry = lines[i] || { plainText: '' };
    const clean = stripAnsi(entry.plainText || '');
    const trimmedEnd = clean.replace(/\s+$/, '');
    const firstNonSpace = trimmedEnd.search(/\S/);
    const contentStart = firstNonSpace >= 0 ? firstNonSpace : 0;

    if (startIdx === endIdx) {
      const s = Math.max(0, norm.start.col);
      const e = Math.max(s, norm.end.col);
      const isFullLine =
        trimmedEnd.length > 0 &&
        s <= contentStart &&
        e >= trimmedEnd.length;
      if (isFullLine) {
        extracted.push(stripDecorativeLineGutter(trimmedEnd));
      } else {
        extracted.push(clean.slice(s, e).replace(/\s+$/, ''));
      }
      continue;
    }

    if (i === startIdx) {
      const s = Math.max(0, norm.start.col);
      const isFull = trimmedEnd.length > 0 && s <= contentStart;
      if (isFull) {
        extracted.push(stripDecorativeLineGutter(trimmedEnd));
      } else {
        extracted.push(trimmedEnd.slice(s));
      }
    } else if (i === endIdx) {
      const e = Math.max(0, norm.end.col);
      const slice = clean.slice(0, e).replace(/\s+$/, '');
      const isFull = trimmedEnd.length > 0 && e >= trimmedEnd.length;
      if (isFull) {
        extracted.push(stripDecorativeLineGutter(trimmedEnd));
      } else {
        extracted.push(slice.replace(/^\s+/, ''));
      }
    } else {
      extracted.push(trimmedEnd ? stripDecorativeLineGutter(trimmedEnd) : '');
    }
  }

  return extracted.join('\n').replace(/\n+$/, '');
}

/**
 * Format subtle toast copy message matching line or character counts.
 */
export function formatCopyToast(text: string): string {
  if (!text) return '';
  if (text.includes('\n')) {
    const lineCount = text.split('\n').length;
    return `Copied ${lineCount} line${lineCount === 1 ? '' : 's'}`;
  }
  return `Copied ${text.length} char${text.length === 1 ? '' : 's'}`;
}

/**
 * Copy selected text to OS clipboard and emit OSC 52 for SSH / remote terminals.
 */
export function copySelectionText(
  text: string,
  oscStream?: { write: (chunk: string) => unknown; isTTY?: boolean },
): boolean {
  if (!text) return false;
  const localOk = copyToClipboard(text);
  const oscOk = writeOsc52Clipboard(text, oscStream);
  return localOk || oscOk;
}
