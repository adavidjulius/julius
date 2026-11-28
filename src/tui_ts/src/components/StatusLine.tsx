import React, { useState, useEffect } from 'react';
import { Box, Text } from 'ink';
import type { ThemeTokens, ContextGaugeData, ReasoningEffort, PermissionModeType, AppMode } from '../types.js';
import { DARK_THEME } from '../theme/tokens.js';
import { formatActionDuration } from './modals/ActiveActionModal.js';

export interface StatusLineProps {
  modelName?: string;
  hintText?: string;
  runningText?: string;
  isDimmed?: boolean;
  showHints?: boolean;
  theme?: ThemeTokens;
  contextGauge?: ContextGaugeData;
  effortLevel?: ReasoningEffort;
  permissionMode?: PermissionModeType;
  appMode?: AppMode;
  columns?: number;
}

const MODE_DISPLAY: Record<AppMode, { label: string; color: string; badge: string }> = {
  auto: { label: 'Auto', color: '#569cd6', badge: '[Auto]' },
  plan: { label: 'Plan', color: '#c586c0', badge: '[Plan]' },
  edit: { label: 'Edit', color: '#4ec9b0', badge: '[Edit]' },
  accept: { label: 'Accept', color: '#ef4444', badge: '[Accept: Full Access]' },
  manual: { label: 'Manual', color: '#ce9178', badge: '[Manual: Confirm]' },
};

const SPINNER_FRAMES = ['⠋', '⠙', '⠹', '⠸', '⠼', '⠴', '⠦', '⠧', '⠇', '⠏'];

function formatTokenCount(num: number): string {
  if (num < 1000) return `${num}`;
  if (num < 10000) return `${(num / 1000).toFixed(1)}K`;
  if (num < 1000000) return `${Math.round(num / 1000)}K`;
  if (num < 10000000) return `${(num / 1000000).toFixed(1)}M`;
  return `${Math.round(num / 1000000)}M`;
}

