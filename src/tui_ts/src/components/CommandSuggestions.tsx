import React from 'react';
import { Box, Text } from 'ink';
import type { ThemeTokens } from '../types.js';
import { DARK_THEME } from '../theme/tokens.js';

export interface CommandSuggestionsProps {
  query: string;
  selectedIndex?: number;
  theme?: ThemeTokens;
}

export const COMMANDS: [cmd: string, desc: string][] = [
  ['/help', 'Show keyboard shortcuts and command guide'],
  ['/goal', 'Set, inspect, or refine current project objective'],
  ['/plan', 'Analyze task and propose structured implementation plan without changes'],
  ['/teamwork', 'Coordinate multi-agent teamwork subagents for specialized workflows'],
  ['/act', 'Execute autonomous task directly'],
  ['/model', 'Switch active reasoning model (F2 picker)'],
  ['/link', 'Link an external connector (tool, provider, MCP, or skill)'],
  ['/unlink', 'Unlink an installed connector by id'],
  ['/links', 'List installed connectors and verify checksums'],
  ['/diff', 'Review workspace file modifications and diffs'],
  ['/clear', 'Reset conversation and launch fresh session'],
  ['/new', 'Reset conversation and launch fresh session'],
  ['/undo', 'Rollback last file modifications from workspace ledger'],
  ['/status', 'Inspect system vitals, CPU, RAM, and disk storage'],
  ['/vitals', 'Inspect live hardware telemetry and battery status'],
  ['/alerts', 'Review proactive background daemon warnings and alerts'],
  ['/research', 'Launch deep research multi-source verification harness'],
  ['/tools', 'List all available OS and autonomous agent tools'],
  ['/image', 'Analyze screen or generate visual image assets'],
  ['/doctor', 'Run health check on Python, Git, and environment'],
  ['/context', 'View loaded workspace context and memory telemetry'],
  ['/cost', 'Display session token usage and estimated cost'],
  ['/compact', 'Compress conversation history to reclaim context window'],
  ['/theme', 'Toggle dark / light visual theme'],
  ['/hints', 'Toggle onboarding shortcut hints (auto / show / hide)'],
  ['/exit', 'Close Julius terminal session safely'],
];

export const MAX_SUGGESTIONS_VISIBLE = 8;

export function getFilteredCommands(query: string): [cmd: string, desc: string][] {
  if (!query || !query.startsWith('/') || query.includes(' ')) {
    return [];
  }
  const prefix = query.toLowerCase().trim();
  return COMMANDS.filter(([cmd]) => cmd.toLowerCase().startsWith(prefix));
}

export const CommandSuggestions: React.FC<CommandSuggestionsProps> = ({
  query,
  selectedIndex = 0,
  theme = DARK_THEME,
}) => {
  const matches = getFilteredCommands(query);

  if (matches.length === 0) {
    return null;
  }

  const brandGold = theme.brand_gold || theme.accent || '#c8b896';
  const safeSelected = ((selectedIndex % matches.length) + matches.length) % matches.length;
  let startIdx = 0;
  if (matches.length > MAX_SUGGESTIONS_VISIBLE) {
    startIdx =
      safeSelected < MAX_SUGGESTIONS_VISIBLE
        ? 0
        : Math.min(safeSelected - MAX_SUGGESTIONS_VISIBLE + 1, matches.length - MAX_SUGGESTIONS_VISIBLE);
  }
  const visibleMatches = matches.slice(startIdx, startIdx + MAX_SUGGESTIONS_VISIBLE);

  // Render completely borderless per user specification
  return (
    <Box
      flexDirection="column"
      paddingLeft={2}
      paddingRight={2}
      marginBottom={1}
    >
      {visibleMatches.map(([cmd, desc], relIdx) => {
        const actualIdx = startIdx + relIdx;
        const isSelected = actualIdx === safeSelected;
        return (
          <Box key={cmd} flexDirection="row">
            <Text color={isSelected ? brandGold : theme.text_dim}>
              {isSelected ? '› ' : '  '}
            </Text>
            <Text bold color={isSelected ? brandGold : '#9ca3af'}>
              {cmd}
            </Text>
            <Text color={theme.text_faint}> — {desc}</Text>
          </Box>
        );
      })}
    </Box>
  );
};
