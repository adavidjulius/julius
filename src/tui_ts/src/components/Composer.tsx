import React, { useState } from 'react';
import { Box, Text, useInput, useStdin } from 'ink';
import type { ThemeTokens, AttachmentItem } from '../types.js';
import { DARK_THEME } from '../theme/tokens.js';
import { COMMANDS, getFilteredCommands } from './CommandSuggestions.js';
import { readFromClipboard } from '../utils/clipboard.js';
import { loadInputHistory, appendInputHistory } from '../utils/inputHistory.js';
import { extractDroppedPaths, getAttachmentDetails } from '../utils/fileDetector.js';

export interface ComposerProps {
  onSubmit: (prompt: string, attachments?: AttachmentItem[]) => void;
  onChange?: (text: string) => void;
  onTyping?: () => void;
  onScroll?: (delta: number) => void;
  placeholder?: string;
  isFocused?: boolean;
  isWorking?: boolean;
  contextTokens?: number;
  turnOutputTokens?: number;
  tokenCount?: number;
  uploadTokens?: number;
  downloadTokens?: number;
  isTokenEstimated?: boolean;
  selectedCommandIndex?: number;
  onSelectedCommandIndexChange?: (index: number) => void;
  isCommandMenuDismissed?: boolean;
  onCommandMenuDismissedChange?: (dismissed: boolean) => void;
  theme?: ThemeTokens;
  columns?: number;
  rows?: number;
  attachments?: AttachmentItem[];
  onAttachmentsChange?: (items: AttachmentItem[]) => void;
}

const ROTATING_ARROWS = ['↑', '→', '↓', '←'];

/**
 * High-performance, clean React Ink Composer with full clipboard paste support.
 * Subtle non-glowing grey border per design specification.
 */
