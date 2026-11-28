import React from 'react';
import { Box, Text } from 'ink';
import type { ThemeTokens } from '../types.js';
import { DARK_THEME } from '../theme/tokens.js';

export interface ToastNotificationProps {
  message: string | null;
  theme?: ThemeTokens;
}

/**
 * ToastNotification: Renders mode-switch and transient notifications
 * as clean, simple, plain status text directly above the input box (no borders or emojis).
 */
export const ToastNotification: React.FC<ToastNotificationProps> = ({
  message,
  theme = DARK_THEME,
}) => {
  if (!message) return null;

  const brandGold = theme.brand_gold || theme.accent || '#c8b896';

  return (
    <Box
      width="100%"
      justifyContent="center"
      alignItems="center"
      marginTop={0}
      marginBottom={1}
    >
      <Text color={brandGold}>{message}</Text>
    </Box>
  );
};
