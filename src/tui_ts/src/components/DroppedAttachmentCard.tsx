import React from 'react';
import { Box, Text } from 'ink';
import type { AttachmentItem, ThemeTokens } from '../types.js';
import { DARK_THEME } from '../theme/tokens.js';
import { getAttachmentCommonName } from '../utils/fileDetector.js';

export interface DroppedAttachmentCardProps {
  attachments: AttachmentItem[];
  onRemove?: (index: number) => void;
  theme?: ThemeTokens;
  columns?: number;
}

/**
 * Minimalist plain-text attachment tags rendered directly above the input box.
 * Examples: <Image (WEBP)> or <PDF Document> with clean short common names.
 */
export const DroppedAttachmentCard: React.FC<DroppedAttachmentCardProps> = ({
  attachments,
  theme = DARK_THEME,
}) => {
  if (!attachments || attachments.length === 0) return null;

  return (
    <Box
      flexDirection="row"
      alignItems="center"
      flexWrap="wrap"
      paddingLeft={1}
      paddingRight={1}
      marginBottom={0}
    >
      {attachments.map((item, idx) => {
        const isFolder = item.type === 'directory';
        const displayName = item.commonName || getAttachmentCommonName(item);
        const tag = isFolder ? `[${displayName}]` : `<${displayName}>`;
        return (
          <Box key={item.id || idx} marginRight={1}>
            <Text color={isFolder ? '#38bdf8' : '#fbbf24'} bold>
              {tag}
            </Text>
            {item.sizeFormatted && (
              <Text color={theme.text_faint}> ({item.sizeFormatted})</Text>
            )}
          </Box>
        );
      })}
      <Text color={theme.text_faint}>[Esc to remove]</Text>
    </Box>
  );
};