export function sanitizeTerminalInput(raw: string): string {
  if (!raw) return '';
  // 1. Strip bracketed paste mode markers \x1b[200~ and \x1b[201~
  let cleaned = raw.replace(/\x1b\[200~/g, '').replace(/\x1b\[201~/g, '');
  // 2. Strip all SGR mouse sequences (e.g. [<65;82;35M, [<64;98;27M, <65;82;35M)
  cleaned = cleaned.replace(/(?:\x1b)?\[?<\d+;\d+;\d+[Mm]/g, '');
  cleaned = cleaned.replace(/\[?<\d+;\d+;\d+[Mm]/g, '');
  // 3. Strip legacy X10 mouse reporting
  cleaned = cleaned.replace(/(?:\x1b)?\[M.{3}/g, '');
  // 4. Strip PageUp / PageDown / function key codes e.g. [5~, [6~, [11~, [24~
  cleaned = cleaned.replace(/(?:\x1b)?\[\d+~/g, '');
  // 5. Strip ANSI escape sequences EXCEPT standard printable characters
  cleaned = cleaned.replace(/(\x1b|\u001b)\[[0-9;?]*[a-zA-Z~]/g, '');
  cleaned = cleaned.replace(/\x1b/g, '');
  // 6. Strip backspace/del bytes
  cleaned = cleaned.replace(/[\x7f\b\x08]/g, '');
  // 7. Strip cursor characters so they never enter buffer
  cleaned = cleaned.replace(/[█│▏]/g, '');
  // 8. Convert tabs to spaces
  cleaned = cleaned.replace(/\t/g, '  ');
  // 9. Allow standard printable characters, spaces, and preserve newlines
  return Array.from(cleaned).filter((ch) => {
    const code = ch.charCodeAt(0);
    return code === 10 || code === 13 || (code >= 32 && code < 127) || code > 159;
  }).join('');
}

export function formatTokens(num: number): string {
  if (num < 1000) return `${num}`;
  if (num < 10000) return `${(num / 1000).toFixed(1)}K`;
  if (num < 1000000) return `${Math.round(num / 1000)}K`;
  if (num < 10000000) return `${(num / 1000000).toFixed(1)}M`;
  return `${Math.round(num / 1000000)}M`;
}

export function formatTokenCount(num: number): string {
  return formatTokens(num);
}

export const Composer: React.FC<ComposerProps> = ({
  onSubmit,
  onChange,
  onTyping,
  onScroll,
  placeholder = 'Ask Julius anything',
  isFocused = true,
  isWorking = false,
  contextTokens,
  turnOutputTokens,
  tokenCount,
  uploadTokens,
  downloadTokens,
  isTokenEstimated = false,
  selectedCommandIndex,
  onSelectedCommandIndexChange,
  isCommandMenuDismissed,
  onCommandMenuDismissedChange,
  theme = DARK_THEME,
  columns,
  rows,
  attachments = [],
  onAttachmentsChange,
}) => {
  const { isRawModeSupported, stdin } = useStdin();
  const [text, setText] = useState('');
  const [cursorOffset, setCursorOffset] = useState(0);
  const textRef = React.useRef(text);
  React.useEffect(() => {
    textRef.current = text;
  }, [text]);

  const [history, setHistory] = useState<string[]>(() => loadInputHistory());
  const [historyIndex, setHistoryIndex] = useState(-1);
  const [savedDraft, setSavedDraft] = useState('');
  const [hasSubmitted, setHasSubmitted] = useState(false);
  const [arrowIndex, setArrowIndex] = useState(0);
  const [internalCmdIndex, setInternalCmdIndex] = useState(0);
  const [internalCmdDismissed, setInternalCmdDismissed] = useState(false);

  const activeCmdIndex = selectedCommandIndex !== undefined ? selectedCommandIndex : internalCmdIndex;
  const activeCmdDismissed = isCommandMenuDismissed !== undefined ? isCommandMenuDismissed : internalCmdDismissed;

  const setCmdIndex = (nextIdx: number) => {
    setInternalCmdIndex(nextIdx);
    onSelectedCommandIndexChange?.(nextIdx);
  };

  const setCmdDismissed = (dismissed: boolean) => {
    setInternalCmdDismissed(dismissed);
    onCommandMenuDismissedChange?.(dismissed);
  };

  const filteredCommands =
    historyIndex === -1 && !activeCmdDismissed ? getFilteredCommands(text) : [];
  const isCommandMenuOpen =
    text.startsWith('/') && !text.includes(' ') && !activeCmdDismissed && historyIndex === -1 && filteredCommands.length > 0;

  React.useEffect(() => {
    if (!isWorking) {
      setArrowIndex(0);
      return;
    }
    const timer = setInterval(() => {
      setArrowIndex((prev) => (prev + 1) % ROTATING_ARROWS.length);
    }, 80);
    return () => clearInterval(timer);
  }, [isWorking]);

  React.useEffect(() => {
    if (!isWorking && hasSubmitted) {
      setHasSubmitted(false);
    }
  }, [isWorking]);

  // Handle terminal Home and End keys directly from raw stdin data
  React.useEffect(() => {
    if (!stdin) return;
    const onData = (chunk: Buffer | string) => {
      if (!isFocused) return;
      const s = String(chunk);
      if (s === '\x1b[F' || s === '\x1bOF' || s === '\x1b[4~') {
        setCursorOffset(textRef.current.length);
      } else if (s === '\x1b[H' || s === '\x1bOH' || s === '\x1b[1~') {
        setCursorOffset(0);
      }
    };
    stdin.on('data', onData);
    return () => {
      stdin.off?.('data', onData) || stdin.removeListener('data', onData);
    };
  }, [stdin, isFocused]);

  const updateText = (newText: string, newOffset?: number, opts?: { fromHistory?: boolean }) => {
    if (newText.length > 0 && hasSubmitted) {
      setHasSubmitted(false);
    }
    if (!opts?.fromHistory) {
      if (historyIndex !== -1) {
        setHistoryIndex(-1);
      }
      if (newText !== text) {
        setCmdIndex(0);
        setCmdDismissed(false);
      }
    } else {
      setCmdDismissed(true);
    }
    setText(newText);
    setCursorOffset(typeof newOffset === 'number' ? newOffset : newText.length);
    onChange?.(newText);
  };

  useInput((input, key) => {
    if (!isFocused) return;

    // Drop any residual mouse reporting sequences so they never enter the buffer
    if (input && (/(?:\x1b)?\[?<\d+;\d+;\d+[Mm]/.test(input) || /^\x1b\[M/.test(input) || /^\[<\d+/.test(input) || /^<\d+;\d+;\d+[Mm]/.test(input))) {
      return;
    }

    // PageUp / PageDown / Shift+Up / Shift+Down: Intercept scroll events so they NEVER leak into text.
    // Actual scrolling is handled centrally by App.useInput to prevent double-firing.
    const isPageUp = Boolean(
      (key as any).pageUp ||
      input === '\x1b[5~' ||
      input === '[5~' ||
      (key.shift && (key.upArrow || input === '\x1b[1;2A'))
    );
    if (isPageUp) {
      return;
    }

    const isPageDown = Boolean(
      (key as any).pageDown ||
      input === '\x1b[6~' ||
      input === '[6~' ||
      (key.shift && (key.downArrow || input === '\x1b[1;2B'))
    );
    if (isPageDown) {
      return;
    }

    // 1. Clipboard Paste (Ctrl+V, Cmd+V, or ASCII \x16)
    const isPaste = Boolean(
      (key.ctrl && (input.toLowerCase() === 'v' || input === '\x16')) ||
      (key.meta && input.toLowerCase() === 'v') ||
      input === '\x16'
    );
    if (isPaste) {
      const clipText = readFromClipboard();
      if (clipText) {
        const droppedPaths = extractDroppedPaths(clipText);
        if (droppedPaths.length > 0) {
          const newItems = droppedPaths
            .filter((p) => !attachments.some((a) => a.path === p))
            .map((p) => getAttachmentDetails(p));
          if (newItems.length > 0) {
            onAttachmentsChange?.([...attachments, ...newItems]);
          }
          let remaining = clipText;
          for (const p of droppedPaths) {
            const esc1 = p.replace(/ /g, '\\ ');
            remaining = remaining.split(p).join('').split(esc1).join('').replace(/['"]/g, '');
          }
          const cleanClip = sanitizeTerminalInput(remaining).trim();
          if (cleanClip) {
            const next = text.slice(0, cursorOffset) + cleanClip + text.slice(cursorOffset);
            updateText(next, cursorOffset + cleanClip.length);
          }
          return;
        }

        const cleanClip = sanitizeTerminalInput(clipText).replace(/[\r\n]+/g, ' ');
        if (cleanClip.length > 0) {
          const next = text.slice(0, cursorOffset) + cleanClip + text.slice(cursorOffset);
          updateText(next, cursorOffset + cleanClip.length);
          return;
        }
      }
    }

    // Escape: Close slash suggestion popup first without clearing input/unrelated state; otherwise detach attachments
    if (key.escape) {
      if (isCommandMenuOpen) {
        setCmdDismissed(true);
        return;
      }
      if (attachments.length > 0 && text.length === 0) {
        onAttachmentsChange?.([]);
        return;
      }
      return;
    }

    // 2. Tab completion for slash commands (Shift+Tab is reserved for Mode Switching)
    const isShiftTab = Boolean(
      (key.shift && (key.tab || input === '\t' || input === '\x09')) ||
      input === '\x1b[Z' ||
      input === '\x1b[1;2Z' ||
      input === '\x1b[27;2;9~' ||
      input === '\x1b[9;2u'
    );
    if (isShiftTab) {
      return;
    }

    const isTab = Boolean(key.tab || input === '\t' || input === '\x09');
    if (isTab) {
      if (text.startsWith('/')) {
        const spaceIdx = text.indexOf(' ');
        if (spaceIdx === -1) {
          const matches = getFilteredCommands(text);
          if (matches.length > 0) {
            const safeIdx = ((activeCmdIndex % matches.length) + matches.length) % matches.length;
            const matching = matches[safeIdx] || matches[0];
            if (matching) {
              const completed = matching[0] + ' ';
              updateText(completed, completed.length);
              return;
            }
          }
        }
      }
      return;
    }

    // Ignore global shortcuts so they are handled cleanly by App (Ctrl+O steps panel, Ctrl+T thinking text)
    const isGlobalShortcut = Boolean(
      input === '\x0f' ||
      input === '\x14' ||
      input === '\x1b[111;5u' ||
      input === '\x1b[27;5;111~' ||
      input === '\x1b[116;5u' ||
      input === '\x1b[27;5;116~' ||
      (key.ctrl && ['o', 't', 'd', 'y', 'l'].includes(input.toLowerCase())) ||
      (key as any).f2 ||
      (key as any).f3 ||
      input === '\x1bOR' ||
      input === '\x1b[13~'
    );
    if (isGlobalShortcut) {
      return;
    }

    if (onTyping) {
      queueMicrotask(() => onTyping());
    }

    // 3. Submit ONLY on explicit Enter keypress on the keyboard.
    // If input contains text (e.g. pasted command from clipboard or multi-character burst),
    // it must NEVER auto-submit. It must be inserted into the input box so the user can review and edit it.
    const isEnterKeyPress = Boolean(
      (key.return || input === '\r' || input === '\n') &&
      (!input || input.replace(/[\r\n]/g, '').length === 0)
    );
    if (isEnterKeyPress) {
      const combined = text.trim();
      const safeCmdIdx =
        isCommandMenuOpen && filteredCommands.length > 0
          ? ((activeCmdIndex % filteredCommands.length) + filteredCommands.length) % filteredCommands.length
          : 0;
      const highlightedCommand = isCommandMenuOpen ? filteredCommands[safeCmdIdx]?.[0] : undefined;

      if (highlightedCommand || combined || attachments.length > 0) {
        const finalPrompt =
          highlightedCommand ||
          combined ||
          (attachments.length > 0
            ? (attachments.some((a) => a.type === 'image')
                ? 'Please inspect and analyze this attached image.'
                : 'Please inspect and analyze the attached item(s).')
            : '');
        if (finalPrompt) {
          if (!history.length || history[history.length - 1] !== finalPrompt) {
            setHistory((prev) => [...prev, finalPrompt]);
          }
          appendInputHistory(finalPrompt);
          setHistoryIndex(-1);
          setSavedDraft('');
          setCmdIndex(0);
          setCmdDismissed(false);
          setText('');
          setCursorOffset(0);
          onChange?.('');
          setHasSubmitted(true);
          onSubmit(finalPrompt, attachments.length > 0 ? attachments : undefined);
        }
      }
      return;
    }

    // Left Arrow
    if (key.leftArrow || input === '\x1b[D' || input === '\x1bOD') {
      setCursorOffset((prev) => Math.max(0, prev - 1));
      return;
    }

    // Right Arrow
    if (key.rightArrow || input === '\x1b[C' || input === '\x1bOC') {
      setCursorOffset((prev) => Math.min(text.length, prev + 1));
      return;
    }

    // Home / Ctrl+A
    const isHome = Boolean(
      input === '\x01' ||
      (key.ctrl && (input.toLowerCase() === 'a' || input === '\x01')) ||
      (key as any).home ||
      (key as any).name === 'home' ||
      (key as any).sequence === '\x1b[H' ||
      (key as any).sequence === '\x1bOH' ||
      (key as any).sequence === '\x1b[1~' ||
      input === '\x1b[H' ||
      input === '\x1b[1~'
    );
    if (isHome) {
      setCursorOffset(0);
      return;
    }

    // End / Ctrl+E
    const isEnd = Boolean(
      input === '\x05' ||
      (key.ctrl && (input.toLowerCase() === 'e' || input === '\x05')) ||
      (key as any).end ||
      (key as any).name === 'end' ||
      (key as any).sequence === '\x1b[F' ||
      (key as any).sequence === '\x1bOF' ||
      (key as any).sequence === '\x1b[4~' ||
      input === '\x1b[F' ||
      input === '\x1b[4~'
    );
    if (isEnd) {
      setCursorOffset(text.length);
      return;
    }

    // Ctrl+U: Clear line
    if (input === '\x15' || (key.ctrl && (input.toLowerCase() === 'u' || input === '\x15'))) {
      updateText('', 0);
      return;
    }

    // Option + Delete / Alt + Backspace / Ctrl+W: Word backward-delete (deletes word BEHIND cursor)
    const isWordDelete = Boolean(
      (key.meta && (key.backspace || key.delete || input === '\x7f' || input === '\b' || input === '\x08' || input === '\u007f' || input === '\u0008')) ||
      ((key as any).alt && (key.backspace || key.delete || input === '\x7f' || input === '\b' || input === '\x08' || input === '\u007f' || input === '\u0008')) ||
      input === '\x1b\x7f' ||
      input === '\x1b\x08' ||
      input === '\x1b\b' ||
      input === '\x17'
    );
    if (isWordDelete) {
      if (cursorOffset > 0) {
        let i = cursorOffset - 1;
        while (i >= 0 && text[i] === ' ') {
          i--;
        }
        while (i >= 0 && text[i] !== ' ') {
          i--;
        }
        const newOffset = i + 1;
        const next = text.slice(0, newOffset) + text.slice(cursorOffset);
        updateText(next, newOffset);
      }
      return;
    }

    // Forward Delete (PC Del key or Fn+Delete on Mac: ESC[3~)
    const isForwardDelete = Boolean(
      input === '\x1b[3~' ||
      input === '\x1b[3;5~' ||
      input === '\x1b[3;2~'
    );
    if (isForwardDelete) {
      if (cursorOffset < text.length) {
        const next = text.slice(0, cursorOffset) + text.slice(cursorOffset + 1);
        updateText(next, cursorOffset);
      }
      return;
    }

    // Standard Backspace / Mac Delete (ALWAYS deletes character BEHIND cursor across all OSes and terminals)
    const isBackspace = Boolean(
      key.backspace ||
      key.delete ||
      input === '\x7f' ||
      input === '\b' ||
      input === '\x08' ||
      input === '\u007f' ||
      input === '\u0008' ||
      (key as any).name === 'backspace' ||
      (key as any).name === 'delete'
    );
    if (isBackspace) {
      if (cursorOffset > 0) {
        const next = text.slice(0, cursorOffset - 1) + text.slice(cursorOffset);
        updateText(next, cursorOffset - 1);
      } else if (attachments.length > 0) {
        onAttachmentsChange?.(attachments.slice(0, -1));
      }
      return;
    }

    // Up Arrow: Slash menu navigation takes strict priority over prompt history
    if (key.upArrow || input === '\x1b[A' || input === '\x1bOA') {
      if (isCommandMenuOpen) {
        const len = filteredCommands.length;
        const nextIdx = (((activeCmdIndex - 1) % len) + len) % len;
        setCmdIndex(nextIdx);
        return;
      }
      if (history.length > 0) {
        if (historyIndex === -1) {
          setSavedDraft(text);
          const nextIdx = history.length - 1;
          setHistoryIndex(nextIdx);
          const histText = history[nextIdx] || '';
          updateText(histText, histText.length, { fromHistory: true });
        } else if (historyIndex > 0) {
          const nextIdx = historyIndex - 1;
          setHistoryIndex(nextIdx);
          const histText = history[nextIdx] || '';
          updateText(histText, histText.length, { fromHistory: true });
        }
      }
      return;
    }

    // Down Arrow: Slash menu navigation takes strict priority over prompt history
    if (key.downArrow || input === '\x1b[B' || input === '\x1bOB') {
      if (isCommandMenuOpen) {
        const len = filteredCommands.length;
        const nextIdx = (activeCmdIndex + 1) % len;
        setCmdIndex(nextIdx);
        return;
      }
      if (historyIndex !== -1) {
        if (historyIndex < history.length - 1) {
          const nextIdx = historyIndex + 1;
          setHistoryIndex(nextIdx);
          const histText = history[nextIdx] || '';
          updateText(histText, histText.length, { fromHistory: true });
        } else {
          setHistoryIndex(-1);
          updateText(savedDraft, savedDraft.length, { fromHistory: true });
        }
      }
      return;
    }

    // Ignore unhandled control combinations
    if (key.ctrl || key.meta) {
      return;
    }

    // Standard printable character input and multi-character paste / drop bursts
    const sanitized = sanitizeTerminalInput(input).replace(/[\r\n]+/g, ' ');
    if (sanitized.length > 0) {
      // Check if dropped file or folder path was pasted/dragged
      if (sanitized.length >= 3 && (sanitized.includes('/') || sanitized.includes('\\') || sanitized.includes('~') || sanitized.includes('file:') || /^[a-zA-Z]:/.test(sanitized))) {
        const droppedPaths = extractDroppedPaths(sanitized);
        if (droppedPaths.length > 0) {
          const newItems = droppedPaths
            .filter((p) => !attachments.some((a) => a.path === p))
            .map((p) => getAttachmentDetails(p));
          if (newItems.length > 0) {
            onAttachmentsChange?.([...attachments, ...newItems]);
          }
          let remaining = sanitized;
          for (const p of droppedPaths) {
            const esc1 = p.replace(/ /g, '\\ ');
            remaining = remaining.split(p).join('').split(esc1).join('').replace(/['"]/g, '');
          }
          const cleanRemaining = sanitizeTerminalInput(remaining).replace(/[\r\n]+/g, ' ').trim();
          if (cleanRemaining) {
            const next = text.slice(0, cursorOffset) + cleanRemaining + text.slice(cursorOffset);
            updateText(next, cursorOffset + cleanRemaining.length);
          }
          return;
        }
      }

      const next = text.slice(0, cursorOffset) + sanitized + text.slice(cursorOffset);
      updateText(next, cursorOffset + sanitized.length);
    }
  }, { isActive: isFocused });

  const activeGold = theme.brand_gold || theme.accent || '#c8b896';
  // Subtle dark grey border — NO GOLD GLOW on input box per user request
  const borderColor = theme.border_idle || '#3e3e42';
  // Text in pure white (#ffffff), cursor/slash commands in brand gold
  const textColor = '#ffffff';

  const effectivePlaceholder = attachments.length > 0
    ? (attachments.length === 1 ? 'Ask anything about attached item, or press Enter...' : 'Ask anything about attached items, or press Enter...')
    : placeholder;

  const renderContent = () => {
    if (text.length === 0) {
      if (isFocused) {
        return (
          <Text wrap="truncate">
            <Text color={activeGold}>│</Text>
            <Text color={theme.text_faint}> {effectivePlaceholder}</Text>
          </Text>
        );
      }
      return <Text color={theme.text_faint}>{effectivePlaceholder}</Text>;
    }

    const before = text.slice(0, cursorOffset);
    const after = text.slice(cursorOffset);

    // Slash command highlight
    if (text.startsWith('/')) {
      const spaceIdx = text.indexOf(' ');
      const cmdEnd = spaceIdx === -1 ? text.length : spaceIdx;

      if (cursorOffset <= cmdEnd) {
        const cmdBefore = text.slice(0, cursorOffset);
        const cmdAfter = text.slice(cursorOffset, cmdEnd);
        const args = text.slice(cmdEnd);
        return (
          <Text wrap="wrap">
            <Text bold color={activeGold}>{cmdBefore}</Text>
            {isFocused && <Text color={activeGold}>│</Text>}
            <Text bold color={activeGold}>{cmdAfter}</Text>
            <Text color={textColor}>{args}</Text>
          </Text>
        );
      } else {
        const cmd = text.slice(0, cmdEnd);
        const argsBefore = text.slice(cmdEnd, cursorOffset);
        const argsAfter = text.slice(cursorOffset);
        return (
          <Text wrap="wrap">
            <Text bold color={activeGold}>{cmd}</Text>
            <Text color={textColor}>{argsBefore}</Text>
            {isFocused && <Text color={activeGold}>│</Text>}
            <Text color={textColor}>{argsAfter}</Text>
          </Text>
        );
      }
    }

    return (
      <Text wrap="wrap">
        <Text color={textColor}>{before}</Text>
        {isFocused && <Text color={activeGold}>│</Text>}
        <Text color={textColor}>{after}</Text>
      </Text>
    );
  };

  const terminalRows = rows !== undefined ? rows : (typeof process !== 'undefined' && process.stdout?.rows ? process.stdout.rows : 24);
  const isSmallTerminal = terminalRows < 20;

  return (
    <Box
      width="100%"
      minHeight={3}
      height={isSmallTerminal ? 3 : undefined}
      flexDirection="column"
      borderStyle="single"
      borderColor={borderColor}
      paddingLeft={1}
      paddingRight={1}
    >
      <Box flexDirection="row" justifyContent="space-between" width="100%">
        <Box flexGrow={1}>
          {renderContent()}
        </Box>
        {(() => {
          const brandGreen = theme.brand_electric_green || '#7ed321';
          const hasExplicitTurnTokens = typeof turnOutputTokens === 'number';
          const activeTokens = hasExplicitTurnTokens
            ? (turnOutputTokens > 0
                ? turnOutputTokens
                : (typeof downloadTokens === 'number' && downloadTokens > 0 ? downloadTokens : 0))
            : ((typeof downloadTokens === 'number' && downloadTokens > 0)
                ? downloadTokens
                : (typeof tokenCount === 'number' && tokenCount > 0)
                  ? tokenCount
                  : (typeof uploadTokens === 'number' && uploadTokens > 0 ? uploadTokens : 0));
          const tokenPrefix = '';

          if (isWorking) {
            const arrow = ROTATING_ARROWS[arrowIndex];
            return (
              <Box flexShrink={0} marginLeft={1} flexDirection="row">
                <Box width={1} flexShrink={0} justifyContent="center">
                  <Text bold color={brandGreen}>{arrow}</Text>
                </Box>
                {activeTokens > 0 && (
                  <Text bold color={brandGreen}> {tokenPrefix}{formatTokens(activeTokens)}</Text>
                )}
              </Box>
            );
          }

          if (activeTokens > 0) {
            return (
              <Box flexShrink={0} marginLeft={1} flexDirection="row">
                <Box width={1} flexShrink={0} justifyContent="center">
                  <Text color={theme.text_dim || '#64748b'}>↑</Text>
                </Box>
                <Text color={theme.text_dim || '#64748b'}> {tokenPrefix}{formatTokens(activeTokens)}</Text>
              </Box>
            );
          }
          return null;
        })()}
      </Box>
    </Box>
  );
};