export const StatusLine: React.FC<StatusLineProps> = ({
  modelName = '',
  hintText = '? for help',
  runningText = '',
  isDimmed = false,
  showHints = true,
  theme = DARK_THEME,
  contextGauge,
  effortLevel,
  permissionMode,
  appMode,
  columns,
}) => {
  const [spinnerIndex, setSpinnerIndex] = useState(0);
  const [startTime, setStartTime] = useState<number | null>(null);
  const [elapsedSeconds, setElapsedSeconds] = useState(0);

  const isLoading = Boolean(runningText && runningText.trim());

  useEffect(() => {
    if (isLoading) {
      const now = Date.now();
      setStartTime(now);
      const timer = setInterval(() => {
        setSpinnerIndex((prev) => (prev + 1) % SPINNER_FRAMES.length);
        setElapsedSeconds(Math.max(0, (Date.now() - now) / 1000));
      }, 100);
      return () => clearInterval(timer);
    } else {
      setStartTime(null);
      setElapsedSeconds(0);
    }
  }, [isLoading, runningText]);

  if (isDimmed && !isLoading) {
    return <Box height={1} />;
  }

  const frame = SPINNER_FRAMES[spinnerIndex];
  const elapsedStr = elapsedSeconds >= 0.5 ? ` (${formatActionDuration(elapsedSeconds)})` : '';
  const activeGold = theme.brand_gold || theme.accent || '#c8b896';
  const termCols = columns || (typeof process !== 'undefined' && process.stdout?.columns ? process.stdout.columns : 80);
  const maxLineChars = Math.max(20, termCols - 2);

  // Render context gauge bar: [====----]
  let gaugeText = '';
  if (contextGauge && contextGauge.max_tokens > 0) {
    const totalBars = 8;
    const filledBars = Math.min(totalBars, Math.round((contextGauge.current_tokens / contextGauge.max_tokens) * totalBars));
    const emptyBars = Math.max(0, totalBars - filledBars);
    const barStr = '='.repeat(filledBars) + '-'.repeat(emptyBars);
    const currStr = formatTokenCount(contextGauge.current_tokens);
    const maxStr = formatTokenCount(contextGauge.max_tokens);
    gaugeText = `[${barStr}] ${currStr}/${maxStr}`;
  }

  // Calculate left plain length for action text bounding
  const modeInfo = appMode ? MODE_DISPLAY[appMode] : undefined;
  const modeBadge = modeInfo ? modeInfo.badge : '';
  const fullShiftTabLabel = showHints
    ? (hintText || effortLevel || gaugeText ? 'Shift+Tab to switch modes · ' : 'Shift+Tab to switch modes')
    : '';
  const compactShiftTabLabel = showHints
    ? (hintText || effortLevel || gaugeText ? 'Shift+Tab · ' : 'Shift+Tab')
    : '';
  const hint = hintText || '';
  const buildLeftLen = (shiftLabel: string) =>
    (modelName ? `${modelName} ` : '').length +
    (modeInfo ? `${modeBadge} ${shiftLabel}`.length : 0) +
    (effortLevel ? `· ${effortLevel} `.length : 0) +
    (permissionMode && !modeInfo ? `· ${permissionMode} `.length : 0) +
    (gaugeText ? `· ${gaugeText}${hint ? ' ' : ''}`.length : 0) +
    hint.length;

  let effectiveShiftTabLabel = fullShiftTabLabel;
  if (modeInfo && showHints && buildLeftLen(fullShiftTabLabel) > maxLineChars) {
    effectiveShiftTabLabel =
      buildLeftLen(compactShiftTabLabel) <= maxLineChars ? compactShiftTabLabel : '';
  }
  const shiftTabDisplay = effectiveShiftTabLabel
    ? effectiveShiftTabLabel.replace(/ · $/, '')
    : '';
  const shiftTabSep = effectiveShiftTabLabel.endsWith(' · ')
    ? (hintText && !effortLevel && !gaugeText ? ' · ' : ' ')
    : '';
  const leftLen = buildLeftLen(effectiveShiftTabLabel);

  const reservedRight = 2 + elapsedStr.length;
  const availableForRunning = Math.max(8, maxLineChars - leftLen - reservedRight - 4);
  const safeRunningText =
    runningText.length > availableForRunning
      ? runningText.slice(0, Math.max(4, availableForRunning - 1)) + '…'
      : runningText;

  return (
    <Box height={1} width="100%" flexDirection="row" justifyContent="space-between" overflow="hidden" paddingLeft={1} paddingRight={1}>
      {/* Bottom-left: Model, mode, effort, and token context gauge */}
      <Box flexDirection="row" flexShrink={1}>
        <Text color={theme.text_faint} wrap="truncate">
          {modelName ? <Text color={activeGold} bold>{modelName} </Text> : null}
          {modeInfo ? (
            <Text>
              <Text color={modeInfo.color} bold>{modeInfo.badge} </Text>
              {shiftTabDisplay ? (
                <Text color={theme.text_dim}>
                  {shiftTabDisplay}{shiftTabSep}
                </Text>
              ) : null}
            </Text>
          ) : null}
          {effortLevel ? <Text color={theme.text_dim}>· {effortLevel} </Text> : null}
          {permissionMode && !modeInfo ? <Text color={theme.text_dim}>· {permissionMode} </Text> : null}
          {gaugeText ? <Text color={theme.text_faint}>· {gaugeText}{hintText ? ' ' : ''}</Text> : null}
          {hintText && !modeInfo ? <Text color={theme.text_faint}>{hintText}</Text> : null}
          {modeInfo && hintText ? <Text color={theme.text_faint}>{hintText}</Text> : null}
        </Text>
      </Box>

      {/* Bottom-right: Loading action spinner when active */}
      {isLoading && (
        <Box flexDirection="row" flexShrink={1}>
          <Text wrap="truncate">
            <Text color={theme.accent}>{frame}</Text> <Text color={theme.text}>{safeRunningText}</Text>
            <Text color={theme.text_dim}>{elapsedStr}</Text>
          </Text>
        </Box>
      )}
    </Box>
  );
};
