import React from 'react';
import { Box, Text } from 'ink';
import type { ThemeTokens } from '../types.js';
import { DARK_THEME } from '../theme/tokens.js';

export interface DiffViewerProps {
  diffText?: string;
  filePath?: string;
  additions?: number;
  deletions?: number;
  isExpanded?: boolean;
  maxCollapsedLines?: number;
  theme?: ThemeTokens;
  columns?: number;
}

interface ParsedDiffLine {
  type: 'add' | 'remove' | 'context' | 'header' | 'file_header';
  text: string;
  oldLineNumber?: number;
  newLineNumber?: number;
  wordDiff?: {
    text: string;
    isDiff: boolean;
  }[];
}

/**
 * Perform simple word-level diffing between two lines.
 */
function computeWordDiff(
  oldLine: string,
  newLine: string,
): { oldParts: { text: string; isDiff: boolean }[]; newParts: { text: string; isDiff: boolean }[] } {
  const oldWords = oldLine.split(/(\s+|[^\w\s]+)/);
  const newWords = newLine.split(/(\s+|[^\w\s]+)/);

  const oldSet = new Set(oldWords.filter((w) => w.trim().length > 0));
  const newSet = new Set(newWords.filter((w) => w.trim().length > 0));

  const oldParts = oldWords.map((w) => ({
    text: w,
    isDiff: w.trim().length > 0 && !newSet.has(w),
  }));

  const newParts = newWords.map((w) => ({
    text: w,
    isDiff: w.trim().length > 0 && !oldSet.has(w),
  }));

  return { oldParts, newParts };
}

/**
 * Parse a unified diff string into structured lines with line numbers and paired word diffs.
 */
function parseUnifiedDiff(diff: string): ParsedDiffLine[] {
  if (!diff || typeof diff !== 'string') return [];
  const rawLines = diff.split('\n');
  const parsed: ParsedDiffLine[] = [];

  let currentOldLine = 0;
  let currentNewLine = 0;

  for (let i = 0; i < rawLines.length; i++) {
    const line = rawLines[i] ?? '';
    if (line.startsWith('---') || line.startsWith('+++')) {
      parsed.push({ type: 'file_header', text: line });
      continue;
    }

    if (line.startsWith('@@')) {
      // Example: @@ -10,6 +10,8 @@
      const m = line.match(/@@\s*-(\d+)(?:,\d+)?\s*\+(\d+)(?:,\d+)?\s*@@/);
      if (m && m[1] && m[2]) {
        currentOldLine = parseInt(m[1], 10);
        currentNewLine = parseInt(m[2], 10);
      }
      parsed.push({ type: 'header', text: line });
      continue;
    }

    if (line.startsWith('+')) {
      parsed.push({
        type: 'add',
        text: line.slice(1),
        newLineNumber: currentNewLine,
      });
      currentNewLine++;
    } else if (line.startsWith('-')) {
      parsed.push({
        type: 'remove',
        text: line.slice(1),
        oldLineNumber: currentOldLine,
      });
      currentOldLine++;
    } else {
      const text = line.startsWith(' ') ? line.slice(1) : line;
      parsed.push({
        type: 'context',
        text,
        oldLineNumber: currentOldLine,
        newLineNumber: currentNewLine,
      });
      currentOldLine++;
      currentNewLine++;
    }
  }

  // Second pass: apply word-level diffing between adjacent remove and add lines
  for (let i = 0; i < parsed.length - 1; i++) {
    const cur = parsed[i];
    const nxt = parsed[i + 1];
    if (cur && nxt && cur.type === 'remove' && nxt.type === 'add') {
      const { oldParts, newParts } = computeWordDiff(cur.text, nxt.text);
      cur.wordDiff = oldParts;
      nxt.wordDiff = newParts;
    }
  }

  return parsed;
}

