import React, { useState, useEffect } from 'react';
import { Box, Text } from 'ink';
import type { ThemeTokens } from '../types.js';
import { DARK_THEME } from '../theme/tokens.js';
import {
  CODER_LIFE_TOKEN_FRAMES,
  FRAME_INTERVAL_MS,
  type Token,
  type Line,
  type Frame,
} from './CoderLifeStory.js';

export type HeaderToken = Token;
export type HeaderLine = Line;
export type HeaderFrame = Frame;
export { CODER_LIFE_TOKEN_FRAMES, FRAME_INTERVAL_MS };

export interface CityscapeHeaderProps {
  cwd?: string;
  theme?: ThemeTokens;
  activeModel?: string;
  appMode?: string;
  columns?: number;
}

export const CITYSCAPE_FRAMES: Array<Array<{ text: string; color?: string; bold?: boolean }[]>> = [
  // Frame 0: Golden glow & center beacon pulse
  [
    // Line 0: Spire tips & beacon
    [
      { text: '            ' },
      { text: '|', color: '#ef4444', bold: true },
      { text: '                  ' },
      { text: '/|\\', color: '#f59e0b', bold: true },
      { text: '                  ' },
      { text: '|', color: '#ef4444', bold: true },
    ],
    // Line 1: Art-deco arches & crowns
    [
      { text: '          ' },
      { text: '.-|-.-.', color: '#38bdf8' },
      { text: '             ' },
      { text: '/_|_\\', color: '#38bdf8', bold: true },
      { text: '               ' },
      { text: '.-|-.-.', color: '#38bdf8' },
    ],
    // Line 2: Upper towers
    [
      { text: '     ' },
      { text: '.---/  |  \\---.', color: '#64748b' },
      { text: '      ' },
      { text: '.--|  |  |--.', color: '#64748b' },
      { text: '       ' },
      { text: '.---/  |  \\---.', color: '#64748b' },
    ],
    // Line 3: Mid-towers with twinkling windows
    [
      { text: '    | ' },
      { text: '·', color: '#64748b' },
      { text: ' | ' },
      { text: '[▪]', color: '#f59e0b', bold: true },
      { text: ' | ' },
      { text: '·', color: '#64748b' },
      { text: ' | ' },
      { text: '▫', color: '#38bdf8' },
      { text: ' |  | ' },
      { text: '▪', color: '#fbbf24', bold: true },
      { text: ' | ' },
      { text: '[▫]', color: '#38bdf8', bold: true },
      { text: ' | ' },
      { text: '·', color: '#64748b' },
      { text: ' | ' },
      { text: '▫', color: '#38bdf8' },
      { text: ' | | ' },
      { text: '·', color: '#64748b' },
      { text: ' | ' },
      { text: '[▪]', color: '#f59e0b', bold: true },
      { text: ' | ' },
      { text: '·', color: '#64748b' },
      { text: ' | ' },
      { text: '▫', color: '#38bdf8' },
      { text: ' |' },
    ],
    // Line 4: Lower skyline silhouette & waterfront base
    [
      { text: '  _|_|_·|__·__|·|_|·|_|__|_·_|_·' },
      { text: '▪', color: '#f59e0b' },
      { text: '_·|_·_|_|_·_|_|_·|__·__|·|_|·|_|_' },
    ],
  ],

  // Frame 1: Alternating window constellation & dimmed beacon
  [
    // Line 0
    [
      { text: '            ' },
      { text: '·', color: '#991b1b' },
      { text: '                  ' },
      { text: '/|\\', color: '#fbbf24', bold: true },
      { text: '                  ' },
      { text: '·', color: '#991b1b' },
    ],
    // Line 1
    [
      { text: '          ' },
      { text: '.-|-.-.', color: '#38bdf8' },
      { text: '             ' },
      { text: '/_|_\\', color: '#38bdf8', bold: true },
      { text: '               ' },
      { text: '.-|-.-.', color: '#38bdf8' },
    ],
    // Line 2
    [
      { text: '     ' },
      { text: '.---/  |  \\---.', color: '#64748b' },
      { text: '      ' },
      { text: '.--|  |  |--.', color: '#64748b' },
      { text: '       ' },
      { text: '.---/  |  \\---.', color: '#64748b' },
    ],
    // Line 3
    [
      { text: '    | ' },
      { text: '▪', color: '#f59e0b', bold: true },
      { text: ' | ' },
      { text: '[▫]', color: '#38bdf8' },
      { text: ' | ' },
      { text: '▫', color: '#38bdf8' },
      { text: ' | ' },
      { text: '·', color: '#64748b' },
      { text: ' |  | ' },
      { text: '·', color: '#64748b' },
      { text: ' | ' },
      { text: '[▪]', color: '#f59e0b', bold: true },
      { text: ' | ' },
      { text: '▫', color: '#38bdf8' },
      { text: ' | ' },
      { text: '·', color: '#64748b' },
      { text: ' | | ' },
      { text: '▪', color: '#f59e0b', bold: true },
      { text: ' | ' },
      { text: '[▫]', color: '#38bdf8' },
      { text: ' | ' },
      { text: '▫', color: '#38bdf8' },
      { text: ' | ' },
      { text: '·', color: '#64748b' },
      { text: ' |' },
    ],
    // Line 4
    [
      { text: '  _|_|_·|__·__|·|_|·|_|__|_·_|_·' },
      { text: '▫', color: '#38bdf8' },
      { text: '_·|_·_|_|_·_|_|_·|__·__|·|_|·|_|_' },
    ],
  ],

  // Frame 2: Cyan reflections & sparkling windows
  [
    // Line 0
    [
      { text: '            ' },
      { text: '|', color: '#ef4444', bold: true },
      { text: '                  ' },
      { text: '/|\\', color: '#38bdf8', bold: true },
      { text: '                  ' },
      { text: '|', color: '#ef4444', bold: true },
    ],
    // Line 1
    [
      { text: '          ' },
      { text: '.-|-.-.', color: '#38bdf8' },
      { text: '             ' },
      { text: '/_|_\\', color: '#38bdf8', bold: true },
      { text: '               ' },
      { text: '.-|-.-.', color: '#38bdf8' },
    ],
    // Line 2
    [
      { text: '     ' },
      { text: '.---/  |  \\---.', color: '#64748b' },
      { text: '      ' },
      { text: '.--|  |  |--.', color: '#64748b' },
      { text: '       ' },
      { text: '.---/  |  \\---.', color: '#64748b' },
    ],
    // Line 3
    [
      { text: '    | ' },
      { text: '▫', color: '#38bdf8' },
      { text: ' | ' },
      { text: '[▪]', color: '#fbbf24', bold: true },
      { text: ' | ' },
      { text: '·', color: '#64748b' },
      { text: ' | ' },
      { text: '▪', color: '#f59e0b', bold: true },
      { text: ' |  | ' },
      { text: '▫', color: '#38bdf8' },
      { text: ' | ' },
      { text: '[▪]', color: '#fbbf24', bold: true },
      { text: ' | ' },
      { text: '·', color: '#64748b' },
      { text: ' | ' },
      { text: '▪', color: '#f59e0b', bold: true },
      { text: ' | | ' },
      { text: '▫', color: '#38bdf8' },
      { text: ' | ' },
      { text: '[▪]', color: '#fbbf24', bold: true },
      { text: ' | ' },
      { text: '·', color: '#64748b' },
      { text: ' | ' },
      { text: '▪', color: '#f59e0b', bold: true },
      { text: ' |' },
    ],
    // Line 4
    [
      { text: '  _|_|_·|__·__|·|_|·|_|__|_·_|_·' },
      { text: '▪', color: '#fbbf24' },
      { text: '_·|_·_|_|_·_|_|_·|__·__|·|_|·|_|_' },
    ],
  ],

  // Frame 3: Night shimmer & soft beacon
  [
    // Line 0
    [
      { text: '            ' },
      { text: '·', color: '#ef4444' },
      { text: '                  ' },
      { text: '/|\\', color: '#f59e0b' },
      { text: '                  ' },
      { text: '·', color: '#ef4444' },
    ],
    // Line 1
    [
      { text: '          ' },
      { text: '.-|-.-.', color: '#38bdf8' },
      { text: '             ' },
      { text: '/_|_\\', color: '#38bdf8', bold: true },
      { text: '               ' },
      { text: '.-|-.-.', color: '#38bdf8' },
    ],
    // Line 2
    [
      { text: '     ' },
      { text: '.---/  |  \\---.', color: '#64748b' },
      { text: '      ' },
      { text: '.--|  |  |--.', color: '#64748b' },
      { text: '       ' },
      { text: '.---/  |  \\---.', color: '#64748b' },
    ],
    // Line 3
    [
      { text: '    | ' },
      { text: '·', color: '#64748b' },
      { text: ' | ' },
      { text: '[▫]', color: '#38bdf8', bold: true },
      { text: ' | ' },
      { text: '▪', color: '#f59e0b', bold: true },
      { text: ' | ' },
      { text: '·', color: '#64748b' },
      { text: ' |  | ' },
      { text: '▪', color: '#f59e0b', bold: true },
      { text: ' | ' },
      { text: '[▫]', color: '#38bdf8', bold: true },
      { text: ' | ' },
      { text: '·', color: '#64748b' },
      { text: ' | ' },
      { text: '▫', color: '#38bdf8' },
      { text: ' | | ' },
      { text: '·', color: '#64748b' },
      { text: ' | ' },
      { text: '[▫]', color: '#38bdf8', bold: true },
      { text: ' | ' },
      { text: '▪', color: '#f59e0b', bold: true },
      { text: ' | ' },
      { text: '·', color: '#64748b' },
      { text: ' |' },
    ],
    // Line 4
    [
      { text: '  _|_|_·|__·__|·|_|·|_|__|_·_|_·' },
      { text: '▫', color: '#38bdf8' },
      { text: '_·|_·_|_|_·_|_|_·|__·__|·|_|·|_|_' },
    ],
  ],
];

