import React, { useState, useEffect, useRef } from 'react';
import { Box, Text, useInput, useApp, useStdin, useStdout } from 'ink';
import { resolve, join } from 'node:path';
import { existsSync } from 'node:fs';
import { homedir } from 'node:os';
import type {
  // Import or destructure parameter MessageRecord
  MessageRecord,
  // Import or destructure parameter ToolExecutionRecord
  ToolExecutionRecord,
  // Import or destructure parameter ModelOption
  ModelOption,
  // Import or destructure parameter JuliusBridgeEvent
  JuliusBridgeEvent,
  // Import or destructure parameter WorkingStep
  WorkingStep,
  // Import or destructure parameter ActiveThinkingState
  ActiveThinkingState,
  AppMode,
  ReasoningEffort,
  TurnBlock,
  AttachmentItem,
  UserPreferences,
  ShortcutHintsOverride,
} from './types.js';
import { DARK_THEME, LIGHT_THEME } from './theme/tokens.js';
import { AgentBridge, isValidPythonCandidate } from './bridge/AgentBridge.js';
import { sanitizeThought } from './components/ThinkingDot.js';
import { Composer } from './components/Composer.js';
import { DroppedAttachmentCard } from './components/DroppedAttachmentCard.js';
import { CommandSuggestions, getFilteredCommands } from './components/CommandSuggestions.js';
import { StatusLine } from './components/StatusLine.js';
import { WelcomeView } from './components/WelcomeView.js';
import { VirtualConversationView } from './components/VirtualConversationView.js';
import { ConfirmationDialog } from './components/ConfirmationDialog.js';
import { QuestionDialog } from './components/QuestionDialog.js';
import { ToastNotification } from './components/ToastNotification.js';
import { ModelPickerModal } from './components/modals/ModelPickerModal.js';
import { AgentPickerModal } from './components/modals/AgentPickerModal.js';
import { HelpModal } from './components/modals/HelpModal.js';
import { DiffReviewModal } from './components/modals/DiffReviewModal.js';
import { copyToClipboard } from './utils/clipboard.js';
import { recordShortcutUse, shouldShowOnboardingHints } from './utils/hintManager.js';
import { notifyUserAttention } from './utils/terminalNotification.js';
import {
  cleanThinkingLabel,
  stripThinkingPrefix,
  dedupeThoughtLines,
} from './utils/thinkingFormat.js';
import {
  DOUBLE_CLICK_MS,
  SELECTION_HIGHLIGHT_CLEAR_MS,
  enableSgrMouseTracking,
  disableSgrMouseTracking,
  parseMousePackets,
  mapTerminalCoordToPoint,
  normalizeSelectionRange,
  isSelectionEmpty,
  findWordBoundsAt,
  findFullLineBounds,
  extractSelectedText,
  formatCopyToast,
  copySelectionText,
  type MousePoint,
  type SelectionRange,
  type VirtualPlainLine,
} from './utils/mouseSelection.js';
import {
  ensureFirstUsedAt,
  saveShortcutHintsOverride,
  getLastUsedModel,
  saveLastUsedModel,
  getSavedEffortLevel,
  saveSavedEffortLevel,
} from './utils/userPreferences.js';
import {
  linkConnector,
  unlinkConnector,
  listInstalledConnectors,
  verifyInstalledConnectorDigests,
} from './connectors/installer.js';
import { formatTrustSummary } from './connectors/ui_progress.js';

function formatInstalledConnectorsReport(): string {
  const items = listInstalledConnectors();
  if (items.length === 0) {
    return 'No connectors installed. Install one with `/link <name>`.';
  }
  return items
    .map((c) => {
      const chk = verifyInstalledConnectorDigests(c.id);
      return `- \`${c.id}\` v${c.version} (${c.kind}, ${c.trust_tier}) [${c.enabled ? 'enabled' : 'disabled'}] · ${chk.ok ? '✓ verified' : `✗ ${chk.reason || 'tampered'}`}`;
    })
    .join('\n');
}

export interface AppProps {
  bridge?: AgentBridge;
  initialPrompt?: string;
  initialModel?: string;
  workspaceDir?: string;
  acceptMode?: boolean;
}

type ActiveModalType = 'model' | 'help' | 'diff' | 'action' | 'agent' | null;