export const DiffViewer: React.FC<DiffViewerProps> = ({
  diffText = '',
  filePath = '',
  additions,
  deletions,
  isExpanded = false,
  maxCollapsedLines = 14,
  theme = DARK_THEME,
  columns,
}) => {
  const brandGold = theme.brand_gold || theme.accent || '#c8b896';
  const termCols = columns || (typeof process !== 'undefined' && process.stdout?.columns ? process.stdout.columns : 80);
  const maxContentWidth = Math.max(30, termCols - 14);

  const parsedLines = parseUnifiedDiff(diffText);

  // Compute additions & deletions if not explicitly provided
  let adds = additions;
  let dels = deletions;
  if (adds === undefined || dels === undefined) {
    adds = 0;
    dels = 0;
    for (const l of parsedLines) {
      if (l.type === 'add') adds++;
      else if (l.type === 'remove') dels++;
    }
  }

  // Filter out raw file headers like "--- a/file" and "+++ b/file" to keep visual noise minimal
  const displayLines = parsedLines.filter((l) => l.type !== 'file_header');
  const totalDisplayLines = displayLines.length;

  const linesToRender = isExpanded
    ? displayLines
    : displayLines.slice(0, maxCollapsedLines);
  const hiddenCount = totalDisplayLines - linesToRender.length;

  // Compute maximum line number width for clean gutter alignment
  let maxLineNum = 0;
  for (const l of linesToRender) {
    if (l.newLineNumber && l.newLineNumber > maxLineNum) maxLineNum = l.newLineNumber;
    if (l.oldLineNumber && l.oldLineNumber > maxLineNum) maxLineNum = l.oldLineNumber;
  }
  const gutterWidth = Math.max(3, maxLineNum.toString().length);

  return (
    <Box flexDirection="column" marginTop={0} marginBottom={1}>
      {/* File & Changes Statistics Header */}
      <Box flexDirection="row" justifyContent="space-between" alignItems="center" marginBottom={1}>
        <Box flexDirection="row" alignItems="center">
          <Text color={theme.text_faint}>📄 </Text>
          <Text bold color={brandGold}>
            {filePath || 'Modified Workspace File'}
          </Text>
        </Box>
        <Box flexDirection="row" alignItems="center">
          {adds > 0 && (
            <Text bold color={theme.success}>
              +{adds} {adds === 1 ? 'line' : 'lines'}{' '}
            </Text>
          )}
          {adds > 0 && dels > 0 && <Text color={theme.text_faint}>· </Text>}
          {dels > 0 && (
            <Text bold color={theme.error}>
              -{dels} {dels === 1 ? 'line' : 'lines'}
            </Text>
          )}
          {adds === 0 && dels === 0 && (
            <Text color={theme.text_dim}>No changes detected</Text>
          )}
        </Box>
      </Box>

      {/* Diff Code Box with Gutter and Highlighting */}
      <Box
        flexDirection="column"
        borderStyle="round"
        borderColor={theme.border_idle}
        paddingLeft={1}
        paddingRight={1}
        paddingTop={0}
        paddingBottom={0}
      >
        {linesToRender.length === 0 ? (
          <Box padding={1}>
            <Text italic color={theme.text_faint}>
              (No diff preview available)
            </Text>
          </Box>
        ) : (
          linesToRender.map((line, idx) => {
            if (line.type === 'header') {
              return (
                <Box key={idx} flexDirection="row" marginTop={idx > 0 ? 1 : 0}>
                  <Text color={theme.accent || '#38bdf8'}>{line.text}</Text>
                </Box>
              );
            }

            const isAdd = line.type === 'add';
            const isRemove = line.type === 'remove';
            const lineNum = isAdd
              ? line.newLineNumber
              : isRemove
                ? line.oldLineNumber
                : line.newLineNumber || line.oldLineNumber;

            const gutterStr = (lineNum !== undefined ? lineNum.toString().padStart(gutterWidth) : ' '.repeat(gutterWidth)) + ' ';
            const symbol = isAdd ? '+ ' : isRemove ? '- ' : '  ';

            let symbolColor = theme.text_faint;
            let lineTextColor = theme.text;
            let borderIndicatorColor = theme.border_idle || '#3e3e42';

            if (isAdd) {
              symbolColor = theme.success || '#4ade80';
              lineTextColor = '#4ade80';
              borderIndicatorColor = theme.success || '#22c55e';
            } else if (isRemove) {
              symbolColor = theme.error || '#f87171';
              lineTextColor = '#f87171';
              borderIndicatorColor = theme.error || '#ef4444';
            } else {
              lineTextColor = theme.text_dim;
            }

            // Word diff rendering if available
            const hasWordDiff = Boolean(line.wordDiff && line.wordDiff.length > 0);

            return (
              <Box key={idx} flexDirection="row" width={maxContentWidth}>
                {/* Border-only indicator on left (Green for added, Red for removed) */}
                <Box flexShrink={0} width={2}>
                  <Text color={borderIndicatorColor}>│ </Text>
                </Box>

                {/* Gutter (Line Number + Symbol) */}
                <Box flexShrink={0} width={gutterWidth + 3}>
                  <Text color={theme.text_faint}>{gutterStr}</Text>
                  <Text bold color={symbolColor}>
                    {symbol}
                  </Text>
                </Box>

                {/* Line Content with clean text and no solid background fill */}
                <Box flexGrow={1} flexShrink={1}>
                  {hasWordDiff ? (
                    <Text wrap="wrap">
                      {line.wordDiff!.map((part, pIdx) => {
                        if (part.isDiff) {
                          return (
                            <Text
                              key={pIdx}
                              bold
                              color={isAdd ? '#4ade80' : '#f87171'}
                            >
                              {part.text}
                            </Text>
                          );
                        }
                        return (
                          <Text key={pIdx} color={lineTextColor}>
                            {part.text}
                          </Text>
                        );
                      })}
                    </Text>
                  ) : (
                    <Text color={lineTextColor} wrap="wrap">
                      {line.text || ' '}
                    </Text>
                  )}
                </Box>
              </Box>
            );
          })
        )}

        {/* Hidden lines expand indicator */}
        {hiddenCount > 0 && (
          <Box flexDirection="row" justifyContent="center" marginTop={1} marginBottom={0}>
            <Text color={brandGold}>
              ... +{hiddenCount} more lines (press [D] to toggle full diff) ...
            </Text>
          </Box>
        )}
      </Box>
    </Box>
  );
};
