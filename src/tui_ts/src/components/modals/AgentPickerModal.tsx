import React, { useState } from 'react';
import { Box, Text, useInput, useStdin } from 'ink';
import type { ThemeTokens } from '../../types.js';
import { DARK_THEME } from '../../theme/tokens.js';
import { AgentBridge } from '../../bridge/AgentBridge.js';

export type AgentMode = 'build' | 'plan';

export interface AgentPickerModalProps {
  activeMode?: AgentMode;
  onSelect?: (mode: AgentMode) => void;
  onClose: () => void;
  theme?: ThemeTokens;
  columns?: number;
  rows?: number;
}

interface AgentOption {
  id: AgentMode;
  name: string;
  tag: string;
  description: string;
}

const AGENTS: AgentOption[] = [
  {
    id: 'build',
    name: 'Build Agent',
    tag: 'DEFAULT',
    description: 'Full autonomous execution copilot. Writes code, runs commands, builds & tests.',
  },
  {
    id: 'plan',
    name: 'Plan Agent',
    tag: 'READ-ONLY',
    description: 'Architectural planning specialist. Explores codebase; writes strictly to .julius/plans/.',
  },
];

export const AgentPickerModal: React.FC<AgentPickerModalProps> = ({
  activeMode = 'build',
  onSelect,
  onClose,
  theme = DARK_THEME,
  columns,
  rows,
}) => {
  const { isRawModeSupported } = useStdin();
  const initialIndex = AGENTS.findIndex((a) => a.id === activeMode);
  const [selectedIndex, setSelectedIndex] = useState(initialIndex >= 0 ? initialIndex : 0);

  const handleSelect = (mode: AgentMode) => {
    AgentBridge.sendIpcMessage({ type: 'switch_mode', mode });
    if (onSelect) {
      onSelect(mode);
    }
    onClose();
  };

  useInput(
    (input, key) => {
      if (key.escape) {
        onClose();
        return;
      }

      if (key.return) {
        const current = AGENTS[selectedIndex];
        if (current) {
          handleSelect(current.id);
        }
        return;
      }

      if (key.downArrow || input === 'j' || input === '\x1b[B') {
        setSelectedIndex((prev) => (prev + 1) % AGENTS.length);
        return;
      }

      if (key.upArrow || input === 'k' || input === '\x1b[A') {
        setSelectedIndex((prev) => (prev - 1 + AGENTS.length) % AGENTS.length);
        return;
      }

      if (input === '1') {
        handleSelect('build');
        return;
      }

      if (input === '2') {
        handleSelect('plan');
        return;
      }
    },
    { isActive: Boolean(isRawModeSupported) }
  );

  const activeColor = theme.brand_gold || theme.accent || '#c8b896';
  const modalWidth = Math.min(68, (columns || 80) - 4);

  return (
    <Box
      flexDirection="column"
      borderStyle="round"
      borderColor={activeColor}
      paddingX={1}
      paddingY={1}
      width={modalWidth}
    >
      <Box justifyContent="space-between" marginBottom={1}>
        <Text bold color={theme.text}>
          Switch Agent Persona
        </Text>
        <Text color={theme.text_dim}>[Esc to exit]</Text>
      </Box>

      {AGENTS.map((agent, index) => {
        const isSelected = index === selectedIndex;
        const isActive = agent.id === activeMode;

        return (
          <Box
            key={agent.id}
            flexDirection="column"
            paddingX={1}
            marginBottom={index < AGENTS.length - 1 ? 1 : 0}
          >
            <Box>
              <Text color={isSelected ? activeColor : theme.text_dim} bold>
                {isSelected ? '› ' : '  '}
                {`[${index + 1}] ${agent.name}`}
              </Text>
              <Text> </Text>
              <Text color={agent.id === 'plan' ? theme.accent : theme.success} bold>
                ({agent.tag})
              </Text>
              {isActive && (
                <>
                  <Text> </Text>
                  <Text color={theme.text_dim}>[Active]</Text>
                </>
              )}
            </Box>
            <Box marginLeft={4}>
              <Text color={isSelected ? theme.text : theme.text_dim}>
                {agent.description}
              </Text>
            </Box>
          </Box>
        );
      })}

      <Box marginTop={1} borderStyle="single" borderColor={theme.border_idle} paddingX={1} justifyContent="space-between">
        <Text color={theme.text_dim}>↑/↓ or 1-2 to select</Text>
        <Text color={theme.text_dim}>Enter to confirm</Text>
      </Box>
    </Box>
  );
};
