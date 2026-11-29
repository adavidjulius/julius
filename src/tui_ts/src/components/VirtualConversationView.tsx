import React, { useState, useEffect } from 'react';
import { Box, Text } from 'ink';
import type {
  ThemeTokens,
  MessageRecord,
  ActiveThinkingState,
  ToolExecutionRecord,
  TurnBlock,
  AttachmentItem,
} from '../types.js';
import { DARK_THEME } from '../theme/tokens.js';
import { filterRealTools, formatEditedFilesSummary } from './ToolSummary.js';
import {
  CODER_LIFE_TOKEN_FRAMES,
  FRAME_INTERVAL_MS,
  resolveDisplayCwd,
} from './CityscapeHeader.js';
import {
  parseBlocks,
  renderInlineMarkdown,
  stripInlineMarkdownMarkers,
  stripOrReplaceEmojis,
} from './AssistantMessage.js';
import {
  stripThinkingPrefix,
  formatThinkingHeader,
  dedupeThoughtLines,
  clampSingleLine,
} from '../utils/thinkingFormat.js';
import {
  normalizeSelectionRange,
  isSelectionEmpty,
  type SelectionRange,
  type VirtualPlainLine,
} from '../utils/mouseSelection.js';

export interface VirtualConversationViewProps {
  messages: MessageRecord[];
  activeThinking: ActiveThinkingState | null;
  runningAction: string;
  streamingAnswer: string;
  currentTurnTools: ToolExecutionRecord[];
  activeTurnBlocks?: TurnBlock[];
  /** Tier 1 (Ctrl+O): Full steps, tool commands, outputs, and edited file diffs */
  isStepsPanelOpen?: boolean;
  /** Tier 2 (Ctrl+T): Inner thinking prose inside live dot & expanded step blocks */
  isThinkingTextOpen?: boolean;
  /** Legacy compatibility props */
  isThinkingExpanded?: boolean;
  isToolsExpanded?: boolean;
  isTranscriptExpanded?: boolean;
  onToggleThinking?: () => void;
  onToggleTools?: () => void;
  onToggleTranscript?: () => void;
  /** 30-day onboarding shortcut hint gate */
  showHints?: boolean;
  /** Active drag / click selection range in virtual line coordinates */
  selectionRange?: SelectionRange | null;
  virtualLinesMetaRef?: React.MutableRefObject<VirtualPlainLine[]>;
  visibleStartIndexRef?: React.MutableRefObject<number>;
  scrollOffset: number;
  maxScrollRef?: React.MutableRefObject<number>;
  viewportHeight: number;
  columns: number;
  theme?: ThemeTokens;
  horizontalMargin?: number;
  activeModel?: string;
  appMode?: string;
  workspaceDir?: string;
  pendingConfirmation?: { action: string; args: Record<string, unknown> } | null;
  isConfirmationDiffExpanded?: boolean;
}

export interface VirtualLine {
  id: string;
  node: React.ReactNode;
  plainText?: string;
  indent?: number;
}

/**
 * Sanitize single-line text by stripping ANSI escapes, carriage returns,
 * and expanding tabs to guarantee strictly 1 terminal row per line.
 */
