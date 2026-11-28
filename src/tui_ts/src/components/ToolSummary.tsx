import React, { useState } from 'react';
import { Box, Text } from 'ink';
import path from 'node:path';
import type { ThemeTokens, ToolExecutionRecord } from '../types.js';
import { DARK_THEME } from '../theme/tokens.js';
import { shouldShowHint } from '../utils/hintManager.js';

export interface ToolSummaryProps {
  tools: ToolExecutionRecord[];
  totalDurationS?: number;
  isExpanded?: boolean;
  onToggle?: () => void;
  showHints?: boolean;
  theme?: ThemeTokens;
  horizontalMargin?: number;
  columns?: number;
}

export function formatStepDuration(seconds: number): string {
  if (seconds <= 0) return '0.1s';
  if (seconds < 60) return `${Math.round(seconds) || 0.1}s`;
  const mins = Math.max(1, Math.round(seconds / 60));
  return `${mins} min`;
}

/**
 * Filter out internal protocol actions and conversational responses.
 * Returns only genuine tool/command executions.
 */
export function filterRealTools(tools?: ToolExecutionRecord[]): ToolExecutionRecord[] {
  if (!tools || tools.length === 0) return [];
  return tools.filter((t) => {
    const name = (t.tool_name || (t as any).name || '').toLowerCase();
    const summary = (t.summary || '').toLowerCase();
    if (!name && !summary) return false;
    if (['converse', 'done', 'finish', 'ask_human', 'none', 'chat', 'message'].includes(name)) {
      return false;
    }
    if (
      summary.startsWith('executed converse') ||
      summary.startsWith('conversation recorded') ||
      summary.startsWith('task completed')
    ) {
      return false;
    }
    return true;
  });
}

/**
 * Format compact edited-files summary for collapsed ToolSummary bars,
 * e.g. " · Edited 2 files (App.tsx +14/-3, event_bridge.py +8/-1)".
 */
export function formatEditedFilesSummary(tools?: ToolExecutionRecord[]): string {
  const realTools = filterRealTools(tools);
  if (realTools.length === 0) return '';

  const byPath = new Map<string, { additions: number; deletions: number }>();
  for (const t of realTools) {
    const fc = t.file_change;
    if (!fc || !fc.path) continue;
    const prev = byPath.get(fc.path);
    if (prev) {
      prev.additions += fc.additions || 0;
      prev.deletions += fc.deletions || 0;
    } else {
      byPath.set(fc.path, {
        additions: fc.additions || 0,
        deletions: fc.deletions || 0,
      });
    }
  }

  if (byPath.size === 0) return '';

  const entries = Array.from(byPath.entries());
  const preview = entries.slice(0, 3).map(([filePath, stats]) => {
    const base = path.basename(filePath) || filePath;
    return `${base} +${stats.additions}/-${stats.deletions}`;
  });
  if (entries.length > 3) {
    preview.push(`+${entries.length - 3} more`);
  }

  return ` · Edited ${entries.length} file${entries.length !== 1 ? 's' : ''} (${preview.join(', ')})`;
}

/**
 * Ergonomic, quiet collapsible tool activity summary.
 * Designed with reading psychology and cognitive ergonomics:
 * - Dynamic Saccadic Measure: Adapts card width to command content (52 to 76 cols).
 * - Zero Cognitive Clutter: Displays strictly executed commands & edited file diffs, NEVER stdout/stderr dumps.
 * - Suppressed on Simple Answers: Only renders when genuine system commands/tools were executed.
 */
