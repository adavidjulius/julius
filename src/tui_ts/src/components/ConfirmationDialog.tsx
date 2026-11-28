import React from 'react';
import { Box, Text } from 'ink';
import type { ThemeTokens } from '../types.js';
import { DARK_THEME } from '../theme/tokens.js';

export interface ConfirmationDialogProps {
  actionName: string;
  args?: Record<string, unknown>;
  isDiffExpanded?: boolean;
  onToggleDiff?: () => void;
  theme?: ThemeTokens;
  columns?: number;
}

/**
 * Minimal, clean inline confirmation prompt positioned directly above Composer.
 * Text-only, zero heavy popup boxes or borders, with color-coded [Y] / [A] / [N] choices.
 */
export const ConfirmationDialog: React.FC<ConfirmationDialogProps> = ({
  actionName,
  args = {},
  isDiffExpanded = false,
  theme = DARK_THEME,
}) => {
  const brandGold = theme.brand_gold || theme.accent || '#c8b896';
  const isFileOp = Boolean(
    args.is_file_op ||
    ['write_file', 'edit_file', 'multi_edit', 'delete_file', 'patch', 'write', 'edit'].includes(actionName)
  );
  const isCommand = Boolean(
    args.is_command ||
    ['run_bash', 'bash', 'execute_command', 'shell', 'terminal'].includes(actionName)
  );

  const filePath = (args.file_path || args.path || args.file || '') as string;
  const command = (args.command || args.cmd || '') as string;
  const hasDiffPreview = Boolean(args.diff || isFileOp);

  let targetDesc = actionName;
  if (isCommand && command) {
    targetDesc = command.length > 40 ? command.slice(0, 37) + '...' : command;
  } else if (isFileOp && filePath) {
    targetDesc = filePath.split('/').pop() || filePath;
  }

  const isOutside = Boolean(args._outside_workspace);

  return (
    <Box
      flexDirection="row"
      alignItems="center"
      flexWrap="wrap"
      paddingLeft={1}
      paddingRight={1}
      marginTop={0}
      marginBottom={0}
    >
      <Text color={theme.text_faint}>Permission Request · Confirm {actionName}: </Text>
      <Text bold color={brandGold}>{targetDesc} </Text>
      {isOutside && (
        <Text bold color={theme.error || '#f87171'}>[Outside Workspace] </Text>
      )}
      <Text bold color={theme.success || '#4ade80'}>[Y] Allow once</Text>
      <Text color={theme.text_faint}>  </Text>
      <Text bold color="#facc15">[A] Always allow</Text>
      <Text color={theme.text_faint}>  </Text>
      <Text bold color={theme.error || '#f87171'}>[N] Deny</Text>
      {hasDiffPreview && (
        <>
          <Text color={theme.text_faint}>  </Text>
          <Text bold color={brandGold}>
            [D] {isDiffExpanded ? 'Collapse diff' : 'Expand diff'}
          </Text>
        </>
      )}
    </Box>
  );
};
