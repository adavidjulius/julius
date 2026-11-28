import React, { useState } from 'react';
import { Box, Text, useInput, useStdin } from 'ink';
import type { ThemeTokens, ModelOption, ReasoningEffort } from '../../types.js';
import { DARK_THEME } from '../../theme/tokens.js';

export interface ModelPickerModalProps {
  models: ModelOption[];
  activeModel: string;
  activeEffort?: ReasoningEffort;
  onSelect: (modelId: string, effort?: ReasoningEffort) => void;
  onClose: () => void;
  theme?: ThemeTokens;
  columns?: number;
  rows?: number;
}

const EFFORT_LEVELS: ReasoningEffort[] = ['low', 'medium', 'high', 'xhigh', 'max'];

export const ModelPickerModal: React.FC<ModelPickerModalProps> = ({
  models,
  activeModel,
  activeEffort = 'medium',
  onSelect,
  onClose,
  theme = DARK_THEME,
  columns,
  rows,
}) => {
  const { isRawModeSupported } = useStdin();
  const isModelMatch = (optionId: string, activeId: string): boolean => {
    if (!optionId || !activeId) return false;
    if (optionId === activeId) return true;
    if (optionId.endsWith(`/${activeId}`) || activeId.endsWith(`/${optionId}`)) return true;
    return false;
  };
  const activeIdx = models.findIndex(
    (m) => isModelMatch(m.id, activeModel) ||
      (activeModel === 'nvidia' && m.id === 'moonshotai/kimi-k3.1-pro') ||
      (m.id === 'nvidia' && activeModel === 'moonshotai/kimi-k3.1-pro') ||
      (activeModel === 'nvidia' && m.id === 'nvidia/nemotron-3-ultra-550b-a55b') ||
      (m.id === 'nvidia' && activeModel === 'nvidia/nemotron-3-ultra-550b-a55b')
  );
  const [selectedIndex, setSelectedIndex] = useState(activeIdx >= 0 ? activeIdx : 0);
  const [selectedEffort, setSelectedEffort] = useState<ReasoningEffort>(activeEffort);
  const [activeTab, setActiveTab] = useState<'model' | 'effort'>('model');

  useInput((input, key) => {
    if (key.escape) {
      onClose();
      return;
    }

    if (key.tab) {
      setActiveTab((prev) => (prev === 'model' ? 'effort' : 'model'));
      return;
    }

    if (key.return) {
      const selected = models[selectedIndex];
      if (selected) {
        onSelect(selected.id, selectedEffort);
      }
      return;
    }

    if (activeTab === 'model') {
      const downMatches = input ? input.match(/\x1b\[B|j/g) : null;
      const upMatches = input ? input.match(/\x1b\[A|k/g) : null;
      const downCount = (downMatches ? downMatches.length : 0) || (key.downArrow ? 1 : 0);
      const upCount = (upMatches ? upMatches.length : 0) || (key.upArrow ? 1 : 0);

      if (downCount > 0 && models.length > 0) {
        setSelectedIndex((prev) => (prev + downCount) % models.length);
        return;
      }

      if (upCount > 0 && models.length > 0) {
        setSelectedIndex((prev) => {
          const next = (prev - upCount) % models.length;
          return next < 0 ? next + models.length : next;
        });
        return;
      }

      const num = parseInt(input, 10);
      if (!isNaN(num) && num >= 1 && num <= models.length) {
        const selected = models[num - 1];
        if (selected) {
          onSelect(selected.id, selectedEffort);
        }
        return;
      }
    } else {
      // Effort tab navigation
      if (key.downArrow || key.rightArrow) {
        const idx = EFFORT_LEVELS.indexOf(selectedEffort);
        setSelectedEffort(EFFORT_LEVELS[(idx + 1) % EFFORT_LEVELS.length] || 'medium');
        return;
      }
      if (key.upArrow || key.leftArrow) {
        const idx = EFFORT_LEVELS.indexOf(selectedEffort);
        const next = (idx - 1 + EFFORT_LEVELS.length) % EFFORT_LEVELS.length;
        setSelectedEffort(EFFORT_LEVELS[next] || 'medium');
        return;
      }
    }
  }, { isActive: Boolean(isRawModeSupported) });

  const activeGold = theme.brand_gold || theme.accent || '#c8b896';
  const termCols = columns || (typeof process !== 'undefined' && process.stdout?.columns ? process.stdout.columns : 80);
  const cardWidth = Math.min(74, Math.max(36, termCols - 4));
  // Unselected text in grey, selected in brand gold
  const greyText = '#9ca3af';

  return (
    <Box
      flexDirection="column"
      width={cardWidth}
      borderStyle="round"
      borderColor={theme.border_idle || '#3e3e42'}
      paddingLeft={termCols < 60 ? 1 : 2}
      paddingRight={termCols < 60 ? 1 : 2}
      marginTop={0}
      marginBottom={1}
      alignSelf="center"
    >
      <Box marginBottom={1} justifyContent="space-between">
        <Text bold color={activeGold}>
          Select Reasoning Model ({models.length})
        </Text>
        <Text color={greyText}>
          Tab: <Text bold color={activeTab === 'model' ? activeGold : greyText}>[1] Model</Text> · <Text bold color={activeTab === 'effort' ? activeGold : greyText}>[2] Effort</Text>
        </Text>
      </Box>

      {activeTab === 'model' ? (() => {
        const termRows = rows || (typeof process !== 'undefined' && process.stdout?.rows ? process.stdout.rows : 30);
        const maxVisible = Math.max(6, Math.min(models.length, termRows - 17));
        let startIdx = 0;
        if (models.length > maxVisible) {
          startIdx = Math.max(0, Math.min(selectedIndex - Math.floor(maxVisible / 2), models.length - maxVisible));
        }
        const endIdx = Math.min(models.length, startIdx + maxVisible);
        const visibleModels = models.slice(startIdx, endIdx);

        return (
          <Box flexDirection="column" marginBottom={1}>
            {startIdx > 0 && (
              <Text color={theme.text_faint}>  ↑ {startIdx} more above</Text>
            )}
            {visibleModels.map((m, relIdx) => {
              const idx = startIdx + relIdx;
              const isHighlighted = idx === selectedIndex;
              const isActive = isModelMatch(m.id, activeModel);
              const cleanName = (m.name || m.id || '')
                .replace(/\s*\((?:Coding Flagship|Writing & Speech)\)/g, '')
                .trim();

              return (
                <Box key={m.id}>
                  <Text color={isHighlighted ? activeGold : greyText} bold={isHighlighted}>
                    {isHighlighted ? '› ' : '  '}{idx + 1}. {cleanName || m.name}
                  </Text>
                  {m.source === 'connector' && (
                    <Text color={m.location === 'local' ? theme.brand_electric_green : (theme.brand_slate_badge || '#64748b')}>
                      {' '}[Linked · {m.location === 'local' ? 'Local' : 'Remote'}]
                    </Text>
                  )}
                  {isActive && (
                    <Text color={activeGold} bold>
                      {' '}(active)
                    </Text>
                  )}
                </Box>
              );
            })}
            {endIdx < models.length && (
              <Text color={theme.text_faint}>  ↓ {models.length - endIdx} more below</Text>
            )}
          </Box>
        );
      })() : (
        <Box flexDirection="column" marginBottom={1}>
          <Box marginBottom={0}>
            <Text color={theme.text_faint}>Reasoning effort for subagents and complex tasks:</Text>
          </Box>
          {EFFORT_LEVELS.map((eff) => {
            const isSelected = eff === selectedEffort;
            return (
              <Box key={eff}>
                <Text color={isSelected ? activeGold : greyText} bold={isSelected}>
                  {isSelected ? '› ' : '  '}{eff.toUpperCase()}
                </Text>
                {eff === activeEffort && (
                  <Text color={theme.text_faint}> (current default)</Text>
                )}
              </Box>
            );
          })}
        </Box>
      )}

      <Box>
        <Text color={theme.text_faint}>
          [Tab] Switch Tab · [Up/Down] Navigate · [Enter] Confirm · [Esc] Cancel
        </Text>
      </Box>
    </Box>
  );
};
