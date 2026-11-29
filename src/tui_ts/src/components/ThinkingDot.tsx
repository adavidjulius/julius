import React, { useState, useEffect } from 'react';
import { Box, Text } from 'ink';
import type { ThemeTokens, WorkingStep } from '../types.js';
import { DARK_THEME } from '../theme/tokens.js';
import { BLOCK_SOFT_SWEEP, oneCellFrame, isReducedMotion } from '../motion.js';
import {
  stripThinkingPrefix,
  cleanThinkingLabel,
  formatThinkingHeader,
  dedupeThoughtLines,
} from '../utils/thinkingFormat.js';

export interface ThinkingDotProps {
  label?: string;
  fullThought?: string;
  thoughts?: string[];
  workingSteps?: WorkingStep[];
  activeAction?: string;
  isRunning?: boolean;
  durationS?: number;
  isExpanded?: boolean;
  isThinkingTextOpen?: boolean;
  showHints?: boolean;
  onToggle?: () => void;
  theme?: ThemeTokens;
  horizontalMargin?: number;
  columns?: number;
}

export function sanitizeThought(raw: string): string {
  if (!raw || typeof raw !== 'string') return '';
  let clean = raw.trim();

  // Extract inner thought only when the payload is actually JSON / fenced JSON
  const looksLikeJsonPayload =
    clean.startsWith('{') ||
    clean.startsWith('```') ||
    /^json\s*\{/i.test(clean);

  const mJsonTh = looksLikeJsonPayload
    ? clean.match(/"thought"\s*:\s*"((?:[^"\\]|\\.)*)(?:"|$)/)
    : null;
  if (mJsonTh && mJsonTh[1]) {
    clean = mJsonTh[1]
      .replace(/\\"/g, '"')
      .replace(/\\n/g, '\n')
      .replace(/\\t/g, ' ')
      .replace(/\\\\/g, '\\')
      .trim();
  } else {
    // Extract all <think>/<thought>/<reasoning> tag contents if present, otherwise strip stray tags
    const tagBlocks = [...clean.matchAll(/<(?:think|thought|reasoning)>([\s\S]*?)(?:<\/(?:think|thought|reasoning)>|$)/gi)]
      .map((m) => (m[1] || '').trim())
      .filter(Boolean);
    if (tagBlocks.length > 0 && /^<(?:think|thought|reasoning)>/i.test(clean)) {
      clean = tagBlocks.join('\n');
    } else {
      clean = clean.replace(/<\/?(?:think|thought|reasoning)>/gi, '');
    }

    // Strip markdown code fences like ```json, ```, ```text
    clean = clean.replace(/^```[a-zA-Z0-9_-]*\s*/gm, '');
    clean = clean.replace(/\s*```$/gm, '');
    clean = clean.replace(/```[a-zA-Z0-9_-]*/g, '');
    clean = clean.replace(/```/g, '');

    // Strip leading prefixes like "Thought:", "Thinking Process:", "Reasoning:" while preserving paragraph newlines
    clean = stripThinkingPrefix(clean, { preserveNewlines: true });
  }

  // Strip trailing raw JSON protocol fragments without truncating prose filenames like config.json{...}
  clean = clean.replace(/(?:^|\s)json\{[\s\S]*/gi, '');
  clean = clean.trim().replace(/^`+|`+$/g, '').trim();

  // Reject if the thought is just raw JSON syntax, braces, or protocol markers
  if (!clean) return '';
  const lower = clean.toLowerCase();
  if (['json', '```', '```json', '{', '}', '{}', '[]', 'none', 'null'].includes(lower)) {
    return '';
  }
  // Reject execution/action status strings so only authentic API thoughts are displayed
  if (/^(?:executing|running|executed|tool_call)\b/i.test(clean)) {
    return '';
  }
  if (lower.startsWith('executing action') || lower.startsWith('executing direct command') || lower === '(no thought)') {
    return '';
  }
  if (lower.startsWith('{"action"') || lower.startsWith('{"actions"') || lower.startsWith('"action":') || lower.startsWith('action:')) {
    return '';
  }
  if (clean.startsWith('{') && (clean.includes('"action"') || clean.includes('"actions"'))) {
    return '';
  }
  if (/^[{}()[\]"':;,` \n\r\t]+$/.test(clean)) {
    return '';
  }

  return clean.trim();
}

export function formatSummary(text: string, maxLen: number = 65): string {
  const clean = sanitizeThought(text);
  if (!clean) return 'Thinking';
  const rawLabel = cleanThinkingLabel(clean, maxLen);
  return formatThinkingHeader(rawLabel, maxLen + 12);
}

/**
 * Ergonomic reasoning progression indicator and dynamic thinking panel.
 * Supports two-tier Ctrl+T live thinking prose toggling and 30-day gated hints.
 */
export const ThinkingDot: React.FC<ThinkingDotProps> = ({
  label = '',
  fullThought = '',
  thoughts = [],
  isRunning = true,
  durationS = 0,
  isExpanded = false,
  isThinkingTextOpen,
  showHints = true,
  theme = DARK_THEME,
  horizontalMargin,
  columns,
}) => {
  const [elapsedMs, setElapsedMs] = useState(0);

  useEffect(() => {
    if (!isRunning) return;
    const start = Date.now();
    const timer = setInterval(() => {
      setElapsedMs(Date.now() - start);
    }, 60);
    return () => clearInterval(timer);
  }, [isRunning]);

  const thinkingOpen = isThinkingTextOpen !== undefined ? isThinkingTextOpen : isExpanded;
  const activeGold = theme.brand_gold || theme.accent || '#c8b896';
  const motionFrame = oneCellFrame(BLOCK_SOFT_SWEEP, elapsedMs);
  const frame = isReducedMotion() ? '⠋' : motionFrame.glyph;

  // Derive raw clean label without baking in "Thinking -"
  let rawLabel = stripThinkingPrefix(label || '');
  if (!rawLabel || /^(?:thinking|running)$/i.test(rawLabel)) {
    if (thoughts.length > 0) {
      rawLabel = cleanThinkingLabel(sanitizeThought(thoughts[thoughts.length - 1] || ''));
    } else if (fullThought) {
      rawLabel = cleanThinkingLabel(sanitizeThought(fullThought));
    } else {
      rawLabel = '';
    }
  }

  // Filter thoughts to clean readable, deduplicated items
  const rawList = thoughts.length > 0 ? thoughts : (fullThought ? [fullThought] : []);
  const displayedThoughts = dedupeThoughtLines(
    rawList
      .map(sanitizeThought)
      .filter((th) => th && !th.startsWith('{') && !th.startsWith('```') && th.toLowerCase() !== 'json'),
  );

  // Dynamic Saccadic Measure Calculation
  const termCols = columns || (typeof process !== 'undefined' && process.stdout?.columns ? process.stdout.columns : 80);
  const hMargin = horizontalMargin !== undefined ? horizontalMargin : (termCols < 90 ? 2 : 4);
  const maxAllowedWidth = Math.max(28, termCols - (hMargin * 2) - 4);

  let maxThoughtLen = 0;
  for (const th of displayedThoughts) {
    for (const l of th.split('\n')) {
      if (l.length > maxThoughtLen) maxThoughtLen = l.length;
    }
  }
  const dynamicCardWidth = Math.min(Math.min(76, maxAllowedWidth), Math.max(30, maxThoughtLen + 4));

  const hintText = showHints
    ? (thinkingOpen ? '(Ctrl+T to hide)' : '(Ctrl+T for thinking)')
    : '';
  const hintBudget = hintText ? hintText.length + 2 : 0;
  const timerStr = isRunning ? ` ${(elapsedMs / 1000).toFixed(1)}s` : '';
  const maxHeaderWidth = Math.max(16, termCols - 10 - hintBudget - timerStr.length);
  const headerDisplay = formatThinkingHeader(
    rawLabel,
    maxHeaderWidth,
    !isRunning && durationS > 0 ? durationS : undefined,
  );

  return (
    <Box
      flexDirection="column"
      marginTop={1}
      marginBottom={1}
      marginLeft={hMargin}
      marginRight={hMargin}
    >
      {/* Single-line Thinking Header: Prefix added in one place only */}
      <Box flexDirection="row" justifyContent="space-between" alignItems="center" width={Math.max(dynamicCardWidth, Math.min(maxAllowedWidth, headerDisplay.length + hintBudget + 8))}>
        <Box flexDirection="row" alignItems="center">
          <Text color={theme.text_faint}>
            {thinkingOpen ? '⌄ ' : '› '}
          </Text>
          {isRunning ? (
            <Text bold color={activeGold}>
              {frame}{' '}
            </Text>
          ) : (
            <Text color={theme.text_dim}>
              ●{' '}
            </Text>
          )}
          <Text bold={thinkingOpen} color={thinkingOpen ? activeGold : (isRunning ? theme.text : theme.text_dim)}>
            {headerDisplay}
          </Text>
          {isRunning && (
            <Text color={theme.text_faint}>{timerStr}</Text>
          )}
        </Box>
        {hintText ? (
          <Text color={theme.text_faint}> {hintText}</Text>
        ) : null}
      </Box>

      {/* Expanded inner thinking paragraphs (controlled by Ctrl+T) */}
      {thinkingOpen && (
        <Box
          flexDirection="column"
          width={dynamicCardWidth}
          paddingLeft={1}
          paddingRight={1}
          marginTop={1}
        >
          {displayedThoughts.length > 0 ? (
            displayedThoughts.map((th, idx) => (
              <Box key={idx} flexDirection="row" marginBottom={idx < displayedThoughts.length - 1 ? 1 : 0}>
                <Text bold color={activeGold}>› </Text>
                <Box flexGrow={1}>
                  <Text color="#ded2b8" wrap="wrap">{th}</Text>
                </Box>
              </Box>
            ))
          ) : (
            <Box>
              <Text italic color={theme.text_faint}>
                (Analyzing task requirements and formulating steps…)
              </Text>
            </Box>
          )}
        </Box>
      )}
    </Box>
  );
};