export function resolveDisplayCwd(rawCwd?: string): string {
  const target = rawCwd || (typeof process !== "undefined" ? process.cwd() : ".");
  const home = typeof process !== "undefined" && process.env.HOME ? process.env.HOME : "";
  // If target is literally the home directory, return the full path (e.g. /home/user or /Users/username)
  // so it is immediately clear and never appears as a bare, easily-overlooked tilde '~'
  if (home && target === home) {
    return target;
  }
  if (home && target.startsWith(home)) {
    return "~" + target.slice(home.length);
  }
  return target;
}

export const CityscapeHeader: React.FC<CityscapeHeaderProps> = ({
  cwd,
  theme = DARK_THEME,
  activeModel = "Nemotron 3 Ultra 550B",
  appMode,
  columns,
}) => {
  const [frameIndex, setFrameIndex] = useState(0);

  useEffect(() => {
    const timer = setInterval(() => {
      setFrameIndex((prev) => (prev + 1) % CODER_LIFE_TOKEN_FRAMES.length);
    }, FRAME_INTERVAL_MS);
    return () => clearInterval(timer);
  }, []);

  const displayCwd = resolveDisplayCwd(cwd);
  const currentFrame = CODER_LIFE_TOKEN_FRAMES[frameIndex] || CODER_LIFE_TOKEN_FRAMES[0]!;

  return (
    <Box flexDirection="row" alignItems="flex-start" paddingLeft={1} paddingTop={1} paddingBottom={0} flexShrink={0}>
      {/* Top-left Coder Life Animated Scene seamlessly blended into terminal background */}
      <Box flexDirection="column" marginRight={3} flexShrink={0}>
        {currentFrame.map((lineTokens, lIdx) => (
          <Box key={lIdx} flexDirection="row">
            {lineTokens.map((token: any, tIdx) => (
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
        ))}
      </Box>

      {/* Session Metadata on the right: prominently styled and aligned with desk baseline */}
      <Box flexDirection="column" paddingTop={3}>
        {/* Prominent 2-line eye-catching stylized Julius Wordmark in official Brand Electric Green */}
        <Box flexDirection="row">
          <Text bold color={theme.brand_electric_green || "#7ed321"}>
            {"  ▄ █  █ █   █ █ █ ▄▄▄"}
          </Text>
        </Box>
        <Box flexDirection="row" alignItems="flex-start">
          <Text bold color={theme.brand_electric_green || "#7ed321"}>
            {"▄▄█ █▄▄█ █▄▄ █ █▄█ ▄▄█"}
          </Text>
        </Box>

        {/* Real Directory Path (never just an overlooked bare tilde) */}
        <Box flexDirection="row" marginTop={1}>
          <Text color={theme.text_dim || "#94a3b8"}>
            {displayCwd}
          </Text>
        </Box>

        {/* Model info sitting cleanly aligned above the desk baseline */}
        <Box flexDirection="row">
          <Text color={theme.text_dim || "#64748b"}>
            {activeModel}
          </Text>
        </Box>
      </Box>
    </Box>
  );
};