export const ToolSummary: React.FC<ToolSummaryProps> = ({
  tools,
  totalDurationS = 0,
  isExpanded: controlledExpanded,
  showHints = true,
  theme = DARK_THEME,
  horizontalMargin,
  columns,
}) => {
  const [internalExpanded, setInternalExpanded] = useState(false);

  const realTools = filterRealTools(tools);
  if (realTools.length === 0) {
    return null;
  }

  const expanded = controlledExpanded !== undefined ? controlledExpanded : internalExpanded;
  const count = realTools.length;
  const durS =
    totalDurationS > 0
      ? totalDurationS
      : realTools.reduce((acc, t) => acc + (t.duration_s || 0.1), 0);
  const timeStr = formatStepDuration(durS);
  const editedSummary = formatEditedFilesSummary(realTools);
  const activeGold = theme.brand_gold || theme.accent || '#c8b896';

  const termCols = columns || (typeof process !== 'undefined' && process.stdout?.columns ? process.stdout.columns : 80);
  const hMargin = horizontalMargin !== undefined ? horizontalMargin : (termCols < 90 ? 2 : 4);
  const maxAllowedWidth = Math.max(28, termCols - (hMargin * 2) - 4);

  // Dynamic Saccadic Measure: adapts to terminal width
  let maxCmdLen = 0;
  for (const t of realTools) {
    const cmdStr = (t.file_change?.path || t.command || (t.args ? JSON.stringify(t.args) : t.summary) || '').trim();
    for (const line of cmdStr.split('\n')) {
      if (line.length > maxCmdLen) maxCmdLen = line.length;
    }
  }
  const minCardWidth = Math.min(48, maxAllowedWidth);
  const dynamicCardWidth = Math.min(Math.min(76, maxAllowedWidth), Math.max(minCardWidth, maxCmdLen + 12));

  const showCtrlOHint = showHints && shouldShowHint('ctrl_o');

  return (
    <Box
      flexDirection="column"
      marginTop={0}
      marginBottom={1}
      marginLeft={hMargin}
      marginRight={hMargin}
    >
      {/* Collapsed / header single-line view: clean arrow, step count, duration, edited files */}
      <Box flexDirection="row" alignItems="center">
        <Text color={theme.text_faint}>
          {expanded ? '⌄ ' : '› '}
        </Text>
        <Text color={theme.text_dim}>
          Worked for {timeStr} · {count} step{count !== 1 ? 's' : ''}{editedSummary}
          {!expanded && showCtrlOHint ? ' (Ctrl+O to expand)' : ''}
        </Text>
      </Box>

      {/* Expanded dynamic ergonomic card: commands and compact edited-file diffs */}
      {expanded && (
        <Box
          flexDirection="column"
          width={dynamicCardWidth}
          borderStyle="round"
          borderColor={theme.border_idle || '#3e3e42'}
          paddingLeft={2}
          paddingRight={2}
          paddingTop={0}
          paddingBottom={0}
          marginTop={1}
          marginBottom={0}
        >
          {/* Header line with title and collapse hint */}
          <Box flexDirection="row" justifyContent="space-between" marginBottom={1}>
            <Text bold color={activeGold}>
              ● Executed Command{count > 1 ? 's' : ''}
            </Text>
            {showCtrlOHint && (
              <Text color={theme.text_faint}>
                [Ctrl+O: collapse]
              </Text>
            )}
          </Box>

          {/* Clean command & edited-file list */}
          {realTools.map((t, idx) => {
            const durTag = t.duration_s > 0 ? ` · ${formatStepDuration(t.duration_s)}` : '';
            const fc = t.file_change;
            if (fc) {
              const verb = fc.action === 'created' ? 'Created' : fc.action === 'deleted' ? 'Deleted' : 'Edited';
              const diffLines = (fc.diff || '')
                .split('\n')
                .filter((l) => !l.startsWith('---') && !l.startsWith('+++'));
              const visibleDiff = diffLines.slice(0, 24);
              const hiddenCount = Math.max(0, diffLines.length - visibleDiff.length) + (fc.truncated_lines || 0);

              return (
                <Box key={idx} flexDirection="column" marginBottom={idx < realTools.length - 1 ? 1 : 0}>
                  <Box flexDirection="row" justifyContent="space-between">
                    <Box flexDirection="row">
                      <Text bold color={activeGold}>✎ {verb} </Text>
                      <Text color="#38bdf8" bold>{fc.path}</Text>
                      <Text color={theme.success || '#4ade80'}> (+{fc.additions}</Text>
                      <Text color={theme.error || '#f87171'}> -{fc.deletions}</Text>
                      <Text color={theme.text_faint}>)</Text>
                    </Box>
                    {durTag ? <Text color={theme.text_faint}>{durTag}</Text> : null}
                  </Box>
                  {visibleDiff.map((dl, dIdx) => {
                    let dlColor = theme.text_dim;
                    if (dl.startsWith('+')) dlColor = theme.success || '#4ade80';
                    else if (dl.startsWith('-')) dlColor = theme.error || '#f87171';
                    else if (dl.startsWith('@@')) dlColor = '#38bdf8';
                    return (
                      <Text key={dIdx} color={dlColor} wrap="truncate">
                        {'  '}{dl}
                      </Text>
                    );
                  })}
                  {hiddenCount > 0 && (
                    <Text color={theme.text_faint} italic>
                      {'  '}… +{hiddenCount} more lines
                    </Text>
                  )}
                </Box>
              );
            }

            const rawCmd = (t.command || (t.args ? JSON.stringify(t.args) : t.summary)).trim();
            const cleanCmd = rawCmd.startsWith('$') ? rawCmd.slice(1).trim() : rawCmd;

            return (
              <Box
                key={idx}
                flexDirection="row"
                marginBottom={idx < realTools.length - 1 ? 1 : 0}
              >
                <Text bold color={activeGold}>$ </Text>
                <Box flexGrow={1} flexDirection="row" justifyContent="space-between">
                  <Text color="#38bdf8" wrap="wrap">
                    {cleanCmd}
                  </Text>
                  {durTag ? (
                    <Text color={theme.text_faint}>{durTag}</Text>
                  ) : null}
                </Box>
              </Box>
            );
          })}
        </Box>
      )}
    </Box>
  );
};
