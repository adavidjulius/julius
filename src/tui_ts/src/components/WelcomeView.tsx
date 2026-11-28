import React from 'react';
import { Box, Text } from 'ink';
import type { ThemeTokens } from '../types.js';
import { DARK_THEME } from '../theme/tokens.js';
import { CityscapeHeader, resolveDisplayCwd } from './CityscapeHeader.js';

export const JULIUS_BANNER = `\
╔═════╗ ╔╗   ╔╗ ╔╗      ╔═════╗ ╔╗   ╔╗ ╔═════╗
╚══╗  ║ ║║   ║║ ║║      ╚═╗ ╔═╝ ║║   ║║ ║ ╔═══╝
   ║  ║ ║║   ║║ ║║        ║ ║   ║║   ║║ ║ ╚═══╗
   ║  ║ ║║   ║║ ║║        ║ ║   ║║   ║║ ╚═══╗ ║
╔══╝  ║ ║╚═══╝║ ║╚════╗ ╔═╝ ╚═╗ ║╚═══╝║ ╔═══╝ ║
╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝`;

export interface WelcomeViewProps {
  scrolled?: boolean;
  showSubtitle?: boolean;
  theme?: ThemeTokens;
  columns?: number;
  rows?: number;
  activeModel?: string;
  appMode?: string;
  cwd?: string;
}

export const WelcomeView: React.FC<WelcomeViewProps> = ({
  theme = DARK_THEME,
  columns,
  activeModel,
  appMode,
  cwd,
}) => {
  return (
    <CityscapeHeader
      cwd={cwd}
      activeModel={activeModel}
      appMode={appMode}
      theme={theme}
      columns={columns}
    />
  );
};