export function sanitizeSingleLine(raw: string): string {
  if (!raw) return '';
  return raw
    .replace(/\x1b\[[0-9;]*[a-zA-Z]/g, '')
    .replace(/\r/g, '')
    .replace(/\t/g, '  ');
}

/**
 * Word-wrap a string into array of lines each guaranteed <= maxWidth characters.
 */
export function wrapTextToLines(text: string, maxWidth: number): string[] {
  if (!text) return [''];
  const maxW = Math.max(16, maxWidth);
  const words = text.split(' ');
  const lines: string[] = [];
  let current = '';

  for (const word of words) {
    if (!current) {
      if (word.length > maxW) {
        for (let i = 0; i < word.length; i += maxW) {
          lines.push(word.slice(i, i + maxW));
        }
      } else {
        current = word;
      }
    } else if (current.length + 1 + word.length <= maxW) {
      current += ' ' + word;
    } else {
      lines.push(current);
      if (word.length > maxW) {
        for (let i = 0; i < word.length; i += maxW) {
          const chunk = word.slice(i, i + maxW);
          if (i + maxW < word.length) {
            lines.push(chunk);
          } else {
            current = chunk;
          }
        }
      } else {
        current = word;
      }
    }
  }
  if (current) {
    lines.push(current);
  }
  return lines.length > 0 ? lines : [''];
}

const SPINNER_FRAMES = ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏'];

export function formatModelHeaderDisplay(modelId?: string, mode?: string): string {
  const m = (modelId || '').toLowerCase().trim();
  let name = modelId || 'Kimi K3.1 Pro';

  if (!m || m.includes('kimi')) {
    name = 'Kimi K3.1 Pro';
  } else if (m.includes('gemma')) {
    name = 'Gemma 4 31B IT';
  } else if (m === 'nvidia' || m.includes('nemotron-3-ultra') || m.includes('550b')) {
    name = 'Nemotron 3 Ultra 550B';
  } else if (m.includes('30b') || m.includes('lightning')) {
    name = 'Nemotron 3.5 Lightning 30B';
  } else if (m.includes('bolt')) {
    name = 'Nemotron 3.5 Bolt';
  } else if (m.includes('super-vl') || m.includes('120b')) {
    name = 'Nemotron 3.5 Super VL 120B';
  } else if (m.includes('nano-omni')) {
    name = 'Nemotron 3 Nano Omni 30B';
  } else {
    name = name.replace(/\s*\((?:Coding Flagship|Writing & Speech)\)/g, '').trim();
  }

  if (mode === 'accept') {
    name += ' [Accept Mode]';
  }

  return name;
}

export function formatWorkedSummary(count: number, seconds: number): string {
  let durStr = '';
  if (seconds >= 60) {
    const mins = Math.max(1, Math.round(seconds / 60));
    durStr = `${mins} min`;
  } else {
    durStr = seconds >= 1 ? `${Math.round(seconds)}s` : `${seconds.toFixed(1)}s`;
  }
  const stepsStr = count > 0 ? ` · ${count} step${count !== 1 ? 's' : ''}` : '';
  return `Worked for ${durStr}${stepsStr}`;
}

export function getAttachmentCategoryTag(att: AttachmentItem): string {
  if (att.type === 'image') return '[Image]';
  if (att.type === 'directory') return '[Folder]';
  if (att.type === 'code') return '[Code]';
  const ext = (att.path || att.name || '').toLowerCase();
  if (ext.endsWith('.pdf')) return '[PDF]';
  if (ext.endsWith('.csv') || ext.endsWith('.xlsx') || ext.endsWith('.xls')) return '[Spreadsheet]';
  if (att.type === 'document') return '[Document]';
  return '[File]';
}

export const VirtualConversationView: React.FC<VirtualConversationViewProps> = ({
  messages,
  activeThinking,
  runningAction,
  streamingAnswer,
  currentTurnTools,
  activeTurnBlocks,
  isStepsPanelOpen,
  isThinkingTextOpen,
  isThinkingExpanded,
  isToolsExpanded,
  isTranscriptExpanded,
  showHints = true,
  selectionRange = null,
  virtualLinesMetaRef,
  visibleStartIndexRef,
  scrollOffset,
  maxScrollRef,
  viewportHeight,
  columns,
  theme = DARK_THEME,
  horizontalMargin,
  activeModel,
  appMode = 'auto',
  workspaceDir,
  pendingConfirmation,
  isConfirmationDiffExpanded = false,
}) => {
  const stepsPanelOpen =
    isStepsPanelOpen !== undefined
      ? isStepsPanelOpen
      : (isTranscriptExpanded !== undefined ? isTranscriptExpanded : (isToolsExpanded ?? false));
  const thinkingTextOpen =
    isThinkingTextOpen !== undefined
      ? isThinkingTextOpen
      : (isThinkingExpanded ?? false);

  const [spinnerIndex, setSpinnerIndex] = useState(0);
  const [frameIndex, setFrameIndex] = useState(0);

  useEffect(() => {
    const timer = setInterval(() => {
      setSpinnerIndex((prev) => (prev + 1) % SPINNER_FRAMES.length);
    }, 80);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    const timer = setInterval(() => {
      setFrameIndex((prev) => (prev + 1) % CODER_LIFE_TOKEN_FRAMES.length);
    }, FRAME_INTERVAL_MS);
    return () => clearInterval(timer);
  }, []);

  const activeGold = theme.brand_gold || theme.accent || '#c8b896';
  const hMargin = horizontalMargin !== undefined ? horizontalMargin : (columns < 90 ? 2 : 4);
  const outputMargin = hMargin + 4;
  const contentTextWidth = Math.max(20, columns - outputMargin - 8);
  const maxSingleRowBudget = Math.max(16, columns - outputMargin - 6);
  const maxCardWidth = Math.max(24, columns - (hMargin * 2) - 8);

  const virtualLines: VirtualLine[] = [];
  const seenThoughtParagraphs = new Set<string>();
  let lineKeySeq = 0;
  const nextId = (prefix: string) => `${prefix}_${lineKeySeq++}`;

  const pushLine = (id: string, node: React.ReactNode, plainText: string, indent: number = 0) => {
    virtualLines.push({ id, node, plainText, indent });
  };

  // 0. TOP BANNER / HEADER: Embedded at the top of history like a paper roll.
  const currentFrame = CODER_LIFE_TOKEN_FRAMES[frameIndex] || CODER_LIFE_TOKEN_FRAMES[0]!;
  const displayCwd = resolveDisplayCwd(workspaceDir);

  for (let lIdx = 0; lIdx < currentFrame.length; lIdx++) {
    const lineTokens = currentFrame[lIdx] || [];
    let rightNode: React.ReactNode = null;
    let rightPlain = '';

    if (lIdx === 3) {
      rightPlain = '  ▄ █  █ █   █ █ █ ▄▄▄';
      rightNode = (
        <Text bold color={theme.brand_electric_green || '#7ed321'}>
          {rightPlain}
        </Text>
      );
    } else if (lIdx === 4) {
      rightPlain = '▄▄█ █▄▄█ █▄▄ █ █▄█ ▄▄█';
      rightNode = (
        <Text bold color={theme.brand_electric_green || '#7ed321'}>
          {rightPlain}
        </Text>
      );
    } else if (lIdx === 6) {
      rightPlain = displayCwd;
      rightNode = (
        <Text color={theme.text_dim || '#94a3b8'}>
          {rightPlain}
        </Text>
      );
    } else if (lIdx === 7) {
      rightPlain = formatModelHeaderDisplay(activeModel, appMode);
      rightNode = (
        <Text color={appMode === 'accept' ? '#ef4444' : (theme.text_dim || '#64748b')}>
          {rightPlain}
        </Text>
      );
    }

    const leftPlain = lineTokens.map((t: any) => t.text || '').join('');
    const fullHeaderPlain = ' ' + leftPlain + (rightPlain ? '   ' + rightPlain : '');

    pushLine(
      `hdr_line_${lIdx}`,
      (
        <Box flexDirection="row" paddingLeft={1} flexShrink={0}>
          <Box flexDirection="row" marginRight={3} flexShrink={0}>
            {lineTokens.map((token: any, tIdx: number) => (
              <Text
                key={tIdx}
                color={token.color}
                backgroundColor={token.bg}
                bold={token.bold}
              >
                {token.text}
              </Text>
            ))}
          </Box>
          {rightNode && (
            <Box flexDirection="row" flexShrink={0}>
              {rightNode}
            </Box>
          )}
        </Box>
      ),
      fullHeaderPlain,
      1,
    );
  }

  // Row 11: Spacer line separating header from the first message
  pushLine(
    'hdr_spacer',
    (
      <Box height={1} flexShrink={0}>
        <Text> </Text>
      </Box>
    ),
    '',
    0,
  );

  // Helper to build virtual lines for assistant response content
  const appendAssistantContentLines = (content: string, prefixId: string) => {
    const clean = stripOrReplaceEmojis(content.trim());
    if (!clean) return;

    const blocks = parseBlocks(clean);
    let isFirstLineOfTurn = true;
    const marginPad = ' '.repeat(outputMargin);

    for (const block of blocks) {
      if (block.type === 'code') {
        const codeLines = block.content.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n');
        const lang = block.language || 'code';
        const boxWidth = Math.min(contentTextWidth, Math.max(20, ...codeLines.map((l) => l.length + 4), lang.length + 8));
        const topHdr = `╭─ [${lang}] ` + '─'.repeat(Math.max(0, boxWidth - lang.length - 7)) + '╮';
        pushLine(
          nextId(`${prefixId}_code_top`),
          (
            <Box flexDirection="row" marginLeft={outputMargin}>
              <Text color={theme.border_idle || '#3e3e42'}>{topHdr}</Text>
            </Box>
          ),
          marginPad + topHdr,
          outputMargin,
        );
        for (let cIdx = 0; cIdx < codeLines.length; cIdx++) {
          const cLine = (codeLines[cIdx] || '').slice(0, boxWidth - 4);
          const padded = '│ ' + cLine.padEnd(boxWidth - 4) + ' │';
          pushLine(
            nextId(`${prefixId}_code_${cIdx}`),
            (
              <Box flexDirection="row" marginLeft={outputMargin}>
                <Text color={activeGold}>{padded}</Text>
              </Box>
            ),
            marginPad + padded,
            outputMargin,
          );
        }
        const btm = '╰' + '─'.repeat(Math.max(0, boxWidth - 2)) + '╯';
        pushLine(
          nextId(`${prefixId}_code_btm`),
          (
            <Box flexDirection="row" marginLeft={outputMargin}>
              <Text color={theme.border_idle || '#3e3e42'}>{btm}</Text>
            </Box>
          ),
          marginPad + btm,
          outputMargin,
        );
        isFirstLineOfTurn = false;
        continue;
      }

      if (block.type === 'table' && block.tableRows && block.tableRows.length > 0) {
        const rows = block.tableRows;
        const numCols = Math.max(...rows.map((r) => r.length));
        const dividerSpace = (numCols - 1) * 3;
        const maxTWidth = Math.max(36, columns - (outputMargin * 2) - 4);
        const availWidth = Math.max(numCols * 8, maxTWidth - dividerSpace);
        const colW = Math.max(6, Math.floor(availWidth / Math.max(1, numCols)));

        const formatRow = (cells: string[]) => {
          return cells.map((c) => (c || '').padEnd(colW).slice(0, colW)).join(' │ ');
        };

        const headerCells = rows[0] || [];
        const hdrStr = formatRow(headerCells);
        pushLine(
          nextId(`${prefixId}_tbl_hdr`),
          (
            <Box flexDirection="row" marginLeft={outputMargin}>
              <Text bold color={activeGold}>
                {hdrStr}
              </Text>
            </Box>
          ),
          marginPad + hdrStr,
          outputMargin,
        );
        const dividerLine = new Array(numCols).fill('─'.repeat(colW)).join('─┼─');
        pushLine(
          nextId(`${prefixId}_tbl_div`),
          (
            <Box flexDirection="row" marginLeft={outputMargin}>
              <Text color={theme.border_idle || '#3e3e42'}>
                {dividerLine}
              </Text>
            </Box>
          ),
          marginPad + dividerLine,
          outputMargin,
        );
        for (let rIdx = 1; rIdx < rows.length; rIdx++) {
          const rowCells = rows[rIdx] || [];
          const rowStr = formatRow(rowCells);
          pushLine(
            nextId(`${prefixId}_tbl_row_${rIdx}`),
            (
              <Box flexDirection="row" marginLeft={outputMargin}>
                <Text color={theme.text}>
                  {rowStr}
                </Text>
              </Box>
            ),
            marginPad + rowStr,
            outputMargin,
          );
        }
        isFirstLineOfTurn = false;
        continue;
      }

      // Text block: split paragraphs and wrap
      const rawParaLines = block.content.split('\n');
      for (const pLine of rawParaLines) {
        const trimmed = pLine.trim();
        if (!trimmed) {
          pushLine(
            nextId(`${prefixId}_empty`),
            (
              <Box height={1} marginLeft={outputMargin}>
                <Text>{' '}</Text>
              </Box>
            ),
            '',
            outputMargin,
          );
          continue;
        }

        const wrapped = wrapTextToLines(trimmed, contentTextWidth - 4);
        for (let wIdx = 0; wIdx < wrapped.length; wIdx++) {
          const wLine = wrapped[wIdx] || '';
          const isLead = isFirstLineOfTurn;
          isFirstLineOfTurn = false;
          const prefixGlyph = isLead ? '◦ ' : '  ';
          const visibleText = stripInlineMarkdownMarkers(wLine);

          pushLine(
            nextId(`${prefixId}_txt`),
            (
              <Box flexDirection="row" marginLeft={outputMargin}>
                <Box width={2} flexShrink={0}>
                  <Text color={theme.text_faint}>{prefixGlyph}</Text>
                </Box>
                <Box flexGrow={1}>
                  {renderInlineMarkdown(wLine, theme)}
                </Box>
              </Box>
            ),
            marginPad + prefixGlyph + visibleText,
            outputMargin,
          );
        }
      }
    }

    // Spacer after assistant turn
    pushLine(
      nextId(`${prefixId}_spacer`),
      (
        <Box height={1}>
          <Text>{' '}</Text>
        </Box>
      ),
      '',
      0,
    );
  };

  /**
   * Build virtual lines for thought blocks (two-tier Ctrl+O / Ctrl+T aware).
   * Single clean "Thinking · <label>" prefix added in one place only and clamped to terminal width.
   */
  const appendThoughtBlockLines = (
    content: string,
    label?: string,
    prefixId: string = 'th',
    isLive: boolean = false,
    durationS?: number,
    isSingleLiveHeader: boolean = false,
  ) => {
    const marginPad = ' '.repeat(outputMargin);
    const bodyPad = ' '.repeat(outputMargin + 2);
    const rawClean = stripThinkingPrefix(label || '');

    const ctrlTHint = showHints
      ? (thinkingTextOpen ? ' (Ctrl+T to hide)' : ' (Ctrl+T for thinking)')
      : '';
    const showInlineHint = isSingleLiveHeader && Boolean(ctrlTHint);
    const hintStr = showInlineHint ? ctrlTHint : '';

    const maxHeaderW = Math.max(12, columns - outputMargin - 10 - hintStr.length);
    const displayDuration = !isLive && durationS && durationS > 0 ? durationS : undefined;
    const headerTitle = formatThinkingHeader(rawClean, maxHeaderW, displayDuration);

    const iconGlyph = isLive ? `${SPINNER_FRAMES[spinnerIndex]} ` : (stepsPanelOpen ? '● ' : '');
    const arrowGlyph = thinkingTextOpen ? '⌄ ' : '› ';

    if (!thinkingTextOpen) {
      const plain = clampSingleLine(`${arrowGlyph}${iconGlyph}${headerTitle}${hintStr}`, maxSingleRowBudget);
      pushLine(
        nextId(`${prefixId}_th_collapsed`),
        (
          <Box flexDirection="row" marginLeft={outputMargin}>
            <Text color={activeGold}>{arrowGlyph}</Text>
            {iconGlyph ? (
              <Text bold={isLive} color={isLive ? activeGold : theme.text_dim}>{iconGlyph}</Text>
            ) : null}
            <Text color={isLive ? theme.text : theme.text_faint} wrap="truncate">{headerTitle}</Text>
            {hintStr ? <Text color={theme.text_dim} wrap="truncate">{hintStr}</Text> : null}
          </Box>
        ),
        marginPad + plain,
        outputMargin,
      );
      return;
    }

    const hdrIcon = isLive ? `${SPINNER_FRAMES[spinnerIndex]} ` : '● ';
    const hdrPlain = marginPad + clampSingleLine(`⌄ ${hdrIcon}${headerTitle}${hintStr}`, maxSingleRowBudget);
    pushLine(
      nextId(`${prefixId}_th_hdr`),
      (
        <Box flexDirection="row" marginLeft={outputMargin}>
          <Text color={activeGold}>⌄ </Text>
          {isLive ? <Text bold color={activeGold}>{hdrIcon}</Text> : <Text color={theme.text_dim}>● </Text>}
          <Text bold={isLive} color={isLive ? activeGold : theme.text_faint} wrap="truncate">{headerTitle}</Text>
          {hintStr ? <Text color={theme.text_dim} wrap="truncate">{hintStr}</Text> : null}
        </Box>
      ),
      hdrPlain,
      outputMargin,
    );

    const rawContent = (content || '').trim();
    if (rawContent) {
      const paragraphs = dedupeThoughtLines(rawContent)
        .map((p) => sanitizeSingleLine(p))
        .filter(Boolean);

      paragraphs.forEach((p, pIdx) => {
        const isBoilerplatePrompt = /^(?:The user wants me to|The user wants to|The user has asked me to|The user requested|The user is asking|Looking at the previous steps, I explored the workspace)\b/i.test(p);
        const normKey = p.toLowerCase().replace(/[^a-z0-9]/g, '').slice(0, 80);
        if (normKey.length > 20) {
          if (seenThoughtParagraphs.has(normKey)) {
            return;
          }
          seenThoughtParagraphs.add(normKey);
        } else if (isBoilerplatePrompt) {
          if (seenThoughtParagraphs.has('__prompt_boilerplate__')) {
            return;
          }
          seenThoughtParagraphs.add('__prompt_boilerplate__');
        }

        const wrappedP = wrapTextToLines(p, contentTextWidth - 4);
        wrappedP.forEach((pLine, pwIdx) => {
          const lead = pwIdx === 0 ? '› ' : '  ';
          pushLine(
            nextId(`${prefixId}_th_${pIdx}_${pwIdx}`),
            (
              <Box flexDirection="row" marginLeft={outputMargin + 2}>
                <Text color={theme.text_faint}>{lead}{pLine}</Text>
              </Box>
            ),
            bodyPad + lead + pLine,
            outputMargin + 2,
          );
        });
      });
    } else if (isLive) {
      pushLine(
        nextId(`${prefixId}_th_active_hint`),
        (
          <Box flexDirection="row" marginLeft={outputMargin + 2}>
            <Text color={theme.text_faint}>› Reasoning in progress…</Text>
          </Box>
        ),
        bodyPad + '› Reasoning in progress…',
        outputMargin + 2,
      );
    }
  };

  /**
   * Render rich tool inspection card or edited-file inline diff block inside expanded steps.
   */
  const appendToolBlockLines = (t: ToolExecutionRecord, prefixId: string, isLive: boolean = false) => {
    const toolMargin = outputMargin + 1;
    const toolPad = ' '.repeat(toolMargin);
    const durStr = t.duration_s ? `${t.duration_s.toFixed(1)}s` : (isLive ? 'running' : 'done');
    const isSuccess = t.success !== false;
    const statusIcon = isLive ? '⠋ ' : (isSuccess ? '✓ ' : '✗ ');
    const statusColor = isLive ? activeGold : (isSuccess ? '#4ade80' : '#f87171');

    // Edited / Created / Deleted code file with compact inline diff
    const fc = t.file_change;
    if (fc && fc.path) {
      const verb = fc.action === 'created' ? 'Created' : fc.action === 'deleted' ? 'Deleted' : 'Edited';
      const statsStr = `(+${fc.additions} -${fc.deletions})`;
      const maxPathW = Math.max(12, contentTextWidth - verb.length - statsStr.length - durStr.length - 16);
      const displayPath = clampSingleLine(fc.path, maxPathW);
      const headerPlain = `${toolPad}├─ ${statusIcon}✎ ${verb} ${displayPath} ${statsStr} (${durStr})`;

      pushLine(
        nextId(`${prefixId}_fc_top`),
        (
          <Box flexDirection="row" marginLeft={toolMargin}>
            <Text color={theme.border_subtle || '#3e3e42'}>├─ </Text>
            <Text color={statusColor}>{statusIcon}</Text>
            <Text bold color={activeGold}>✎ {verb} </Text>
            <Text color="#38bdf8" bold>{displayPath} </Text>
            <Text color="#4ade80">(+{fc.additions}</Text>
            <Text color="#f87171"> -{fc.deletions}</Text>
            <Text color={theme.text_faint}>) ({durStr})</Text>
          </Box>
        ),
        headerPlain,
        toolMargin,
      );

      const rawDiffLines = (fc.diff || '')
        .replace(/\r\n/g, '\n')
        .replace(/\r/g, '\n')
        .split('\n')
        .filter((l) => l && !l.startsWith('---') && !l.startsWith('+++'));

      const maxDiffDisplay = 24;
      const visibleDiffLines = rawDiffLines.slice(0, maxDiffDisplay);
      const remainingDiffLines = Math.max(0, rawDiffLines.length - maxDiffDisplay) + (fc.truncated_lines || 0);

      const maxDiffLineW = Math.max(16, contentTextWidth - 8);
      for (let i = 0; i < visibleDiffLines.length; i++) {
        const line = sanitizeSingleLine(visibleDiffLines[i] || '');
        let lineCol = theme.text_dim || '#a1a1aa';
        let borderCol = theme.border_subtle || '#3e3e42';
        if (line.startsWith('+')) {
          lineCol = '#4ade80';
          borderCol = '#22c55e';
        } else if (line.startsWith('-')) {
          lineCol = '#f87171';
          borderCol = '#ef4444';
        } else if (line.startsWith('@@')) {
          lineCol = '#38bdf8';
          borderCol = '#38bdf8';
        }
        const clipped = line.length > maxDiffLineW ? line.slice(0, maxDiffLineW - 1) + '…' : line;
        pushLine(
          nextId(`${prefixId}_fc_diff_${i}`),
          (
            <Box flexDirection="row" marginLeft={toolMargin}>
              <Text color={borderCol}>│    </Text>
              <Text color={lineCol}>{clipped}</Text>
            </Box>
          ),
          `${toolPad}│    ${clipped}`,
          toolMargin,
        );
      }

      if (remainingDiffLines > 0) {
        const moreText = `… +${remainingDiffLines} more lines`;
        pushLine(
          nextId(`${prefixId}_fc_more`),
          (
            <Box flexDirection="row" marginLeft={toolMargin}>
              <Text color={theme.border_subtle || '#3e3e42'}>│    </Text>
              <Text color={theme.text_dim || '#6b7280'} italic>{moreText}</Text>
            </Box>
          ),
          `${toolPad}│    ${moreText}`,
          toolMargin,
        );
      }

      const footText = isSuccess ? '✓ completed' : '✗ failed';
      pushLine(
        nextId(`${prefixId}_fc_bot`),
        (
          <Box flexDirection="row" marginLeft={toolMargin}>
            <Text color={theme.border_subtle || '#3e3e42'}>└─ </Text>
            <Text color={statusColor}>{footText}</Text>
          </Box>
        ),
        `${toolPad}└─ ${footText}`,
        toolMargin,
      );
      return;
    }

    const rawCmd = (t.command || (t.args ? JSON.stringify(t.args) : t.tool_name) || '').trim();
    const cleanCmd = rawCmd.startsWith('$') ? rawCmd.slice(1).trim() : rawCmd;
    const toolName = (t.tool_name || 'tool').toLowerCase();

    const cleanCmdSanitized = sanitizeSingleLine(cleanCmd);
    const cmdLines = cleanCmdSanitized.split('\n').map((l) => l.trim()).filter(Boolean);
    const firstLine = cmdLines[0] || '';
    const isMultiLineCmd = cleanCmd.includes('\n') || cmdLines.length > 1;
    const targetBase = firstLine + (isMultiLineCmd ? ' ...' : '');

    let actionLabel = '$ ';
    let targetDisplay = targetBase;
    if (toolName.includes('bash') || toolName === 'terminal' || toolName.includes('test') || toolName.includes('python')) {
      actionLabel = '$ ';
      targetDisplay = targetBase;
    } else if (toolName.includes('write') || toolName.includes('edit')) {
      actionLabel = 'File: ';
      const p = (t.args && ((t.args as any).path || (t.args as any).file_path)) || firstLine;
      const cleanPath = sanitizeSingleLine(String(p)).split('\n')[0] || '';
      targetDisplay = `${cleanPath} [${toolName}]`;
    } else {
      actionLabel = `${toolName}: `;
      targetDisplay = targetBase;
    }

    if (!stepsPanelOpen && !isLive) {
      const maxTargetLen = Math.max(10, contentTextWidth - actionLabel.length - durStr.length - 8);
      const displayTarget = targetDisplay.length > maxTargetLen ? targetDisplay.slice(0, maxTargetLen - 3) + '...' : targetDisplay;
      pushLine(
        nextId(`${prefixId}_compact`),
        (
          <Box flexDirection="row" marginLeft={toolMargin}>
            <Text color={statusColor}>{statusIcon}</Text>
            <Text bold color={activeGold}>{actionLabel}</Text>
            <Text color="#38bdf8" bold>{displayTarget}</Text>
            <Text color={theme.text_faint}> ({durStr})</Text>
          </Box>
        ),
        `${toolPad}${statusIcon}${actionLabel}${displayTarget} (${durStr})`,
        toolMargin,
      );
      return;
    }

    const maxTargetW = Math.max(10, contentTextWidth - actionLabel.length - durStr.length - 12);
    const displayTarget = targetDisplay.length > maxTargetW ? targetDisplay.slice(0, maxTargetW - 3) + '...' : targetDisplay;

    // 1. Tool card top header
    pushLine(
      nextId(`${prefixId}_top`),
      (
        <Box flexDirection="row" marginLeft={toolMargin}>
          <Text color={theme.border_subtle || '#3e3e42'}>╭─ </Text>
          <Text color={statusColor}>{statusIcon}</Text>
          <Text bold color={activeGold}>{actionLabel}</Text>
          <Text color="#38bdf8" bold>{displayTarget}</Text>
          <Text color={theme.text_faint}> ({durStr})</Text>
        </Box>
      ),
      `${toolPad}╭─ ${statusIcon}${actionLabel}${displayTarget} (${durStr})`,
      toolMargin,
    );

    // 2. Tool output / code lines
    const normalizedOutput = (t.output || '').replace(/\r\n/g, '\n').replace(/\r/g, '\n');
    const output = normalizedOutput.trim();
    if (output) {
      const allOutLines = output.split('\n');
      const maxDisplayLines = 14;
      const displayLines = allOutLines.slice(0, maxDisplayLines);
      const remainingCount = allOutLines.length - maxDisplayLines;

      for (let i = 0; i < displayLines.length; i++) {
        const rawLine = displayLines[i] || '';
        const line = sanitizeSingleLine(rawLine);
        let lineCol = theme.text_faint || '#a1a1aa';
        let borderCol = theme.border_subtle || '#3e3e42';
        if (line.startsWith('+') && !line.startsWith('+++')) {
          lineCol = '#4ade80';
          borderCol = '#22c55e';
        } else if (line.startsWith('-') && !line.startsWith('---')) {
          lineCol = '#f87171';
          borderCol = '#ef4444';
        } else if (line.startsWith('@@')) {
          lineCol = '#38bdf8';
          borderCol = '#38bdf8';
        } else if (line.toLowerCase().includes('error') || line.toLowerCase().includes('failed')) {
          lineCol = '#f87171';
        }

        const maxLineW = Math.max(10, contentTextWidth - 8);
        const wrappedSubLines = wrapTextToLines(line, maxLineW);
        for (let wIdx = 0; wIdx < wrappedSubLines.length; wIdx++) {
          const subLine = wrappedSubLines[wIdx] || '';
          pushLine(
            nextId(`${prefixId}_out_${i}_${wIdx}`),
            (
              <Box flexDirection="row" marginLeft={toolMargin}>
                <Text color={borderCol}>│  </Text>
                <Text color={lineCol}>{subLine}</Text>
              </Box>
            ),
            `${toolPad}│  ${subLine}`,
            toolMargin,
          );
        }
      }

      if (remainingCount > 0) {
        const moreTxt = `... (+${remainingCount} more lines)`;
        pushLine(
          nextId(`${prefixId}_out_more`),
          (
            <Box flexDirection="row" marginLeft={toolMargin}>
              <Text color={theme.border_subtle || '#3e3e42'}>│  </Text>
              <Text color={theme.text_dim || '#6b7280'} italic>{moreTxt}</Text>
            </Box>
          ),
          `${toolPad}│  ${moreTxt}`,
          toolMargin,
        );
      }
    }

    // 3. Tool card bottom footer
    const botTxt = isSuccess ? '✓ completed' : '✗ failed';
    pushLine(
      nextId(`${prefixId}_bot`),
      (
        <Box flexDirection="row" marginLeft={toolMargin}>
          <Text color={theme.border_subtle || '#3e3e42'}>╰─ </Text>
          <Text color={statusColor}>{botTxt}</Text>
        </Box>
      ),
      `${toolPad}╰─ ${botTxt}`,
      toolMargin,
    );
  };

  // 2. CONVERSATION TURNS
  for (const m of messages) {
    seenThoughtParagraphs.clear();
    if (m.role === 'user') {
      const userContent = m.content.trim().replace(/\r\n/g, '\n').replace(/\r/g, '\n');
      const rawLines = userContent.split('\n');
      const innerW = maxCardWidth - 4;
      const wrapped = rawLines.flatMap((l) => wrapTextToLines(l, innerW));
      const longest = Math.max(...wrapped.map((l) => l.length), 0);
      const actualW = Math.min(maxCardWidth, Math.max(8, longest + 4));
      const hPad = ' '.repeat(hMargin);

      const topBorder = '╭' + '─'.repeat(Math.max(0, actualW - 2)) + '╮';
      pushLine(
        nextId(`usr_${m.id}_top`),
        (
          <Box flexDirection="row" paddingLeft={hMargin}>
            <Text color={theme.border_subtle || '#3e3e42'} dimColor>
              {topBorder}
            </Text>
          </Box>
        ),
        hPad + topBorder,
        hMargin,
      );

      wrapped.forEach((lineText, lIdx) => {
        const padded = '│ ' + lineText.padEnd(actualW - 4) + ' │';
        pushLine(
          nextId(`usr_${m.id}_line_${lIdx}`),
          (
            <Box flexDirection="row" paddingLeft={hMargin}>
              <Text color={theme.text}>{padded}</Text>
            </Box>
          ),
          hPad + padded,
          hMargin,
        );
      });

      const btmBorder = '╰' + '─'.repeat(Math.max(0, actualW - 2)) + '╯';
      pushLine(
        nextId(`usr_${m.id}_btm`),
        (
          <Box flexDirection="row" paddingLeft={hMargin}>
            <Text color={theme.border_subtle || '#3e3e42'} dimColor>
              {btmBorder}
            </Text>
          </Box>
        ),
        hPad + btmBorder,
        hMargin,
      );

      if (m.attachments && m.attachments.length > 0) {
        m.attachments.forEach((att, aIdx) => {
          const tag = getAttachmentCategoryTag(att);
          pushLine(
            nextId(`usr_${m.id}_att_${aIdx}`),
            (
              <Box flexDirection="row" paddingLeft={hMargin + 1}>
                <Text color={att.type === 'directory' ? '#38bdf8' : activeGold} bold>
                  {tag}
                </Text>
              </Box>
            ),
            ' '.repeat(hMargin + 1) + tag,
            hMargin + 1,
          );
        });
      }

      pushLine(
        nextId(`usr_${m.id}_sp`),
        (
          <Box height={1}>
            <Text>{' '}</Text>
          </Box>
        ),
        '',
        0,
      );
      continue;
    }

    // Assistant Turn in history
    const rawTools = m.blocks
      ? m.blocks.filter((b): b is { type: 'tool'; tool: ToolExecutionRecord } => b.type === 'tool').map((b) => b.tool)
      : (m.tools || []);
    const realTools = filterRealTools(rawTools);

    if (realTools.length === 0) {
      appendAssistantContentLines(m.content, `ast_${m.id}`);
    } else {
      const totalDur = realTools.reduce((acc, t) => acc + (t.duration_s || 0), 0);
      const editedTag = formatEditedFilesSummary(realTools);
      const ctrlOHint = showHints ? ` (Ctrl+O to ${stepsPanelOpen ? 'collapse' : 'expand'})` : '';
      const rawSummaryBody = `${formatWorkedSummary(realTools.length, totalDur)}${editedTag}${ctrlOHint}`;
      const summaryLineText = clampSingleLine(rawSummaryBody, Math.max(16, maxSingleRowBudget - 2));
      const arrow = stepsPanelOpen ? '⌄ ' : '› ';

      pushLine(
        nextId(`ast_${m.id}_ran_steps`),
        (
          <Box flexDirection="row" marginLeft={outputMargin}>
            <Text color={activeGold}>{arrow}</Text>
            <Text color={theme.text_faint} wrap="truncate">{summaryLineText}</Text>
          </Box>
        ),
        ' '.repeat(outputMargin) + arrow + summaryLineText,
        outputMargin,
      );

      const hasTextInBlocks = Boolean(m.blocks && m.blocks.some((b) => b.type === 'text'));
      if (stepsPanelOpen) {
        if (m.blocks && m.blocks.length > 0) {
          m.blocks.forEach((blk, bIdx) => {
            if (blk.type === 'thought') {
              appendThoughtBlockLines(blk.content, blk.label, `ast_${m.id}_th_${bIdx}`, false, m.thoughtDurationS, false);
            } else if (blk.type === 'text') {
              appendAssistantContentLines(blk.content, `ast_${m.id}_txt_${bIdx}`);
            } else if (blk.type === 'tool') {
              appendToolBlockLines(blk.tool, `ast_${m.id}_tl_${bIdx}`, false);
            }
          });
        } else {
          if (m.thoughts && m.thoughts.length > 0) {
            appendThoughtBlockLines(
              m.fullThought || m.thoughts.join('\n'),
              undefined,
              `ast_${m.id}`,
              false,
              m.thoughtDurationS,
              false,
            );
          }
          realTools.forEach((t, tIdx) => {
            appendToolBlockLines(t, `ast_${m.id}_tl_${tIdx}`, false);
          });
        }
      }

      if (!stepsPanelOpen || !hasTextInBlocks) {
        appendAssistantContentLines(m.content, `ast_${m.id}_final`);
      }
    }

    if (m.isCancelled) {
      const cancelDesc = ' · Execution halted by user. All commands above preserved for audit.';
      pushLine(
        nextId(`ast_${m.id}_cancelled`),
        (
          <Box flexDirection="row" marginLeft={outputMargin} marginTop={0} marginBottom={1}>
            <Text bold color={theme.error || '#f87171'}>[Cancelled]</Text>
            <Text color={theme.text_faint}>{cancelDesc}</Text>
          </Box>
        ),
        ' '.repeat(outputMargin) + '[Cancelled]' + cancelDesc,
        outputMargin,
      );
    } else if (m.isError || m.interruptedReason) {
      const errDesc = ` · ${m.interruptedReason || 'Execution halted. All executed steps above preserved for audit.'}`;
      pushLine(
        nextId(`ast_${m.id}_err_notice`),
        (
          <Box flexDirection="row" marginLeft={outputMargin} marginTop={0} marginBottom={1}>
            <Text bold color={theme.error || '#f87171'}>[Interrupted / Error]</Text>
            <Text color={theme.text_faint}>{errDesc}</Text>
          </Box>
        ),
        ' '.repeat(outputMargin) + '[Interrupted / Error]' + errDesc,
        outputMargin,
      );
    }
  }

  // 3. LIVE TURN (Two-tier: collapsed live dot OR full Ctrl+O steps panel)
  seenThoughtParagraphs.clear();
  const realLiveTools = filterRealTools(currentTurnTools);
  const hasLiveInlineThoughts = Boolean(activeTurnBlocks && activeTurnBlocks.some((b) => b.type === 'thought'));

  if (!stepsPanelOpen) {
    // Collapsed Live View:
    // - If real tools have completed in this turn, show compact progress summary bar
    if (realLiveTools.length > 0) {
      const dur = realLiveTools.reduce((acc, t) => acc + (t.duration_s || 0), 0);
      const editedTag = formatEditedFilesSummary(realLiveTools);
      const hintTag = showHints ? ' (Ctrl+O to expand)' : '';
      const lineStr = clampSingleLine(`${formatWorkedSummary(realLiveTools.length, dur)}${editedTag}${hintTag}`, Math.max(16, maxSingleRowBudget - 2));
      pushLine(
        nextId('live_tl_hdr_collapsed'),
        (
          <Box flexDirection="row" marginLeft={outputMargin}>
            <Text color={activeGold}>› </Text>
            <Text color={theme.text_faint} wrap="truncate">{lineStr}</Text>
          </Box>
        ),
        ' '.repeat(outputMargin) + '› ' + lineStr,
        outputMargin,
      );
    }

    // - Show compact live ThinkingDot header (and inner live reasoning prose if Ctrl+T is ON)
    if (activeThinking) {
      appendThoughtBlockLines(
        activeThinking.fullThought || activeThinking.thoughts.join('\n'),
        activeThinking.label,
        'live_compact_th',
        activeThinking.isRunning,
        activeThinking.durationS,
        true,
      );
    } else if (hasLiveInlineThoughts && activeTurnBlocks) {
      const thoughtBlocks = activeTurnBlocks.filter((b): b is { type: 'thought'; content: string; label?: string } => b.type === 'thought');
      const latestThought = thoughtBlocks[thoughtBlocks.length - 1];
      if (latestThought) {
        appendThoughtBlockLines(
          latestThought.content,
          latestThought.label,
          'live_compact_blk_th',
          true,
          undefined,
          true,
        );
      }
    }

    // - Render any explanatory text blocks accumulated so far
    if (activeTurnBlocks && activeTurnBlocks.length > 0) {
      activeTurnBlocks.forEach((blk, bIdx) => {
        if (blk.type === 'text') {
          appendAssistantContentLines(blk.content, `live_blk_${bIdx}`);
        }
      });
    }
  } else {
    // Expanded Full Steps Panel (Ctrl+O):
    if (realLiveTools.length > 0) {
      const dur = realLiveTools.reduce((acc, t) => acc + (t.duration_s || 0), 0);
      const editedTag = formatEditedFilesSummary(realLiveTools);
      const hintTag = showHints ? ' (Ctrl+O to collapse)' : '';
      const lineStr = clampSingleLine(`${formatWorkedSummary(realLiveTools.length, dur)}${editedTag}${hintTag}`, Math.max(16, maxSingleRowBudget - 2));
      pushLine(
        nextId('live_tl_hdr_expanded'),
        (
          <Box flexDirection="row" marginLeft={outputMargin}>
            <Text color={activeGold}>⌄ </Text>
            <Text color={theme.text_faint} wrap="truncate">{lineStr}</Text>
          </Box>
        ),
        ' '.repeat(outputMargin) + '⌄ ' + lineStr,
        outputMargin,
      );
    }

    if (!hasLiveInlineThoughts && activeThinking) {
      appendThoughtBlockLines(
        activeThinking.fullThought || activeThinking.thoughts.join('\n'),
        activeThinking.label,
        'live_init',
        activeThinking.isRunning,
        activeThinking.durationS,
        true,
      );
    }

    if (activeTurnBlocks && activeTurnBlocks.length > 0) {
      activeTurnBlocks.forEach((blk, bIdx) => {
        if (blk.type === 'thought') {
          const isBlockLive = (bIdx === activeTurnBlocks.length - 1) && Boolean(activeThinking?.isRunning);
          appendThoughtBlockLines(blk.content, blk.label, `live_blk_${bIdx}`, isBlockLive, activeThinking?.durationS, isBlockLive);
        } else if (blk.type === 'text') {
          appendAssistantContentLines(blk.content, `live_blk_${bIdx}`);
        } else if (blk.type === 'tool') {
          appendToolBlockLines(blk.tool, `live_tl_${bIdx}`, false);
        }
      });
      const lastBlock = activeTurnBlocks[activeTurnBlocks.length - 1];
      if (activeThinking?.isRunning && lastBlock && lastBlock.type !== 'thought') {
        appendThoughtBlockLines('', activeThinking.label || 'Thinking', 'live_next_th', true, undefined, true);
      }
    } else if (realLiveTools.length > 0) {
      realLiveTools.forEach((t, tIdx) => {
        appendToolBlockLines(t, `live_tl_${tIdx}`, true);
      });
    }
  }

  if (streamingAnswer.trim().length > 0) {
    const streamTrim = streamingAnswer.trim();
    const isAlreadyRendered = activeTurnBlocks?.some(
      (b) => b.type === 'text' && (b.content.trim() === streamTrim || b.content.includes(streamTrim)),
    );
    if (!isAlreadyRendered) {
      appendAssistantContentLines(streamingAnswer, 'live_stream');
    }
  }

  // Bottom active status indicator
  if (runningAction) {
    const spin = SPINNER_FRAMES[spinnerIndex] || '⠋';
    const clippedRunning = clampSingleLine(runningAction, Math.max(12, maxSingleRowBudget - 11));
    pushLine(
      nextId('live_running_action'),
      (
        <Box flexDirection="row" marginLeft={outputMargin}>
          <Text bold color="#4ade80">{spin} </Text>
          <Text color={theme.text_faint}>Running: </Text>
          <Text color="#4ade80" bold wrap="truncate">{clippedRunning}</Text>
        </Box>
      ),
      `${' '.repeat(outputMargin)}${spin} Running: ${clippedRunning}`,
      outputMargin,
    );
  }

  // Pending confirmation diff
  if (pendingConfirmation) {
    const pAction = pendingConfirmation.action;
    const pArgs = pendingConfirmation.args || {};
    const isFileOp = Boolean(
      pArgs.is_file_op ||
      ['write_file', 'edit_file', 'multi_edit', 'delete_file', 'patch', 'write', 'edit'].includes(pAction),
    );
    const filePath = (pArgs.file_path || pArgs.path || pArgs.file || '') as string;
    const diffText = (pArgs.diff as string) || '';

    let effectiveDiff = diffText;
    if (!effectiveDiff && isFileOp) {
      if (pAction === 'write_file' && typeof pArgs.content === 'string') {
        const content = (pArgs.content as string).replace(/\r\n/g, '\n').replace(/\r/g, '\n');
        const lines = content.split('\n');
        effectiveDiff = [
          '--- /dev/null',
          `+++ b/${filePath || 'new_file'}`,
          `@@ -0,0 +1,${lines.length} @@`,
          ...lines.map((l) => `+${l}`),
        ].join('\n');
      } else if (pAction === 'edit_file' && typeof pArgs.old_text === 'string' && typeof pArgs.new_text === 'string') {
        const oldLines = (pArgs.old_text as string).replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n');
        const newLines = (pArgs.new_text as string).replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n');
        effectiveDiff = [
          `--- a/${filePath}`,
          `+++ b/${filePath}`,
          `@@ -1,${oldLines.length} +1,${newLines.length} @@`,
          ...oldLines.map((l) => `-${l}`),
          ...newLines.map((l) => `+${l}`),
        ].join('\n');
      }
    }

    if (effectiveDiff) {
      const diffPad = ' '.repeat(outputMargin + 2);
      pushLine(
        nextId('live_diff_header'),
        (
          <Box flexDirection="row" marginLeft={outputMargin + 2} marginTop={1}>
            <Text bold color={activeGold}>File Modification: </Text>
            <Text color="#38bdf8">{filePath || 'file'}</Text>
          </Box>
        ),
        `${diffPad}File Modification: ${filePath || 'file'}`,
        outputMargin + 2,
      );

      const diffRawLines = effectiveDiff.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n');
      const maxDiff = isConfirmationDiffExpanded ? diffRawLines.length : Math.min(diffRawLines.length, 12);
      for (let dIdx = 0; dIdx < maxDiff; dIdx++) {
        const dLine = diffRawLines[dIdx] || '';
        let color = theme.text_faint;
        if (dLine.startsWith('+')) color = '#4ade80';
        else if (dLine.startsWith('-')) color = '#f87171';
        else if (dLine.startsWith('@@')) color = '#38bdf8';
        const clipped = dLine.slice(0, Math.max(20, contentTextWidth - 4));
        pushLine(
          nextId(`live_diff_${dIdx}`),
          (
            <Box flexDirection="row" marginLeft={outputMargin + 2}>
              <Text color={color}>{clipped}</Text>
            </Box>
          ),
          diffPad + clipped,
          outputMargin + 2,
        );
      }
      if (!isConfirmationDiffExpanded && diffRawLines.length > maxDiff) {
        const moreDiff = `... (+${diffRawLines.length - maxDiff} more diff lines, press D to expand)`;
        pushLine(
          nextId('live_diff_more'),
          (
            <Box flexDirection="row" marginLeft={outputMargin + 2}>
              <Text color={theme.text_dim} italic>{moreDiff}</Text>
            </Box>
          ),
          diffPad + moreDiff,
          outputMargin + 2,
        );
      }
    }
  }

  // 4. VIEWPORT WINDOWING & TRUE SMOOTH SCROLLING
  const totalLines = virtualLines.length;
  const maxLines = Math.max(4, viewportHeight);
  const maxScrollOffset = Math.max(0, totalLines - maxLines);
  const clampedOffset = Math.min(scrollOffset, maxScrollOffset);
  const startIndex = Math.max(0, totalLines - maxLines - clampedOffset);
  const endIndex = Math.min(totalLines, startIndex + maxLines);
  const visibleLines = virtualLines.slice(startIndex, endIndex);

  useEffect(() => {
    if (maxScrollRef) {
      maxScrollRef.current = maxScrollOffset;
    }
    if (visibleStartIndexRef) {
      visibleStartIndexRef.current = startIndex;
    }
    if (virtualLinesMetaRef) {
      virtualLinesMetaRef.current = virtualLines.map((l) => ({
        plainText: l.plainText || '',
        indent: l.indent || 0,
      }));
    }
  }); // intentionally no dep array — runs after every commit

  // 5. VISUAL SELECTION HIGHLIGHT (zero layout shift)
  const normSelection =
    selectionRange && !isSelectionEmpty(selectionRange)
      ? normalizeSelectionRange(selectionRange.start, selectionRange.end)
      : null;

  const renderLineNode = (item: VirtualLine, absIdx: number): React.ReactNode => {
    if (!normSelection || absIdx < normSelection.start.lineIdx || absIdx > normSelection.end.lineIdx) {
      return item.node;
    }
    const plain = item.plainText ?? '';
    if (!plain) return item.node;

    const lineIndent = Math.min(item.indent || 0, plain.length);
    let colStart = 0;
    let colEnd = plain.length;

    if (normSelection.start.lineIdx === normSelection.end.lineIdx) {
      colStart = normSelection.start.col;
      colEnd = normSelection.end.col;
    } else if (absIdx === normSelection.start.lineIdx) {
      colStart = normSelection.start.col;
      colEnd = plain.length;
    } else if (absIdx === normSelection.end.lineIdx) {
      colStart = lineIndent;
      colEnd = normSelection.end.col;
    } else {
      colStart = lineIndent;
      colEnd = plain.length;
    }

    const clampedStart = Math.max(0, Math.min(plain.length, colStart));
    const clampedEnd = Math.max(clampedStart, Math.min(plain.length, colEnd));
    if (clampedEnd <= clampedStart) {
      return item.node;
    }

    const before = plain.slice(0, clampedStart);
    const selected = plain.slice(clampedStart, clampedEnd);
    const after = plain.slice(clampedEnd);

    return (
      <Box flexDirection="row">
        {before ? <Text color={theme.text}>{before}</Text> : null}
        <Text
          backgroundColor={theme.is_no_color ? undefined : activeGold}
          color={theme.is_no_color ? undefined : (theme.is_dark ? '#121214' : '#1d1d1f')}
          inverse={Boolean(theme.is_no_color)}
        >
          {selected}
        </Text>
        {after ? <Text color={theme.text}>{after}</Text> : null}
      </Box>
    );
  };

  return (
    <Box flexDirection="column" height={maxLines} width="100%" flexShrink={0}>
      {visibleLines.map((item, idx) => {
        const absIdx = startIndex + idx;
        return (
          <Box key={item.id || `line_${absIdx}`} height={1} flexShrink={0}>
            {renderLineNode(item, absIdx)}
          </Box>
        );
      })}
    </Box>
  );
};