export const App: React.FC<AppProps> = ({
  bridge: injectedBridge,
  // Import or destructure parameter initialPrompt
  initialPrompt,
  // Import or destructure parameter initialModel
  initialModel,
  workspaceDir,
  acceptMode = false,
}) => {
  const { exit } = useApp();
  const { stdin, isRawModeSupported } = useStdin();
  const { stdout } = useStdout();
  const [isDarkTheme, setIsDarkTheme] = useState(true);
  const theme = isDarkTheme ? DARK_THEME : LIGHT_THEME;

  // Dynamic Terminal Window Dimensions
  const activeStdout = stdout || process.stdout;
  const [dimensions, setDimensions] = useState({
    columns: activeStdout?.columns || process.stdout.columns || 80,
    rows: activeStdout?.rows || process.stdout.rows || 24,
  });

  useEffect(() => {
    const targetOut = stdout || process.stdout;
    const handleResize = () => {
      setDimensions({
        columns: targetOut?.columns || process.stdout.columns || 80,
        rows: targetOut?.rows || process.stdout.rows || 24,
      });
    };
    handleResize();
    targetOut?.on?.('resize', handleResize);
    try {
      process.title = 'Julius';
      if (targetOut && (targetOut as any).isTTY) {
        targetOut.write('\x1b]0;Julius\x07\x1b]2;Julius\x07');
      }
    } catch {
      // Ignore
    }
    return () => {
      targetOut?.off?.('resize', handleResize);
    };
  }, [stdout]);

  // Enable SGR mouse tracking once on TUI mount (wheel scroll + drag selection always active)
  // and restore cleanly on unmount / exit / SIGINT / SIGTERM while preserving normal arrow/block cursor.
  useEffect(() => {
    if (process.stdout.isTTY) {
      enableSgrMouseTracking(process.stdout);
      process.stdout.write('\x1b]22;default\x07\x1b[2 q');
    }
    const cleanupMouse = () => {
      if (process.stdout.isTTY) {
        disableSgrMouseTracking(process.stdout);
        process.stdout.write('\x1b]22;default\x07\x1b[2 q');
      }
    };
    process.on('exit', cleanupMouse);
    process.on('SIGINT', cleanupMouse);
    process.on('SIGTERM', cleanupMouse);
    return () => {
      cleanupMouse();
      process.removeListener('exit', cleanupMouse);
      process.removeListener('SIGINT', cleanupMouse);
      process.removeListener('SIGTERM', cleanupMouse);
    };
  }, []);

  const [bridge, setBridge] = useState<AgentBridge | null>(injectedBridge || null);
  const [messages, setMessages] = useState<MessageRecord[]>([]);
  const [activeThinking, setActiveThinking] = useState<ActiveThinkingState | null>(null);
  const [streamingAnswer, setStreamingAnswer] = useState<string>('');
  const [currentTurnTools, setCurrentTurnTools] = useState<ToolExecutionRecord[]>([]);
  const [activeTurnBlocks, setActiveTurnBlocks] = useState<TurnBlock[]>([]);
  const [tokenCount, setTokenCount] = useState<number>(0);
  const [uploadTokens, setUploadTokens] = useState<number>(0);
  const [downloadTokens, setDownloadTokens] = useState<number>(0);
  const [contextTokens, setContextTokens] = useState<number>(0);
  const [maxContextTokens, setMaxContextTokens] = useState<number>(128000);
  const [turnOutputTokens, setTurnOutputTokens] = useState<number>(0);
  const [isTokenEstimated, setIsTokenEstimated] = useState<boolean>(false);
  const [cacheReadTokens, setCacheReadTokens] = useState<number>(0);
  const [cacheCreatedTokens, setCacheCreatedTokens] = useState<number>(0);
  const baselineTokensRef = useRef<number>(0);
  const [query, setQuery] = useState('');
  const [selectedCommandIndex, setSelectedCommandIndex] = useState<number>(0);
  const [isCommandMenuDismissed, setIsCommandMenuDismissed] = useState<boolean>(false);
  const [runningAction, setRunningAction] = useState('');
  const [activeModel, setActiveModel] = useState<string>(
    initialModel || getLastUsedModel() || 'nvidia/nemotron-3-ultra-550b-a55b'
  );
  const [effortLevel, setEffortLevel] = useState<ReasoningEffort>(
    getSavedEffortLevel() || 'medium'
  );
  const [availableModels, setAvailableModels] = useState<ModelOption[]>([
    {
      id: 'moonshotai/kimi-k3.1-pro',
      name: 'Kimi K3.1 Pro',
      desc: 'NVIDIA NIM · 1M Context VLM · Flagship Autonomous Coding, Tools & Reasoning (Default)',
    },
    {
      id: 'google/gemma-4-31b-it',
      name: 'Gemma 4 31B IT',
      desc: 'NVIDIA NIM · 31B Instruction-Tuned · Expressive Writing, Docs & Spoken Voice',
    },
    {
      id: 'nvidia/nemotron-3-ultra-550b-a55b',
      name: 'Nemotron 3 Ultra 550B',
      desc: 'NVIDIA NIM Free · 550B Flagship Reasoning & Tools (1,000 Credits)',
    },
    {
      id: 'nvidia/nemotron-3.5-lightning-30b-a3b',
      name: 'Nemotron 3.5 Lightning 30B',
      desc: 'NVIDIA NIM Free · Fast 30B Tool Calling Specialist',
    },
    {
      id: 'nvidia/nemotron-3-nano-omni-30b-a3b-reasoning',
      name: 'Nemotron 3 Nano Omni 30B',
      desc: 'NVIDIA NIM · High-Speed Reasoning & Tool Calling',
    },
    {
      id: 'nvidia/nemotron-3.5-bolt-e4b',
      name: 'Nemotron 3.5 Bolt',
      desc: 'NVIDIA NIM · Ultra-Low Latency Agent & Tool Calling',
    },
    {
      id: 'nvidia/nemotron-3.5-super-vl-120b-a12b',
      name: 'Nemotron 3.5 Super VL 120B',
      desc: 'NVIDIA NIM · Vision-Language 120B Flagship with Tools',
    },
  ]);
  const [userPrefs, setUserPrefs] = useState<UserPreferences>(() => ensureFirstUsedAt());
  const showHints = shouldShowOnboardingHints(userPrefs);
  const [isDimmed, setIsDimmed] = useState(false);
  const [appMode, setAppMode] = useState<AppMode>(acceptMode ? 'accept' : 'manual');
  const [toastMessage, setToastMessage] = useState<string | null>(null);
  const [isStepsPanelOpen, setIsStepsPanelOpen] = useState<boolean>(false);
  const [isThinkingTextOpen, setIsThinkingTextOpen] = useState<boolean>(false);
  const [selectionRange, setSelectionRange] = useState<SelectionRange | null>(null);
  const [activeModal, setActiveModal] = useState<ActiveModalType>(null);

  useEffect(() => {
    if (activeModal === 'model' && bridge) {
      bridge.getModels().catch(() => {});
    }
  }, [activeModal, bridge]);
  const [isComposerFocused, setIsComposerFocused] = useState(true);
  const [scrollOffset, setScrollOffset] = useState(0);
  const [isPromptRunning, setIsPromptRunning] = useState(false);

  // Modal / Prompt Overlays
  const [pendingConfirmation, setPendingConfirmation] = useState<{
    action: string;
    args: Record<string, unknown>;
  } | null>(null);
  const [isConfirmationDiffExpanded, setIsConfirmationDiffExpanded] = useState(false);
  const [pendingQuestion, setPendingQuestion] = useState<{
    question: string;
    options: string[];
    previewOptions?: import('./types.js').QuestionPreviewOption[];
  } | null>(null);
  const [pendingAttachments, setPendingAttachments] = useState<AttachmentItem[]>([]);
  const pendingLinkConfirmRef = useRef<((allow: boolean) => void) | null>(null);
  const sessionAllowedActionsRef = useRef<Set<string>>(new Set());

  const lastAssistantAnswerRef = useRef<string>('');
  const streamingAnswerRef = useRef<string>('');
  const activeTurnBlocksRef = useRef<TurnBlock[]>([]);
  const currentTurnToolsRef = useRef<ToolExecutionRecord[]>([]);
  const activeThinkingRef = useRef<ActiveThinkingState | null>(null);
  const turnCommittedRef = useRef<boolean>(false);
  const maxScrollOffsetRef = useRef<number>(0);
  const virtualLinesMetaRef = useRef<VirtualPlainLine[]>([]);
  const visibleStartIndexRef = useRef<number>(0);
  const viewportBoundsRef = useRef<{ top: number; bottom: number; left: number; right: number }>({
    top: 1,
    bottom: 20,
    left: 2,
    right: 78,
  });
  const selectionClearTimerRef = useRef<NodeJS.Timeout | null>(null);
  const dragStateRef = useRef<{
    isDragging: boolean;
    anchor: MousePoint | null;
    focus: MousePoint | null;
    lastClickTime: number;
    lastClickPoint: MousePoint | null;
    clickCount: number;
  }>({
    isDragging: false,
    anchor: null,
    focus: null,
    lastClickTime: 0,
    lastClickPoint: null,
    clickCount: 0,
  });
  const lastMouseSeqTimeRef = useRef<number>(0);
  const runningActionRef = useRef<string>('');
  const toastTimerRef = useRef<NodeJS.Timeout | null>(null);
  const cancelFallbackTimerRef = useRef<NodeJS.Timeout | null>(null);
  // Tracks whether the composer input is empty — used by j/k Vim scroll keys
  const composerEmptyRef = useRef<boolean>(true);

  const updateTurnBlocks = (updater: (prev: TurnBlock[]) => TurnBlock[]) => {
    const next = updater(activeTurnBlocksRef.current);
    activeTurnBlocksRef.current = next;
    setActiveTurnBlocks(next);
  };

  const updateTurnTools = (updater: (prev: ToolExecutionRecord[]) => ToolExecutionRecord[]) => {
    const next = updater(currentTurnToolsRef.current);
    currentTurnToolsRef.current = next;
    setCurrentTurnTools(next);
  };

  const updateActiveThinking = (
    updater: (prev: ActiveThinkingState | null) => ActiveThinkingState | null
  ) => {
    const next = updater(activeThinkingRef.current);
    activeThinkingRef.current = next;
    setActiveThinking(next);
  };

  const updateRunningAction = (action: string) => {
    runningActionRef.current = action;
    setRunningAction(action);
  };

  const resetLiveTurn = () => {
    if (cancelFallbackTimerRef.current) {
      clearTimeout(cancelFallbackTimerRef.current);
      cancelFallbackTimerRef.current = null;
    }
    streamingAnswerRef.current = '';
    activeTurnBlocksRef.current = [];
    currentTurnToolsRef.current = [];
    activeThinkingRef.current = null;
    runningActionRef.current = '';
    setStreamingAnswer('');
    setActiveTurnBlocks([]);
    setCurrentTurnTools([]);
    setActiveThinking(null);
    setRunningAction('');
  };

  const cancelActiveTask = () => {
    bridge?.cancelAction();
    showToast('Terminated by user');
    if (cancelFallbackTimerRef.current) {
      clearTimeout(cancelFallbackTimerRef.current);
    }
    cancelFallbackTimerRef.current = setTimeout(() => {
      cancelFallbackTimerRef.current = null;
      if (!turnCommittedRef.current && (activeThinkingRef.current || activeTurnBlocksRef.current.length > 0 || currentTurnToolsRef.current.length > 0 || streamingAnswerRef.current.trim() || runningActionRef.current)) {
        commitLiveTurnToMessages({ isCancelled: true });
      }
    }, 2000);
  };

  const commitLiveTurnToMessages = (options: {
    finalText?: string;
    eventTools?: ToolExecutionRecord[];
    isCancelled?: boolean;
    isError?: boolean;
    errorReason?: string;
  }) => {
    if (turnCommittedRef.current) return;
    turnCommittedRef.current = true;

    const thinking = activeThinkingRef.current;
    const recordedTools = [...currentTurnToolsRef.current];
    const tools = (options.eventTools && options.eventTools.length > 0)
      ? options.eventTools.map((evTool, idx) => {
          if (evTool.file_change) return evTool;
          const fallback = recordedTools[idx];
          return fallback?.file_change ? { ...evTool, file_change: fallback.file_change } : evTool;
        })
      : recordedTools;
    const finalBlocks: TurnBlock[] = [...activeTurnBlocksRef.current];

    const trailingText = (options.finalText !== undefined ? options.finalText : streamingAnswerRef.current).trim();
    const isJsonToolCall = Boolean(
      (trailingText.startsWith('{') || trailingText.startsWith('json{')) &&
      (trailingText.includes('"tool"') || trailingText.includes('"action"') || trailingText.includes('"function"') || trailingText.includes('"actions"'))
    );

    if (trailingText && !isJsonToolCall) {
      const alreadyRecorded = finalBlocks.some(
        (b) => b.type === 'text' && (b.content.trim() === trailingText || b.content.includes(trailingText) || trailingText.includes(b.content.trim()))
      );
      if (!alreadyRecorded) {
        finalBlocks.push({ type: 'text', content: trailingText });
      }
    }

    // On error, the interruptedReason banner already communicates the error cleanly and prominently.
    // We avoid pushing duplicate error text into finalBlocks to prevent stacked duplicate error messages.

    const isCancelled = Boolean(options.isCancelled);
    const isError = !isCancelled && Boolean(options.isError);

    const defaultContent = isError
      ? (!isJsonToolCall && trailingText ? trailingText : '')
      : (isCancelled
        ? (trailingText || '')
        : (!isJsonToolCall && trailingText
          ? trailingText
          : (tools.length > 0
            ? `Completed ${tools.length} step(s).`
            : 'Task completed.')));

    const displayContent = defaultContent;

    const preservedThoughts = thinking?.thoughts && thinking.thoughts.length > 0
      ? [...thinking.thoughts]
      : undefined;

    setMessages((prev) => [
      ...prev,
      {
        id: `ast_${Date.now()}`,
        role: 'assistant',
        content: displayContent,
        timestamp: Date.now(),
        tools: tools.length > 0 ? tools : undefined,
        blocks: finalBlocks.length > 0 ? finalBlocks : undefined,
        thoughts: preservedThoughts,
        fullThought: thinking?.fullThought || (preservedThoughts ? preservedThoughts.join('\n') : undefined),
        workingSteps: thinking?.workingSteps && thinking.workingSteps.length > 0 ? [...thinking.workingSteps] : undefined,
        thoughtDurationS: thinking?.durationS,
        isCancelled,
        isError,
        interruptedReason: isCancelled ? undefined : options.errorReason,
      },
    ]);

    resetLiveTurn();
    setPendingConfirmation(null);
    setPendingQuestion(null);
  };

  const adjustScroll = (delta: number | ((prev: number) => number)) => {
    setScrollOffset((prev) => {
      const next = typeof delta === 'function' ? delta(prev) : prev + delta;
      return Math.max(0, Math.min(next, maxScrollOffsetRef.current));
    });
  };

  const showToast = (msg: string) => {
    if (toastTimerRef.current) {
      clearTimeout(toastTimerRef.current);
    }
    setToastMessage(msg);
    toastTimerRef.current = setTimeout(() => {
      setToastMessage(null);
    }, 1500);
  };

  // Clamp scrollOffset whenever panel state changes to prevent stuck scroll banner
  useEffect(() => {
    setScrollOffset((prev) => {
      const max = maxScrollOffsetRef.current || 0;
      if (max === 0) return 0;
      return Math.min(prev, max);
    });
  }, [isStepsPanelOpen, isThinkingTextOpen]);

  const clearSelectionHighlight = () => {
    if (selectionClearTimerRef.current) {
      clearTimeout(selectionClearTimerRef.current);
      selectionClearTimerRef.current = null;
    }
    setSelectionRange(null);
  };

  const scheduleSelectionClear = () => {
    if (selectionClearTimerRef.current) {
      clearTimeout(selectionClearTimerRef.current);
    }
    selectionClearTimerRef.current = setTimeout(() => {
      selectionClearTimerRef.current = null;
      setSelectionRange(null);
    }, SELECTION_HIGHLIGHT_CLEAR_MS);
  };

  useEffect(() => {
    return () => {
      if (selectionClearTimerRef.current) {
        clearTimeout(selectionClearTimerRef.current);
      }
      if (toastTimerRef.current) {
        clearTimeout(toastTimerRef.current);
      }
      if (cancelFallbackTimerRef.current) {
        clearTimeout(cancelFallbackTimerRef.current);
      }
    };
  }, []);

  // Robust Python venv resolution so backend never defaults to system Python or a corrupt venv lacking pyvenv.cfg
  const resolvePythonForBridge = (): string | undefined => {
    if (process.env.JULIUS_PYTHON_EXE && isValidPythonCandidate(process.env.JULIUS_PYTHON_EXE)) {
      return process.env.JULIUS_PYTHON_EXE;
    }
    const isWin = process.platform === 'win32';
    const venvRel = isWin ? join('.venv', 'Scripts', 'python.exe') : join('.venv', 'bin', 'python');
    const home = homedir() || process.env.HOME || process.env.USERPROFILE || '';
    const candidates = [
      process.env.JULIUS_REPO_ROOT ? resolve(process.env.JULIUS_REPO_ROOT, venvRel) : '',
      workspaceDir ? resolve(workspaceDir, venvRel) : '',
      resolve(process.cwd(), venvRel),
      resolve(process.cwd(), 'Julius', venvRel),
      home ? join(home, '.julius', 'app', venvRel) : '',
      home ? join(home, '.julius', venvRel) : '',
      home ? join(home, '.Julius', venvRel) : '',
    ];
    for (const cand of candidates) {
      if (cand && isValidPythonCandidate(cand)) {
        return cand;
      }
    }
    return undefined;
  };

  // Initialize bridge if not provided
  useEffect(() => {
    const resolvedPython = resolvePythonForBridge();
    const activeBridge = injectedBridge || new AgentBridge({
      initialModel: initialModel || getLastUsedModel() || undefined,
      workspaceDir,
      pythonPath: resolvedPython,
      acceptMode,
    });
    setBridge(activeBridge);

    activeBridge.on('ready', (payload) => {
      if (payload.active_model) {
        setActiveModel(payload.active_model);
        saveLastUsedModel(payload.active_model);
      }
      if (payload.models && payload.models.length > 0) {
        setAvailableModels(
          payload.models.map((m) => ({
            ...m,
            name: (m.name || m.id || '').replace(/\s*\((?:Coding Flagship|Writing & Speech)\)/g, '').trim() || m.name,
          }))
        );
      }
      activeBridge.setMode(acceptMode ? 'accept' : 'manual');
    });

    const applyIncomingModels = (payload: { models?: ModelOption[]; active_model?: string }) => {
      if (payload.models && payload.models.length > 0) {
        setAvailableModels(
          payload.models.map((m) => ({
            ...m,
            name: (m.name || m.id || '').replace(/\s*\((?:Coding Flagship|Writing & Speech)\)/g, '').trim() || m.name,
          }))
        );
      }
      if (payload.active_model) {
        setActiveModel(payload.active_model);
      }
    };

    activeBridge.on('models_list', applyIncomingModels);
    activeBridge.on('models_updated', applyIncomingModels);

    activeBridge.on('status_update', (status) => {
      updateRunningAction(status);
      if (status && status.trim()) {
        const isThinkStatus = status.toLowerCase().startsWith('thinking');
        if (isThinkStatus) {
          const cleanStatusLabel = stripThinkingPrefix(status);
          updateActiveThinking((prev) => ({
            label: cleanStatusLabel || prev?.label || '',
            fullThought: prev?.fullThought || '',
            thoughts: prev?.thoughts || [],
            workingSteps: prev?.workingSteps || [],
            isRunning: true,
            durationS: prev?.durationS,
          }));
        }
      }
    });

    activeBridge.on('model_switched', (newModel) => {
      setActiveModel(newModel);
      saveLastUsedModel(newModel);
      showToast(`Model switched to ${newModel}`);
    });

    activeBridge.on('mode_switched', (newMode) => {
      const norm = String(newMode || 'manual').toLowerCase().trim();
      if (!acceptMode && (norm === 'accept' || norm === 'bypass')) {
        showToast('Accept mode requires launching with: julius --accept');
        return;
      }
      const mappedMode: AppMode = norm === 'build' ? 'auto' : (norm as AppMode);
      setAppMode(mappedMode);
      showToast(`Mode switched to: ${mappedMode.toUpperCase()}`);
    });

    activeBridge.on('bridge_event', (event: JuliusBridgeEvent) => {
      const { kind } = event;

      if (kind === 'thought') {
        const thoughtText = event.thought || '';
        const lower = thoughtText.toLowerCase().trim();
        // Only accept authentic API reasoning thoughts — completely reject tool/action execution noise
        const isActionNoise = (
          lower.startsWith('executing') ||
          lower.startsWith('running') ||
          lower.startsWith('executed') ||
          lower.startsWith('(no thought') ||
          lower.startsWith('tool_call') ||
          lower === 'none'
        );
        if (thoughtText && !isActionNoise) {
          const cleanThought = sanitizeThought(thoughtText);
          const dynamicLabel = cleanThinkingLabel(cleanThought || thoughtText);
          if (cleanThought) {
            updateRunningAction('');
            updateActiveThinking((prev) => {
              const prevThoughts = prev?.thoughts || [];
              const lastThought = prevThoughts.length > 0 ? (prevThoughts[prevThoughts.length - 1] || '') : '';

              let updatedThoughts: string[];
              if (!lastThought) {
                updatedThoughts = [cleanThought];
              } else if (cleanThought === lastThought || lastThought.includes(cleanThought)) {
                updatedThoughts = [...prevThoughts];
              } else if (cleanThought.startsWith(lastThought) || cleanThought.includes(lastThought)) {
                updatedThoughts = [...prevThoughts.slice(0, -1), cleanThought];
              } else {
                const merged = dedupeThoughtLines([lastThought, cleanThought]).join('\n');
                updatedThoughts = [...prevThoughts.slice(0, -1), merged];
              }

              const prevSteps = prev?.workingSteps || [];
              const lastStep = prevSteps[prevSteps.length - 1];
              const isDupStep = Boolean(
                lastStep &&
                lastStep.type === 'thought' &&
                (lastStep.text === cleanThought || lastStep.text.includes(cleanThought)),
              );
              const nextSteps = isDupStep
                ? prevSteps
                : [...prevSteps, { type: 'thought', text: cleanThought, timestamp: Date.now() } as WorkingStep];

              return {
                label: dynamicLabel || prev?.label || '',
                fullThought: dedupeThoughtLines(updatedThoughts).join('\n'),
                thoughts: updatedThoughts,
                workingSteps: nextSteps,
                isRunning: true,
                durationS: prev?.durationS,
              };
            });

            // Chronological interleaving into activeTurnBlocks with sentence deduplication
            updateTurnBlocks((prev) => {
              const last = prev[prev.length - 1];
              if (last && last.type === 'thought') {
                const lastContent = last.content || '';
                let mergedContent: string;
                if (cleanThought === lastContent || lastContent.includes(cleanThought)) {
                  mergedContent = lastContent;
                } else if (cleanThought.startsWith(lastContent) || cleanThought.includes(lastContent)) {
                  mergedContent = cleanThought;
                } else {
                  mergedContent = dedupeThoughtLines([lastContent, cleanThought]).join('\n');
                }
                return [
                  ...prev.slice(0, -1),
                  {
                    type: 'thought',
                    content: mergedContent,
                    label: dynamicLabel || last.label || '',
                    timestamp: last.timestamp || Date.now(),
                  },
                ];
              }
              return [
                ...prev,
                {
                  type: 'thought',
                  content: cleanThought,
                  label: dynamicLabel,
                  timestamp: Date.now(),
                },
              ];
            });
          }
        }
      } else if (kind === 'action_scheduled') {
        const actionName = (event.action || '').toLowerCase();
        // Ignore internal protocol completion / conversational actions so they never schedule as active tasks
        if (['done', 'converse', 'finish', 'ask_human', 'none', 'chat', 'message'].includes(actionName)) {
          return;
        }
        const cmd = event.command || event.action || 'Executing action';
        updateRunningAction(cmd);
        // Thought phase is complete when an action begins executing
        updateActiveThinking((prev) => (prev ? { ...prev, isRunning: false } : null));
        // Commit pending explanatory text to active turn blocks so it stays static and persistent without duplicating
        const pendingExplanatory = streamingAnswerRef.current.trim();
        if (pendingExplanatory) {
          updateTurnBlocks((prev) => {
            const alreadyExists = prev.some(
              (b) => b.type === 'text' && (b.content.trim() === pendingExplanatory || b.content.includes(pendingExplanatory))
            );
            return alreadyExists ? prev : [...prev, { type: 'text', content: pendingExplanatory }];
          });
          streamingAnswerRef.current = '';
          setStreamingAnswer('');
        }
      } else if (kind === 'tool_completed') {
        const toolName = event.tool_name || event.action || 'tool';
        const toolOutput = event.output || '';
        const isSuccess = event.success !== false;
        const toolCmd = event.command || toolName;
        const toolDur = event.duration_s !== undefined ? event.duration_s : 0.1;

        const record: ToolExecutionRecord = {
          tool_name: toolName,
          summary: event.summary || toolCmd,
          duration_s: toolDur,
          success: isSuccess,
          command: toolCmd,
          args: (event.args as Record<string, unknown>) || {},
          output: toolOutput,
          file_change: event.file_change || undefined,
        };
        updateTurnTools((prev) => [...prev, record]);
        // Also append tool block chronologically into active turn blocks
        updateTurnBlocks((prev) => [...prev, { type: 'tool', tool: record }]);
        updateActiveThinking((prev) => {
          if (!prev) return null;
          return {
            ...prev,
            isRunning: false,
            workingSteps: [
              ...prev.workingSteps,
              {
                type: 'result',
                text: record.summary,
                command: record.command,
                output: record.output,
                file_change: record.file_change,
                timestamp: Date.now(),
              },
            ],
          };
        });
        // Clear active running action and stop thinking spinner
        updateRunningAction('');
      } else if (kind === 'stream_clear') {
        streamingAnswerRef.current = '';
        setStreamingAnswer('');
      } else if (kind === 'step_start') {
        // Commit any intermediate text before next step starts to prevent disappearing text
        const pendingStepText = streamingAnswerRef.current.trim();
        if (pendingStepText) {
          updateTurnBlocks((prev) => {
            const alreadyExists = prev.some(
              (b) => b.type === 'text' && (b.content.trim() === pendingStepText || b.content.includes(pendingStepText))
            );
            return alreadyExists ? prev : [...prev, { type: 'text', content: pendingStepText }];
          });
          streamingAnswerRef.current = '';
          setStreamingAnswer('');
        }
      } else if (kind === 'stream_chunk') {
        const chunk = event.chunk || '';
        const cleanChunk = chunk
          .replace(/<think>[\s\S]*?<\/think>/gi, '')
          .replace(/<\/?(?:think|thought|reasoning)>/gi, '')
          // Strip degenerate self-dialogue prefix the model emits in streaming
          .replace(/^(?:Julius:\s*)+/gmi, '');
        const trimmedChunk = cleanChunk.trim();
        const isJsonToolCall = Boolean(
          trimmedChunk.startsWith('{') &&
          (trimmedChunk.includes('"tool"') || trimmedChunk.includes('"action"') || trimmedChunk.includes('"function"'))
        );
        if (cleanChunk && !isJsonToolCall) {
          // Reject duplicate whole-chunk or redundant suffix re-streams
          if (
            streamingAnswerRef.current &&
            (streamingAnswerRef.current === cleanChunk || streamingAnswerRef.current.endsWith(cleanChunk))
          ) {
            return;
          }
          streamingAnswerRef.current += cleanChunk;
          setStreamingAnswer(streamingAnswerRef.current);
          updateActiveThinking((prev) => (prev ? { ...prev, isRunning: false } : null));
          updateRunningAction('');
        }
      } else if (kind === 'usage_update') {
        if (typeof event.context_tokens === 'number') {
          setContextTokens(event.context_tokens);
        }
        if (typeof event.max_context_tokens === 'number' && event.max_context_tokens > 0) {
          setMaxContextTokens(event.max_context_tokens);
        }
        if (typeof event.turn_output_tokens === 'number') {
          const nextOut = event.turn_output_tokens;
          setTurnOutputTokens((prev) => (nextOut === 0 ? 0 : Math.max(prev, nextOut)));
        }
        if (typeof event.session_total_tokens === 'number') {
          setTokenCount(event.session_total_tokens);
        }
        if (typeof event.is_estimated === 'boolean') {
          setIsTokenEstimated(event.is_estimated);
        }
        if (typeof event.cache_read_tokens === 'number') {
          setCacheReadTokens(event.cache_read_tokens);
        }
        if (typeof event.cache_creation_tokens === 'number') {
          setCacheCreatedTokens(event.cache_creation_tokens);
        }
      } else if (kind === 'confirm_action') {
        const actionTitle = event.action || 'action';
        // Auto-approve if user already chose "Always allow" for this session
        if (
          sessionAllowedActionsRef.current.has('*') ||
          sessionAllowedActionsRef.current.has(actionTitle.toLowerCase())
        ) {
          activeBridge.confirmAction(true, false);
          return;
        }
        setPendingConfirmation({
          action: actionTitle,
          args: event.args || {},
        });
        // Trigger terminal bell & OS desktop notification so user is alerted if away
        notifyUserAttention(
          'Julius Permission Request',
          `Approval needed for: ${actionTitle}`,
          actionTitle
        );
      } else if (kind === 'ask_user_question') {
        setPendingQuestion({
          question: event.question || '',
          options: event.options || [],
          previewOptions: event.previewOptions,
        });
        notifyUserAttention(
          'Julius Input Needed',
          event.question || 'Please select an option'
        );
      } else if (kind === 'done' || kind === 'converse') {
        updateRunningAction('');
        const rawFinal = (kind === 'done' ? event.summary : event.message) || streamingAnswerRef.current;
        const cleanFinal = (rawFinal || '')
          .replace(/<think>[\s\S]*?<\/think>/gi, '')
          .replace(/<thought>[\s\S]*?<\/thought>/gi, '')
          .replace(/<reasoning>[\s\S]*?<\/reasoning>/gi, '')
          .replace(/<\/?(?:think|thought|reasoning)>/gi, '')
          .replace(/^\s*(?:Julius|Assistant):\s*/gmi, '')
          .trim();
        const tools = (event.tools as unknown as ToolExecutionRecord[]) || undefined;
        commitLiveTurnToMessages({ finalText: cleanFinal, eventTools: tools });
        // FIX (Bug 5): Only auto-snap to bottom if user was already at or near
        // the bottom (< 3 lines up). Preserves reading position if user has
        // scrolled back to review earlier output while a task was running.
        setScrollOffset((prev) => (prev < 3 ? 0 : prev));
      } else if (kind === 'plan_approval') {
        const planText = event.plan || 'Implementation plan generated.';
        setPendingQuestion({
          question: `Plan Approval Requested:\n\n${planText}`,
          options: [
            'Approve & Execute Plan',
            'Request Plan Revisions',
            'Cancel Plan',
          ],
        });
      } else if (kind === 'status') {
        const statusMsg = event.status || event.message || '';
        if (statusMsg) {
          showToast(statusMsg);
        }
      } else if (kind === 'finished_failure') {
        const failureSummary = event.summary || 'Task completed with issues.';
        showToast(failureSummary);
        if (!turnCommittedRef.current && (activeThinkingRef.current || activeTurnBlocksRef.current.length > 0 || currentTurnToolsRef.current.length > 0 || streamingAnswerRef.current.trim())) {
          commitLiveTurnToMessages({ isError: true, errorReason: failureSummary });
        }
      } else if (kind === 'error') {
        const errMsg = event.message || 'An error occurred';
        commitLiveTurnToMessages({ isError: true, errorReason: errMsg });
      }
    });

    activeBridge.on('prompt_finished', (payload?: { success?: boolean; cancelled?: boolean; error?: string; stop_reason?: string }) => {
      setIsPromptRunning(false);
      updateRunningAction('');
      const isCancelled = Boolean(payload?.cancelled);
      const hasAssistantText = Boolean(
        streamingAnswerRef.current.trim() ||
        activeTurnBlocksRef.current.some((b) => b.type === 'text' && b.content.trim())
      );
      const missingFinalReport = !turnCommittedRef.current && !isCancelled && !hasAssistantText;
      const stopTag = payload?.stop_reason || (payload?.success === false ? 'error' : 'unknown');
      const missingReportNotice = payload?.error || `Run stopped (${stopTag}) without a final report — press Ctrl+O to inspect steps`;
      const isError = !isCancelled && (Boolean(payload?.error || payload?.success === false) || missingFinalReport);
      if (!turnCommittedRef.current && (
        isCancelled ||
        isError ||
        activeTurnBlocksRef.current.length > 0 ||
        currentTurnToolsRef.current.length > 0 ||
        streamingAnswerRef.current.trim()
      )) {
        commitLiveTurnToMessages({
          isCancelled,
          isError,
          errorReason: isCancelled ? undefined : (missingFinalReport ? missingReportNotice : payload?.error),
        });
      }
      if (isCancelled) {
        showToast('Terminated by user');
      } else if (payload?.error) {
        showToast(`Interrupted: ${payload.error.slice(0, 60)}`);
      } else if (missingFinalReport) {
        showToast(`Run stopped (${stopTag}) without final report`);
      }
      turnCommittedRef.current = false;
      resetLiveTurn();
    });

    activeBridge.on('error', (err: Error) => {
      setIsPromptRunning(false);
      const msg = err?.message || 'Backend IPC error';
      if (!turnCommittedRef.current && (activeThinkingRef.current || activeTurnBlocksRef.current.length > 0 || runningActionRef.current)) {
        commitLiveTurnToMessages({ isError: true, errorReason: msg });
      } else {
        setMessages((prev) => [
          ...prev,
          { id: `ipc_err_${Date.now()}`, role: 'assistant', content: `Backend Error: ${msg}`, timestamp: Date.now(), isError: true, interruptedReason: msg },
        ]);
      }
      showToast('Backend connection error');
    });

    activeBridge.on('close', (code: number | null) => {
      if (!turnCommittedRef.current && (activeThinkingRef.current || activeTurnBlocksRef.current.length > 0 || runningActionRef.current)) {
        commitLiveTurnToMessages({
          isError: true,
          errorReason: `Agent process stopped unexpectedly (exit code ${code ?? 'unknown'}).`,
        });
      }
    });

    activeBridge.on('system_report', (data: { command: string; report: string; toast?: string }) => {
      setMessages((prev) => [
        ...prev,
        {
          id: `sys_${Date.now()}`,
          role: 'assistant',
          content: data.report,
          timestamp: Date.now(),
        },
      ]);
      if (data.toast) {
        showToast(data.toast);
      }
    });

    activeBridge.on('session_cleared', () => {
      sessionAllowedActionsRef.current.clear();
      baselineTokensRef.current = 0;
      setContextTokens(0);
      setTurnOutputTokens(0);
      setTokenCount(0);
      setUploadTokens(0);
      setDownloadTokens(0);
      setIsTokenEstimated(false);
      setCacheReadTokens(0);
      setCacheCreatedTokens(0);
      showToast('Started fresh chat session');
    });

    if (!injectedBridge) {
      activeBridge.start().catch((err: Error) => {
        const msg = err?.message || 'Agent backend process failed to start';
        setMessages((prev) => [
          ...prev,
          {
            id: `startup_err_${Date.now()}`,
            role: 'assistant',
            content: `Backend Startup Error: ${msg}`,
            timestamp: Date.now(),
            isError: true,
            interruptedReason: msg,
          },
        ]);
      });
    }

    return () => {
      if (!injectedBridge) {
        activeBridge.close().catch(() => { });
      }
    };
  }, [injectedBridge, initialModel]);

  // Listen for raw function keys and mouse clicks on stdin
  useEffect(() => {
    if (!stdin) return;
    const handleRawStdin = (chunk: Buffer | string) => {
      const str = chunk.toString();
      // F2 terminal sequences across xterm / linux / macOS Terminal: \x1bOQ, \x1b[12~, \x1b[Q
      if (str === '\x1bOQ' || str === '\x1b[12~' || str === '\x1b[Q') {
        if (!activeModal) {
          setActiveModal('model');
          bridge?.sendCommand({ action: 'get_models' });
        }
        return;
      }

      // F3 terminal sequences for Active Action inspector: \x1bOR, \x1b[13~, \x1b[1;2R, \x1b[13;2~
      if (str === '\x1bOR' || str === '\x1b[13~' || str === '\x1b[1;2R' || str === '\x1b[13;2~') {
        setActiveModal((prev) => (prev === 'action' ? null : 'action'));
        return;
      }

      // Parse SGR and fallback X10 mouse packets (wheel scroll always active + drag-to-select auto-copy)
      const packets = parseMousePackets(chunk);
      if (packets.length > 0) {
        lastMouseSeqTimeRef.current = Date.now();
        let wheelDelta = 0;

        const getCurrentBounds = () => {
          const vb = viewportBoundsRef.current;
          return {
            top: vb.top,
            bottom: vb.bottom,
            left: vb.left,
            right: vb.right,
            visibleStartIndex: visibleStartIndexRef.current,
            lineCount: virtualLinesMetaRef.current.length,
          };
        };

        for (const pkt of packets) {
          if (pkt.kind === 'wheel') {
            wheelDelta += pkt.delta;
            continue;
          }

          if (pkt.kind === 'press' && pkt.button === 0) {
            if (!activeModal) {
              setIsComposerFocused(true);
            }
            const bounds = getCurrentBounds();
            if (activeModal || bounds.lineCount === 0 || pkt.cy > bounds.bottom) {
              dragStateRef.current.isDragging = false;
              clearSelectionHighlight();
              continue;
            }

            const pt = mapTerminalCoordToPoint(pkt.cx, pkt.cy, bounds);
            const now = Date.now();
            const prevClick = dragStateRef.current.lastClickPoint;
            const isMultiClick = Boolean(
              prevClick &&
              now - dragStateRef.current.lastClickTime < DOUBLE_CLICK_MS &&
              prevClick.lineIdx === pt.lineIdx &&
              prevClick.col === pt.col,
            );
            const nextClickCount = isMultiClick ? (dragStateRef.current.clickCount % 3) + 1 : 1;
            dragStateRef.current.lastClickTime = now;
            dragStateRef.current.lastClickPoint = pt;
            dragStateRef.current.clickCount = nextClickCount;

            if (nextClickCount === 2) {
              dragStateRef.current.isDragging = false;
              const lineEntry = virtualLinesMetaRef.current[pt.lineIdx];
              const wordBounds = findWordBoundsAt(lineEntry?.plainText || '', pt.col);
              const range: SelectionRange = {
                start: { lineIdx: pt.lineIdx, col: wordBounds.start },
                end: { lineIdx: pt.lineIdx, col: wordBounds.end },
              };
              const wordText = extractSelectedText(virtualLinesMetaRef.current, range);
              if (wordText) {
                copySelectionText(wordText);
                showToast(formatCopyToast(wordText));
                setSelectionRange(range);
                scheduleSelectionClear();
              } else {
                clearSelectionHighlight();
              }
            } else if (nextClickCount === 3) {
              dragStateRef.current.isDragging = false;
              const lineEntry = virtualLinesMetaRef.current[pt.lineIdx];
              const lineBounds = findFullLineBounds(lineEntry || { plainText: '' });
              const range: SelectionRange = {
                start: { lineIdx: pt.lineIdx, col: lineBounds.start },
                end: { lineIdx: pt.lineIdx, col: lineBounds.end },
              };
              const lineText = extractSelectedText(virtualLinesMetaRef.current, range);
              if (lineText) {
                copySelectionText(lineText);
                showToast(formatCopyToast(lineText));
                setSelectionRange(range);
                scheduleSelectionClear();
              } else {
                clearSelectionHighlight();
              }
            } else {
              dragStateRef.current.isDragging = true;
              dragStateRef.current.anchor = pt;
              dragStateRef.current.focus = pt;
              clearSelectionHighlight();
            }
            continue;
          }

          if (pkt.kind === 'drag' && pkt.button === 0) {
            if (!dragStateRef.current.isDragging || activeModal || !dragStateRef.current.anchor) {
              continue;
            }
            const bounds = getCurrentBounds();
            if (pkt.cy <= bounds.top) {
              adjustScroll(1);
            } else if (pkt.cy >= bounds.bottom) {
              adjustScroll(-1);
            }
            const pt = mapTerminalCoordToPoint(pkt.cx, pkt.cy, bounds);
            dragStateRef.current.focus = pt;
            const norm = normalizeSelectionRange(dragStateRef.current.anchor, pt);
            setSelectionRange(isSelectionEmpty(norm) ? null : norm);
            continue;
          }

          if (pkt.kind === 'release') {
            if (!dragStateRef.current.isDragging) {
              continue;
            }
            dragStateRef.current.isDragging = false;
            const anchor = dragStateRef.current.anchor;
            const bounds = getCurrentBounds();
            if (!anchor || bounds.lineCount === 0) {
              clearSelectionHighlight();
              continue;
            }
            const releasePt = mapTerminalCoordToPoint(pkt.cx, pkt.cy, bounds);
            const focus = dragStateRef.current.focus || releasePt;
            const finalFocus =
              focus.lineIdx !== anchor.lineIdx || focus.col !== anchor.col
                ? (pkt.cy >= bounds.top && pkt.cy <= bounds.bottom ? releasePt : focus)
                : releasePt;
            const range = normalizeSelectionRange(anchor, finalFocus);
            if (!isSelectionEmpty(range)) {
              const selectedText = extractSelectedText(virtualLinesMetaRef.current, range);
              if (selectedText) {
                copySelectionText(selectedText);
                showToast(formatCopyToast(selectedText));
                setSelectionRange(range);
                scheduleSelectionClear();
              } else {
                clearSelectionHighlight();
              }
            } else {
              clearSelectionHighlight();
            }
          }
        }

        if (wheelDelta !== 0) {
          adjustScroll(wheelDelta);
        }
        return;
      }
    };
    stdin.on('data', handleRawStdin);
    return () => {
      stdin.removeListener('data', handleRawStdin);
    };
  }, [stdin, activeModal, dimensions.rows]);

  // Global Keybindings, Shortcuts & Input Management
  useInput((input, key) => {
    // Immediately drop any mouse reporting codes or escape noise (with or without \x1b prefix)
    if (input && (
      /(\x1b)?\[<\d+;\d+;\d+[Mm]/.test(input) ||
      /^\x1b\[M/.test(input) ||
      /^\[<\d+;\d+;\d+[Mm]$/.test(input) ||
      /^<\d+;\d+;\d+[Mm]$/.test(input)
    )) {
      lastMouseSeqTimeRef.current = Date.now();
      return;
    }

    // Ignore split escape codes if mouse sequence occurred in the last 120ms
    if (key.escape && Date.now() - lastMouseSeqTimeRef.current < 120) {
      return;
    }

    // Clear active selection highlight immediately on any non-mouse keypress
    if (selectionClearTimerRef.current) {
      clearSelectionHighlight();
    }

    // If a modal is active, Esc dismisses it and returns focus to composer
    if (activeModal) {
      if (key.escape) {
        setActiveModal(null);
        setIsComposerFocused(true);
      }
      return;
    }

    const isTaskRunning = Boolean(
      runningActionRef.current ||
      activeThinkingRef.current ||
      streamingAnswerRef.current.trim() ||
      activeTurnBlocksRef.current.length > 0
    );

    // Emergency action & task cancellation: Escape or Ctrl+C breaks out of stuck actions instantly
    const isCtrlC = Boolean(key.ctrl && (input?.toLowerCase() === 'c' || input === '\x03'));
    if (isCtrlC && isTaskRunning) {
      cancelActiveTask();
      return;
    }

    // 1. Single-key / Quick Confirmation: Y to allow once, A to allow for session, N to deny, D to toggle diff
    if (pendingConfirmation) {
      const lower = (input || '').toLowerCase();
      const isLinkConfirm = pendingConfirmation.action === 'link_connector' && pendingLinkConfirmRef.current;
      if (lower === 'y' || lower === '1' || key.return) {
        if (isLinkConfirm) {
          const resolver = pendingLinkConfirmRef.current;
          pendingLinkConfirmRef.current = null;
          resolver?.(true);
        } else {
          bridge?.confirmAction(true, false);
        }
        setPendingConfirmation(null);
        setIsConfirmationDiffExpanded(false);
        showToast('Action allowed');
        return;
      }
      if (lower === 'a' || lower === '2') {
        if (isLinkConfirm) {
          const resolver = pendingLinkConfirmRef.current;
          pendingLinkConfirmRef.current = null;
          resolver?.(true);
        } else {
          if (pendingConfirmation?.action) {
            sessionAllowedActionsRef.current.add(pendingConfirmation.action.toLowerCase());
          }
          // Also mark session-wide auto-allow flag for the current session
          sessionAllowedActionsRef.current.add('*');
          bridge?.confirmAction(true, true);
        }
        // Retain active operating mode (e.g. auto, manual) — grant session access without switching to accept mode
        setPendingConfirmation(null);
        setIsConfirmationDiffExpanded(false);
        showToast('Allowed for current session');
        return;
      }
      if (lower === 'n' || lower === '3' || key.escape) {
        if (isLinkConfirm) {
          const resolver = pendingLinkConfirmRef.current;
          pendingLinkConfirmRef.current = null;
          resolver?.(false);
        } else {
          bridge?.confirmAction(false, false);
        }
        setPendingConfirmation(null);
        setIsConfirmationDiffExpanded(false);
        showToast('Action declined');
        return;
      }
      if (lower === 'd') {
        setIsConfirmationDiffExpanded((prev) => !prev);
        return;
      }
    }

    // 2. F2: Model Picker Modal (supports terminal F2 escape sequences)
    if (input === '\x1bOQ' || input === '\x1b[12~' || (key as unknown as Record<string, boolean>).f2) {
      recordShortcutUse('f2_model');
      setActiveModal('model');
      bridge?.sendCommand({ action: 'get_models' });
      return;
    }

    // 3. Ctrl+D: Diff Review Modal
    if (input === '\x04' || (key.ctrl && (input.toLowerCase() === 'd' || input === '\x04'))) {
      setActiveModal('diff');
      return;
    }

    // Shift+Tab: Cycle safe operating modes (only include Accept when launched with --accept)
    const isShiftTab = Boolean(
      (key.shift && ((key as any).tab || input === '\t' || input === '\x09')) ||
      input === '\x1b[Z' ||
      input === '\x1b[1;2Z' ||
      input === '\x1b[27;2;9~' ||
      input === '\x1b[9;2u'
    );
    if (isShiftTab) {
      const MODES: AppMode[] = acceptMode
        ? ['accept', 'manual', 'auto', 'edit', 'plan']
        : ['manual', 'auto', 'edit', 'plan'];
      const MODE_DESCS: Record<AppMode, string> = {
        auto: 'Auto (Autonomous)',
        plan: 'Plan (Read-only Planning)',
        edit: 'Edit (Code Development)',
        accept: 'Accept (Full Access · CLI Flag)',
        manual: 'Manual (Ask Confirmation)',
      };
      setAppMode((prev: AppMode) => {
        const curIdx = MODES.indexOf(prev);
        const nextIdx = curIdx === -1 ? 0 : (curIdx + 1) % MODES.length;
        const nextMode = MODES[nextIdx] || 'manual';
        bridge?.setMode(nextMode);
        showToast(`Mode: ${MODE_DESCS[nextMode]}`);
        return nextMode;
      });
      return;
    }

    // 4. Ctrl+Y: Copy last assistant answer to clipboard
    if (input === '\x19' || (key.ctrl && (input.toLowerCase() === 'y' || input === '\x19'))) {
      recordShortcutUse('ctrl_y');
      const textToCopy = lastAssistantAnswerRef.current;
      if (textToCopy) {
        if (copyToClipboard(textToCopy)) {
          showToast(`Copied ${textToCopy.length} characters`);
        } else {
          showToast('Failed to copy to clipboard');
        }
      } else {
        showToast('Nothing to copy yet');
      }
      return;
    }

    // 6a. Ctrl+O: Tier 1 — Toggle Full Steps, Tools & Edited-File Diffs Panel
    if (
      input === '\x0f' ||
      input === '\x1b[111;5u' ||
      input === '\x1b[27;5;111~' ||
      (key.ctrl && (input?.toLowerCase() === 'o' || input === '\x0f'))
    ) {
      recordShortcutUse('ctrl_o');
      setIsStepsPanelOpen((prev) => {
        const next = !prev;
        if (!next) {
          setScrollOffset((cur) => Math.min(cur, maxScrollOffsetRef.current));
        }
        return next;
      });
      return;
    }

    // 6b. Ctrl+T: Tier 2 — Toggle Inner Thinking Prose (works in both collapsed live run & Ctrl+O panel)
    if (
      input === '\x14' ||
      input === '\x1b[116;5u' ||
      input === '\x1b[27;5;116~' ||
      (key.ctrl && (input?.toLowerCase() === 't' || input === '\x14'))
    ) {
      recordShortcutUse('ctrl_t');
      setIsThinkingTextOpen((prev) => {
        const next = !prev;
        if (!next) {
          setScrollOffset((cur) => Math.min(cur, maxScrollOffsetRef.current));
        }
        return next;
      });
      return;
    }

    // 8. Ctrl+L: Clear screen & redraw terminal buffer cleanly
    if (input === '\x0c' || (key.ctrl && (input.toLowerCase() === 'l' || input === '\x0c'))) {
      if (process.stdout.isTTY) {
        process.stdout.write('\x1b[H\x1b[2J');
      }
      setDimensions({
        columns: process.stdout.columns || 80,
        rows: process.stdout.rows || 24,
      });
      return;
    }

    // 9. Viewport Conversation Scrolling: PageUp, PageDown, Home, End
    if (key.pageUp || input === '\x1b[5~' || input === '\x1b[5;2~') {
      adjustScroll(4);
      return;
    }
    if (key.pageDown || input === '\x1b[6~' || input === '\x1b[6;2~') {
      adjustScroll(-4);
      return;
    }
    if (input === '\x1b[H' || input === '\x1b[1~' || (key as unknown as Record<string, boolean>).home) {
      adjustScroll(maxScrollOffsetRef.current);
      return;
    }
    if (input === '\x1b[F' || input === '\x1b[4~' || (key as unknown as Record<string, boolean>).end) {
      setScrollOffset(0);
      return;
    }

    // 10. Esc: If slash suggestion menu is open, let Composer close it without touching running tasks/attachments
    if (key.escape) {
      const slashMenuOpen =
        !pendingConfirmation &&
        !pendingQuestion &&
        !isCommandMenuDismissed &&
        query.startsWith('/') &&
        !query.includes(' ') &&
        getFilteredCommands(query).length > 0;
      if (slashMenuOpen) {
        return;
      }
      if (pendingConfirmation) {
        if (pendingConfirmation.action === 'link_connector' && pendingLinkConfirmRef.current) {
          const resolver = pendingLinkConfirmRef.current;
          pendingLinkConfirmRef.current = null;
          resolver?.(false);
        } else {
          bridge?.confirmAction(false);
        }
        setPendingConfirmation(null);
      } else if (pendingQuestion) {
        bridge?.answerQuestion('User cancelled.');
        setPendingQuestion(null);
      } else if (pendingAttachments.length > 0) {
        setPendingAttachments([]);
      } else if (isTaskRunning) {
        cancelActiveTask();
      }
      return;
    }
  }, { isActive: !activeModal });

  const handlePromptSubmit = async (prompt: string, attachments?: AttachmentItem[]) => {
    const trimmed = prompt.trim();
    const effectiveAttachments = attachments || (pendingAttachments.length > 0 ? pendingAttachments : undefined);
    if (!trimmed && (!effectiveAttachments || effectiveAttachments.length === 0)) return;
    setScrollOffset(0);

    // Check for client-side slash commands (with smart prefix and two-word matching)
    if (trimmed.startsWith('/')) {
      const spaceIdx = trimmed.indexOf(' ');
      const rawCmd = (spaceIdx === -1 ? trimmed : trimmed.slice(0, spaceIdx)).toLowerCase();
      const arg = spaceIdx === -1 ? '' : trimmed.slice(spaceIdx + 1).trim();

      // Helper to match exact command or prefix of at least 2 characters (e.g. /he -> /help, /pl -> /plan)
      const matchesCmd = (target: string, aliases: string[] = []): boolean => {
        if (rawCmd === target || aliases.includes(rawCmd)) return true;
        if (rawCmd.length >= 2 && target.startsWith(rawCmd)) return true;
        return aliases.some((a) => a.length >= 2 && a.startsWith(rawCmd));
      };

      if (matchesCmd('/help', ['/h', '/?'])) {
        setActiveModal('help');
        return;
      }

      if (matchesCmd('/agent', ['/ag'])) {
        setActiveModal('agent');
        return;
      }

      if (matchesCmd('/model', ['/m', '/mo', '/mod'])) {
        if (arg && bridge) {
          await bridge.switchModel(arg);
        } else {
          setActiveModal('model');
          bridge?.sendCommand({ action: 'get_models' });
        }
        return;
      }

      if (matchesCmd('/link', ['/lnk'])) {
        const tokens = arg.trim().split(/\s+/).filter(Boolean);
        const yesFlag = tokens.includes('-y') || tokens.includes('--yes');
        const target = tokens.filter((t) => t !== '-y' && t !== '--yes').join(' ');
        if (!target) {
          setMessages((prev) => [
            ...prev,
            {
              id: `sys_${Date.now()}`,
              role: 'assistant',
              content: 'Usage: `/link <connector|url|path> [-y]` · `/links` · `/unlink <id>`',
              timestamp: Date.now(),
            },
          ]);
          return;
        }
        if (target === 'list') {
          setMessages((prev) => [
            ...prev,
            { id: `sys_${Date.now()}`, role: 'assistant', content: formatInstalledConnectorsReport(), timestamp: Date.now() },
          ]);
          return;
        }
        showToast(`Linking ${target}...`);
        try {
          const installed = await linkConnector(target, {
            yes: yesFlag,
            onConfirm: async (manifest, matchNote) => {
              if (yesFlag) return true;
              const summary = `${matchNote ? `${matchNote}\n` : ''}${formatTrustSummary(manifest)}`;
              setMessages((prev) => [
                ...prev,
                {
                  id: `sys_${Date.now()}`,
                  role: 'assistant',
                  content: `${summary}\n\nConfirm installation? Press **Y** to install or **N** to cancel.`,
                  timestamp: Date.now(),
                },
              ]);
              return await new Promise<boolean>((resolveConfirm) => {
                pendingLinkConfirmRef.current = resolveConfirm;
                setPendingConfirmation({
                  action: 'link_connector',
                  args: {
                    connector: manifest.id,
                    version: manifest.version,
                    trust_tier: manifest.trust_tier,
                    permissions: manifest.permissions,
                  },
                });
              });
            },
          });
          bridge?.reloadConnectors();
          setMessages((prev) => [
            ...prev,
            {
              id: `sys_${Date.now()}`,
              role: 'assistant',
              content: `✓ Linked **${installed.record.id}** v${installed.record.version} (${installed.record.kind})`,
              timestamp: Date.now(),
            },
          ]);
          showToast(`Linked ${installed.record.id} v${installed.record.version}`);
        } catch (err) {
          setMessages((prev) => [
            ...prev,
            {
              id: `sys_${Date.now()}`,
              role: 'assistant',
              content: `✗ Connector link failed: ${(err as Error).message}`,
              timestamp: Date.now(),
            },
          ]);
          showToast('Connector link cancelled or failed');
        }
        return;
      }

      if (matchesCmd('/unlink')) {
        const cid = arg.trim();
        if (!cid) {
          showToast('Usage: /unlink <connector-id>');
          return;
        }
        const removed = unlinkConnector(cid);
        if (removed) {
          bridge?.reloadConnectors();
          setMessages((prev) => [
            ...prev,
            { id: `sys_${Date.now()}`, role: 'assistant', content: `✓ Unlinked **${cid}**`, timestamp: Date.now() },
          ]);
          showToast(`Unlinked ${cid}`);
        } else {
          setMessages((prev) => [
            ...prev,
            { id: `sys_${Date.now()}`, role: 'assistant', content: `Connector \`${cid}\` is not installed.`, timestamp: Date.now() },
          ]);
        }
        return;
      }

      if (matchesCmd('/links')) {
        setMessages((prev) => [
          ...prev,
          { id: `sys_${Date.now()}`, role: 'assistant', content: formatInstalledConnectorsReport(), timestamp: Date.now() },
        ]);
        return;
      }

      if (matchesCmd('/diff', ['/d', '/dif', '/changes'])) {
        setActiveModal('diff');
        return;
      }

      if (matchesCmd('/think', ['/t', '/th'])) {
        setIsThinkingTextOpen((prev) => !prev);
        return;
      }

      if (matchesCmd('/hints', ['/hint'])) {
        const modeArg = arg.toLowerCase();
        let nextMode: ShortcutHintsOverride;
        if (modeArg === 'show' || modeArg === 'on') {
          nextMode = 'show';
        } else if (modeArg === 'hide' || modeArg === 'off') {
          nextMode = 'hide';
        } else if (modeArg === 'auto') {
          nextMode = 'auto';
        } else {
          nextMode = showHints ? 'hide' : 'show';
        }
        const updatedPrefs = saveShortcutHintsOverride(nextMode);
        setUserPrefs(updatedPrefs);
        const label =
          nextMode === 'show'
            ? 'Shortcut hints: Always shown'
            : nextMode === 'hide'
              ? 'Shortcut hints: Hidden'
              : 'Shortcut hints: Auto (30-day onboarding)';
        showToast(label);
        return;
      }

      if (matchesCmd('/clear', ['/c', '/new', '/ne', '/reset'])) {
        sessionAllowedActionsRef.current.clear();
        turnCommittedRef.current = false;
        resetLiveTurn();
        setMessages([]);
        setUploadTokens(0);
        setDownloadTokens(0);
        setTokenCount(0);
        baselineTokensRef.current = 0;
        setContextTokens(0);
        setTurnOutputTokens(0);
        setIsTokenEstimated(false);
        setCacheReadTokens(0);
        setCacheCreatedTokens(0);
        bridge?.clearSession();
        showToast('Started fresh chat session');
        return;
      }


      if (matchesCmd('/goal', ['/g'])) {
        if (!arg) {
          showToast('Usage: /goal <project objective or milestone>');
          return;
        }
        const userMsg: MessageRecord = {
          id: `usr_${Date.now()}`,
          role: 'user',
          content: `/goal ${arg}`,
          timestamp: Date.now(),
        };
        setMessages((prev) => [...prev, userMsg]);
        turnCommittedRef.current = false;
        resetLiveTurn();
        updateActiveThinking(() => ({
          label: 'Setting Goal',
          fullThought: '',
          thoughts: [],
          workingSteps: [],
          isRunning: true,
        }));
        try {
          if (!bridge?.isConnected()) {
            throw new Error('IPC Bridge is not connected to Python backend');
          }
          bridge?.submitPrompt(`/goal ${arg}`);
        } catch (err) {
          commitLiveTurnToMessages({ isError: true, errorReason: (err as Error).message });
        }
        return;
      }

      if (matchesCmd('/teamwork', ['/tw', '/team'])) {
        if (!arg) {
          showToast('Usage: /teamwork <task or workflow to delegate>');
          return;
        }
        const userMsg: MessageRecord = {
          id: `usr_${Date.now()}`,
          role: 'user',
          content: `/teamwork ${arg}`,
          timestamp: Date.now(),
        };
        setMessages((prev) => [...prev, userMsg]);
        turnCommittedRef.current = false;
        resetLiveTurn();
        updateActiveThinking(() => ({
          label: 'Coordinating Teamwork',
          fullThought: '',
          thoughts: [],
          workingSteps: [],
          isRunning: true,
        }));
        try {
          if (!bridge?.isConnected()) {
            throw new Error('IPC Bridge is not connected to Python backend');
          }
          bridge?.submitPrompt(`/teamwork ${arg}`);
        } catch (err) {
          commitLiveTurnToMessages({ isError: true, errorReason: (err as Error).message });
        }
        return;
      }

      if (matchesCmd('/plan', ['/p', '/pl'])) {
        if (!arg) {
          setAppMode('plan');
          bridge?.setMode('plan');
          showToast('Mode: PLAN (Read-only planning)');
          return;
        }
        // Execute prompt in plan mode
        const userMsg: MessageRecord = {
          id: `usr_${Date.now()}`,
          role: 'user',
          content: `/plan ${arg}`,
          timestamp: Date.now(),
        };
        setMessages((prev) => [...prev, userMsg]);
        turnCommittedRef.current = false;
        resetLiveTurn();
        updateActiveThinking(() => ({
          label: 'Planning',
          fullThought: '',
          thoughts: [],
          workingSteps: [],
          isRunning: true,
        }));
        try {
          if (!bridge?.isConnected()) {
            throw new Error('IPC Bridge is not connected to Python backend');
          }
          bridge?.submitPrompt(`/plan ${arg}`);
        } catch (err) {
          commitLiveTurnToMessages({ isError: true, errorReason: (err as Error).message });
        }
        return;
      }

      if (matchesCmd('/act')) {
        if (!arg) {
          showToast('Usage: /act <task description>');
          return;
        }
        const userMsg: MessageRecord = {
          id: `usr_${Date.now()}`,
          role: 'user',
          content: arg,
          timestamp: Date.now(),
        };
        setMessages((prev) => [...prev, userMsg]);
        turnCommittedRef.current = false;
        resetLiveTurn();
        updateActiveThinking(() => ({
          label: '',
          fullThought: '',
          thoughts: [],
          workingSteps: [],
          isRunning: true,
        }));
        try {
          if (!bridge?.isConnected()) {
            throw new Error('IPC Bridge is not connected to Python backend');
          }
          bridge?.submitPrompt(arg);
        } catch (err) {
          commitLiveTurnToMessages({ isError: true, errorReason: (err as Error).message });
        }
        return;
      }

      if (matchesCmd('/undo', ['/u'])) {
        bridge?.undo();
        return;
      }

      if (matchesCmd('/doctor', ['/doc'])) {
        bridge?.doctor();
        return;
      }

      if (matchesCmd('/context', ['/ctx', '/con'])) {
        bridge?.context();
        return;
      }

      if (matchesCmd('/cost')) {
        bridge?.cost();
        return;
      }

      if (matchesCmd('/compact', ['/comp'])) {
        bridge?.compact();
        return;
      }

      if (matchesCmd('/status', ['/vitals', '/vital', '/stat'])) {
        bridge?.sendCommand({ action: 'vitals' });
        return;
      }

      if (matchesCmd('/alerts', ['/alert', '/proactive'])) {
        bridge?.sendCommand({ action: 'alerts' });
        return;
      }

      if (matchesCmd('/wait', ['/w', '/task-wait'])) {
        showToast('Waiting for background job...');
        bridge?.taskWait(arg || undefined);
        return;
      }

      if (matchesCmd('/theme')) {
        setIsDarkTheme((prev) => !prev);
        showToast('Theme toggled');
        return;
      }

      if (matchesCmd('/exit', ['/quit', '/q', '/ex'])) {
        await bridge?.close();
        exit();
        return;
      }
    }

    // If awaiting question clarification, send as answer
    if (pendingQuestion) {
      setMessages((prev) => [
        ...prev,
        {
          id: `usr_${Date.now()}`,
          role: 'user',
          content: trimmed,
          timestamp: Date.now(),
        },
      ]);
      bridge?.answerQuestion(trimmed);
      setPendingQuestion(null);
      return;
    }

    // Mount user message
    const userMsg: MessageRecord = {
      id: `usr_${Date.now()}`,
      role: 'user',
      content: trimmed || (effectiveAttachments?.some((a) => a.type === 'image') ? 'Please inspect and analyze this attached image.' : 'Please inspect and analyze the attached item(s).'),
      attachments: effectiveAttachments && effectiveAttachments.length > 0 ? [...effectiveAttachments] : undefined,
      timestamp: Date.now(),
    };
    setMessages((prev) => [...prev, userMsg]);
    setPendingAttachments([]);
    turnCommittedRef.current = false;
    resetLiveTurn();
    updateActiveThinking(() => ({
      label: 'Thinking',
      fullThought: '',
      thoughts: [],
      workingSteps: [],
      isRunning: true,
    }));

    // Dispatch to Python backend via IPC bridge
    setIsPromptRunning(true);
    setTurnOutputTokens(0);
    setIsTokenEstimated(false);
    try {
      if (!bridge?.isConnected()) {
        throw new Error('IPC Bridge is not connected to Python backend');
      }
      bridge?.submitPrompt(userMsg.content, userMsg.attachments);
    } catch (err) {
      setIsPromptRunning(false);
      commitLiveTurnToMessages({ isError: true, errorReason: (err as Error).message });
    }
  };

  // Guard: Window too small overlay (< 60 columns or < 16 rows)
  if (dimensions.columns < 60 || dimensions.rows < 16) {
    return (
      <Box
        flexDirection="column"
        width="100%"
        height={dimensions.rows}
        alignItems="center"
        justifyContent="center"
      >
        <Text bold color={theme.accent}>
          Please enlarge your terminal window to continue with Julius.
        </Text>
        <Box marginTop={1}>
          <Text color={theme.text_faint}>
            Current: {dimensions.columns}×{dimensions.rows} (Minimum required: 60×16)
          </Text>
        </Box>
      </Box>
    );
  }

  const hasStarted = messages.length > 0 || Boolean(activeThinking) || Boolean(streamingAnswer);
  const pad = dimensions.columns < 80 ? 1 : (dimensions.columns < 120 ? 1 : (dimensions.columns >= 160 ? 4 : 2));
  const hMargin = dimensions.columns < 80 ? 1 : (dimensions.columns < 110 ? 2 : 4);
  // Indent all output (agent response, thinking panel, tool summary) by 1 tab space (4 columns)
  // to clearly define Question (Input) vs Answer (Output)
  const outputMargin = hMargin + 4;

  return (
    <Box
      flexDirection="column"
      width={dimensions.columns}
      height={dimensions.rows}
      paddingLeft={pad}
      paddingRight={pad}
      justifyContent="space-between"
    >
      {/* 1. Main Viewport Area: Takes all available height above bottom composer */}
      <Box
        flexDirection="column"
        flexGrow={1}
        justifyContent="flex-start"
      >
        {/* When a modal is open, show Top-Left Header above the modal dialog */}
        {activeModal && (
          <Box flexShrink={0}>
            <WelcomeView
              showSubtitle={false}
              theme={theme}
              columns={dimensions.columns}
              rows={dimensions.rows}
              activeModel={activeModel}
              appMode={appMode}
              cwd={workspaceDir}
            />
          </Box>
        )}

        {/* Modals & Overlays: Rendered STRICTLY AFTER (BELOW) THE TOP HEADER */}
        {activeModal === 'model' && (
          <Box flexDirection="column" alignItems="center" marginTop={0} marginBottom={1}>
            <ModelPickerModal
              models={availableModels}
              activeModel={activeModel}
              activeEffort={effortLevel}
              columns={dimensions.columns}
              rows={dimensions.rows}
              onSelect={async (modelId, effort) => {
                setActiveModal(null);
                setIsComposerFocused(true);
                if (effort) {
                  setEffortLevel(effort);
                  saveSavedEffortLevel(effort);
                }
                if (modelId) {
                  saveLastUsedModel(modelId);
                  if (bridge) {
                    await bridge.switchModel(modelId);
                  }
                }
              }}
              onClose={() => {
                setActiveModal(null);
                setIsComposerFocused(true);
              }}
              theme={theme}
            />
          </Box>
        )}

        {activeModal === 'agent' && (
          <Box flexDirection="column" alignItems="center" marginTop={0} marginBottom={1}>
            <AgentPickerModal
              columns={dimensions.columns}
              rows={dimensions.rows}
              onSelect={(mode) => {
                setActiveModal(null);
                setIsComposerFocused(true);
                if (bridge) {
                  bridge.setMode(mode);
                }
              }}
              onClose={() => {
                setActiveModal(null);
                setIsComposerFocused(true);
              }}
              theme={theme}
            />
          </Box>
        )}

        {activeModal === 'help' && (
          <Box flexDirection="column" alignItems="center" marginTop={0} marginBottom={1}>
            <HelpModal
              columns={dimensions.columns}
              rows={dimensions.rows}
              onClose={() => {
                setActiveModal(null);
                setIsComposerFocused(true);
              }}
              theme={theme}
            />
          </Box>
        )}

        {activeModal === 'diff' && (
          <Box flexDirection="column" alignItems="center" marginTop={0} marginBottom={1}>
            <DiffReviewModal
              columns={dimensions.columns}
              rows={dimensions.rows}
              onClose={() => {
                setActiveModal(null);
                setIsComposerFocused(true);
              }}
              theme={theme}
            />
          </Box>
        )}

        {/* Conversation Stream: Displayed when no modal is open */}
        {!activeModal && (
          <Box flexDirection="column" flexGrow={1}>
            {(() => {
              const confirmationRows = pendingConfirmation ? 2 : (pendingQuestion ? 10 : 0);
              const toastRows = toastMessage ? 1 : 0;
              const attachmentRows = pendingAttachments.length > 0 ? 1 : 0;
              const matchedSuggestionCount =
                !isCommandMenuDismissed && query.startsWith('/') && !query.includes(' ')
                  ? Math.min(8, getFilteredCommands(query).length)
                  : 0;
              const suggestionRows = matchedSuggestionCount > 0 ? matchedSuggestionCount + 1 : 0;
              const footerRows = 6 + confirmationRows + suggestionRows + toastRows + attachmentRows;
              const maxViewportRows = Math.max(4, dimensions.rows - footerRows);

              viewportBoundsRef.current = {
                top: 1,
                bottom: maxViewportRows,
                left: 1 + pad,
                right: Math.max(1 + pad, dimensions.columns - pad),
              };

              return (
                <VirtualConversationView
                  messages={messages}
                  activeThinking={activeThinking}
                  runningAction={runningAction}
                  streamingAnswer={streamingAnswer}
                  currentTurnTools={currentTurnTools}
                  activeTurnBlocks={activeTurnBlocks}
                  isStepsPanelOpen={isStepsPanelOpen}
                  isThinkingTextOpen={isThinkingTextOpen}
                  showHints={showHints}
                  selectionRange={selectionRange}
                  virtualLinesMetaRef={virtualLinesMetaRef}
                  visibleStartIndexRef={visibleStartIndexRef}
                  onToggleThinking={() => setIsThinkingTextOpen((p) => !p)}
                  onToggleTools={() => setIsStepsPanelOpen((p) => !p)}
                  onToggleTranscript={() => setIsStepsPanelOpen((p) => !p)}
                  scrollOffset={scrollOffset}
                  maxScrollRef={maxScrollOffsetRef}
                  viewportHeight={maxViewportRows}
                  columns={dimensions.columns}
                  theme={theme}
                  horizontalMargin={hMargin}
                  activeModel={activeModel}
                  appMode={appMode}
                  workspaceDir={workspaceDir}
                  pendingConfirmation={pendingConfirmation}
                  isConfirmationDiffExpanded={isConfirmationDiffExpanded}
                />
              );
            })()}
          </Box>
        )}
      </Box>

      {/* 2. Bottom Anchored Controls (Always resting at the very bottom of the terminal window) */}
      <Box flexDirection="column" flexShrink={0}>
        {/* Minimal inline Confirmation Prompt directly above input box */}
        {pendingConfirmation && (
          <Box width="100%" flexShrink={0} marginBottom={0} paddingLeft={1}>
            <ConfirmationDialog
              actionName={pendingConfirmation.action}
              args={pendingConfirmation.args}
              isDiffExpanded={isConfirmationDiffExpanded}
              onToggleDiff={() => setIsConfirmationDiffExpanded((prev) => !prev)}
              theme={theme}
              columns={dimensions.columns}
            />
          </Box>
        )}

        {/* Active Clarification Question Dialog */}
        {pendingQuestion && (
          <Box flexShrink={0} marginBottom={1}>
            <QuestionDialog
              question={pendingQuestion.question}
              options={pendingQuestion.options}
              previewOptions={pendingQuestion.previewOptions}
              onSelectOption={(chosen) => {
                const answer = typeof chosen === 'string' ? chosen : chosen.label;
                if (bridge) {
                  bridge.sendInput(answer);
                }
                setPendingQuestion(null);
              }}
              theme={theme}
              columns={dimensions.columns}
            />
          </Box>
        )}

        {/* Plain status notification directly above input box */}
        {!activeModal && <ToastNotification message={toastMessage} theme={theme} />}

        {/* Suggestions popup directly above Composer */}
        {!activeModal && !pendingConfirmation && !pendingQuestion && !isCommandMenuDismissed && (
          <CommandSuggestions query={query} selectedIndex={selectedCommandIndex} theme={theme} />
        )}

        {/* Minimalist plain-text Attachment Tags directly above Composer */}
        {pendingAttachments.length > 0 && !activeModal && !pendingConfirmation && (
          <Box width="100%" paddingLeft={1} marginBottom={0}>
            <DroppedAttachmentCard
              attachments={pendingAttachments}
              theme={theme}
              columns={dimensions.columns}
            />
          </Box>
        )}

        {/* Composer Input with uniform thin border and 1-column margin */}
        <Box width="100%" paddingLeft={1} paddingRight={1}>
          <Composer
            onSubmit={handlePromptSubmit}
            attachments={pendingAttachments}
            onAttachmentsChange={setPendingAttachments}
            selectedCommandIndex={selectedCommandIndex}
            onSelectedCommandIndexChange={setSelectedCommandIndex}
            isCommandMenuDismissed={isCommandMenuDismissed}
            onCommandMenuDismissedChange={setIsCommandMenuDismissed}
            onChange={(val) => {
              if (scrollOffset > 0) {
                setScrollOffset(0);
              }
              if (val.startsWith('/')) {
                setQuery(val);
              } else if (query) {
                setQuery('');
              }
            }}
            onScroll={(delta) => adjustScroll(delta)}
            isFocused={isComposerFocused && !activeModal && !pendingConfirmation}
            isWorking={Boolean(isPromptRunning || runningAction || (activeThinking && activeThinking.isRunning) || streamingAnswer.trim())}
            contextTokens={contextTokens}
            turnOutputTokens={turnOutputTokens}
            tokenCount={tokenCount}
            uploadTokens={uploadTokens}
            downloadTokens={downloadTokens}
            isTokenEstimated={isTokenEstimated}
            columns={dimensions.columns}
            rows={dimensions.rows}
            placeholder={
              pendingConfirmation
                ? 'Press Y to allow, A for session, N to deny...'
                : pendingQuestion
                  ? 'Type your answer or option number...'
                  : 'Ask Julius anything'
            }
            theme={theme}
          />
        </Box>

        {/* Single-line Status Telemetry without / for comm... placeholder */}
        <StatusLine
          columns={dimensions.columns}
          appMode={appMode}
          effortLevel={effortLevel}
          contextGauge={
            contextTokens > 0
              ? {
                  current_tokens: contextTokens,
                  max_tokens: maxContextTokens,
                  percentage: maxContextTokens > 0 ? (contextTokens / maxContextTokens) * 100 : 0,
                  is_warm: cacheReadTokens > 0,
                  cache_read: cacheReadTokens,
                  cache_created: cacheCreatedTokens,
                  is_estimated: isTokenEstimated,
                }
              : undefined
          }
          hintText=""
          runningText={runningAction}
          isDimmed={isDimmed}
          showHints={showHints}
          theme={theme}
        />
      </Box>
    </Box>
  );
};
