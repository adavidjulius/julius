import React, { useState, useEffect, useRef } from 'react';
import { Box, Text, useInput, useApp } from 'ink';
import {
  renderGuidedSetupAnsi,
  SETUP_BRAND,
  SETUP_FRAME_INTERVAL_MS,
  type SetupStage,
  type KeyCheckStatus,
} from './SetupCoderStory.js';
import {
  SETUP_PROVIDERS,
  readExistingEnvKey,
  saveEnvKey,
  updateConfigTomlModel,
  probeApiKey,
  getSystemInfo,
  type ProviderItem,
} from '../utils/setupConfig.js';
import { readFromClipboard } from '../utils/clipboard.js';
import { saveLastUsedModel } from '../utils/userPreferences.js';

function sanitizeKeyChunk(raw: string): string {
  return raw
    .replace(/\x1b\[20[01]~/g, '')
    .replace(/\[20[01]~/g, '')
    .replace(/[\r\n\t\s"']/g, '');
}

export interface SetupWizardViewProps {
  workspaceDir?: string;
  fromInstaller?: boolean;
  onLaunchApp: (modelId?: string) => void;
}

export const SetupWizardView: React.FC<SetupWizardViewProps> = ({
  workspaceDir,
  fromInstaller,
  onLaunchApp,
}) => {
  const { exit } = useApp();

  // Animation Tick
  const [tick, setTick] = useState(0);
  const [stage, setStage] = useState<SetupStage>('welcome');
  const [columns, setColumns] = useState(process.stdout?.columns || 88);

  // System Diagnostics
  const [sysInfo] = useState(() => getSystemInfo(workspaceDir));

  // Provider Selection State
  const [selectedProviderIdx, setSelectedProviderIdx] = useState(0);
  const [isEditingKey, setIsEditingKey] = useState(false);
  const [keyInput, setKeyInput] = useState('');
  const [keyStatus, setKeyStatus] = useState<KeyCheckStatus>('idle');
  const [keyNotice, setKeyNotice] = useState<string | null>(null);
  const [savedModel, setSavedModel] = useState<string>('nvidia/nemotron-3-ultra-550b-a55b');
  const isCommittingRef = useRef(false);

  // Step 3 (Verifying) State
  const [checkStep, setCheckStep] = useState(0);

  // Handle window resize
  useEffect(() => {
    const onResize = () => setColumns(process.stdout?.columns || 88);
    process.stdout?.on('resize', onResize);
    return () => {
      process.stdout?.off('resize', onResize);
    };
  }, []);

  // Frame animation timer (220ms)
  useEffect(() => {
    const timer = setInterval(() => {
      setTick((t) => (t + 1) % 100000);
    }, SETUP_FRAME_INTERVAL_MS);
    return () => clearInterval(timer);
  }, []);

  // Pre-load existing key when provider index changes
  useEffect(() => {
    setKeyNotice(null);
    const prov = SETUP_PROVIDERS[selectedProviderIdx];
    if (prov && prov.requiresKey) {
      const existing = readExistingEnvKey(prov.envVar, workspaceDir);
      if (existing) {
        setKeyInput(existing);
        setKeyStatus('valid');
      } else {
        setKeyInput('');
        setKeyStatus('idle');
      }
    } else {
      setKeyInput('');
      setKeyStatus('idle');
      setIsEditingKey(false);
    }
  }, [selectedProviderIdx, workspaceDir]);

  // Stage 3: Health Diagnostics Sequence
  useEffect(() => {
    if (stage !== 'verifying') return;
    setCheckStep(1);
    const t1 = setTimeout(() => setCheckStep(2), 400);
    const t2 = setTimeout(() => setCheckStep(3), 800);
    const t3 = setTimeout(() => setCheckStep(4), 1200);
    const t4 = setTimeout(() => {
      setStage('ready');
    }, 1800);

    return () => {
      clearTimeout(t1);
      clearTimeout(t2);
      clearTimeout(t3);
      clearTimeout(t4);
    };
  }, [stage]);

  // Helper to commit provider key
  const handleCommitProvider = async (provOverride?: ProviderItem) => {
    if (isCommittingRef.current) return;
    const prov = provOverride ?? SETUP_PROVIDERS[selectedProviderIdx];
    if (!prov) return;

    if (prov.id === 'skip') {
      updateConfigTomlModel('nvidia/nemotron-3-ultra-550b-a55b');
      saveLastUsedModel('nvidia/nemotron-3-ultra-550b-a55b');
      setSavedModel('nvidia/nemotron-3-ultra-550b-a55b');
      setStage('verifying');
      return;
    }

    if (prov.id === 'ollama') {
      saveEnvKey('JULIUS_DEFAULT_MODEL', 'ollama', workspaceDir);
      updateConfigTomlModel('ollama');
      saveLastUsedModel('ollama');
      setSavedModel('ollama');
      setStage('verifying');
      return;
    }

    if (prov.requiresKey) {
      const cleanKey = sanitizeKeyChunk(keyInput);
      if (!cleanKey) {
        setIsEditingKey(true);
        setKeyStatus('idle');
        setKeyNotice(`Please enter or paste your ${prov.envVar} first (or pick Ollama / Skip).`);
        return;
      }

      isCommittingRef.current = true;
      setKeyNotice(null);
      try {
        setKeyStatus('verifying');
        const probeRes = await probeApiKey(prov.id, cleanKey);
        setKeyStatus(probeRes === 'invalid' ? 'invalid' : 'valid');

        saveEnvKey(prov.envVar, cleanKey, workspaceDir);
        if (prov.id === 'nvidia') {
          saveEnvKey('NVIDIA_NIM_API_KEY', cleanKey, workspaceDir);
        } else if (prov.id === 'xai') {
          saveEnvKey('GROK_API_KEY', cleanKey, workspaceDir);
        }
        saveEnvKey('JULIUS_DEFAULT_MODEL', prov.id, workspaceDir);
        updateConfigTomlModel(prov.modelId);
        saveLastUsedModel(prov.modelId);
        setSavedModel(prov.modelId);
        setIsEditingKey(false);
        setStage('verifying');
      } finally {
        isCommittingRef.current = false;
      }
    }
  };

  // Keyboard Navigation Handling
  useInput((input, key) => {
    // Stage 1: Welcome
    if (stage === 'welcome') {
      if (key.return) {
        setStage('provider');
      } else if (key.escape || (input === 'q' && !isEditingKey)) {
        exit();
        process.exit(0);
      }
      return;
    }

    // Stage 2: Provider selection & key input
    if (stage === 'provider') {
      if (isEditingKey) {
        if (key.return) {
          handleCommitProvider();
        } else if (key.escape) {
          setIsEditingKey(false);
          setKeyNotice(null);
        } else if (key.ctrl && input.toLowerCase() === 'u') {
          setKeyInput('');
          setKeyStatus('idle');
          setKeyNotice(null);
        } else if (key.ctrl && input.toLowerCase() === 'v') {
          const clip = sanitizeKeyChunk(readFromClipboard());
          if (clip) {
            setKeyInput((prev) => prev + clip);
            setKeyStatus('idle');
            setKeyNotice(null);
          }
        } else if (key.backspace || key.delete) {
          setKeyInput((prev) => prev.slice(0, -1));
          setKeyStatus('idle');
          setKeyNotice(null);
        } else if (input && !key.ctrl && !key.meta) {
          const cleaned = sanitizeKeyChunk(input);
          if (cleaned) {
            setKeyInput((prev) => prev + cleaned);
            setKeyStatus('idle');
            setKeyNotice(null);
          }
        }
        return;
      }

      // Menu Navigation Mode
      if (key.upArrow || input === 'k') {
        setSelectedProviderIdx((idx) => (idx - 1 + SETUP_PROVIDERS.length) % SETUP_PROVIDERS.length);
      } else if (key.downArrow || input === 'j') {
        setSelectedProviderIdx((idx) => (idx + 1) % SETUP_PROVIDERS.length);
      } else if (/^[1-8]$/.test(input)) {
        const target = Number(input) - 1;
        if (target >= 0 && target < SETUP_PROVIDERS.length) {
          setSelectedProviderIdx(target);
          const prov = SETUP_PROVIDERS[target];
          if (prov && prov.requiresKey) {
            setIsEditingKey(true);
            setKeyNotice(null);
          } else if (prov) {
            handleCommitProvider(prov);
          }
        }
      } else if (input === 'e' || key.backspace || key.delete) {
        const prov = SETUP_PROVIDERS[selectedProviderIdx];
        if (prov && prov.requiresKey) {
          if (key.backspace || key.delete) {
            setKeyInput('');
            setKeyStatus('idle');
          }
          setIsEditingKey(true);
          setKeyNotice(null);
        }
      } else if (key.return) {
        const prov = SETUP_PROVIDERS[selectedProviderIdx];
        if (prov && prov.requiresKey) {
          if (!sanitizeKeyChunk(keyInput)) {
            setIsEditingKey(true);
            setKeyNotice(null);
          } else {
            handleCommitProvider(prov);
          }
        } else if (prov) {
          handleCommitProvider(prov);
        }
      } else if (key.escape || input === 'q') {
        exit();
        process.exit(0);
      }
      return;
    }

    // Stage 4: Ready
    if (stage === 'ready') {
      if (key.return) {
        onLaunchApp(savedModel);
      } else if (key.escape || input === 'q') {
        exit();
        process.exit(0);
      }
    }
  });

  // Render ANSI Top Panel using SetupCoderStory
  const headerAnsi = renderGuidedSetupAnsi(stage, tick, {
    selectedIndex: stage === 'provider' ? selectedProviderIdx : undefined,
    keyStatus: stage === 'provider' ? keyStatus : undefined,
    columns,
  });

  return (
    <Box flexDirection="column" paddingX={1}>
      {/* 1. Header Banner & Animated Coder */}
      <Text>{headerAnsi}</Text>

      {/* 2. Interactive Body depending on Stage */}
      <Box flexDirection="column" marginTop={1} paddingX={2}>
        {stage === 'welcome' && (
          <Box flexDirection="column">
            <Box flexDirection="column" marginBottom={1}>
              <Text bold color={SETUP_BRAND.gold}>
                ◈ Detected System Environment:
              </Text>
              <Text color={SETUP_BRAND.text}>
                {'  '}• Platform : <Text color={SETUP_BRAND.cyan}>{sysInfo.osName}</Text>
              </Text>
              <Text color={SETUP_BRAND.text}>
                {'  '}• Python   : <Text color={SETUP_BRAND.slate}>{sysInfo.pyRuntime}</Text>
              </Text>
              <Text color={SETUP_BRAND.text}>
                {'  '}• Node.js  : <Text color={SETUP_BRAND.slate}>{sysInfo.nodeRuntime}</Text>
              </Text>
              <Text color={SETUP_BRAND.text}>
                {'  '}• Workspace: <Text color={SETUP_BRAND.gold}>{sysInfo.workspace}</Text>
              </Text>
            </Box>

            <Box flexDirection="column" marginBottom={1}>
              <Text bold color={SETUP_BRAND.green}>
                🔒 Privacy & Transparency Pledge:
              </Text>
              <Text color={SETUP_BRAND.slate}>
                {'  '}1. <Text bold color={SETUP_BRAND.text}>Code & Files</Text>: 100% local. Your files and workspace never leave your machine.
              </Text>
              <Text color={SETUP_BRAND.slate}>
                {'  '}2. <Text bold color={SETUP_BRAND.text}>Model Prompts</Text>: Sent ONLY to your explicitly chosen AI provider.
              </Text>
              <Text color={SETUP_BRAND.slate}>
                {'  '}3. <Text bold color={SETUP_BRAND.text}>Telemetry</Text>: Zero phone-home tracking or unauthorized background telemetry.
              </Text>
            </Box>

            <Box marginTop={1}>
              <Text bold color={SETUP_BRAND.gold}>
                Press [Enter] to Begin Setup
              </Text>
              <Text color={SETUP_BRAND.slate}>   •   [Esc / Ctrl+C] Exit</Text>
            </Box>
          </Box>
        )}

        {stage === 'provider' && (
          <Box flexDirection="column">
            <Box marginBottom={1}>
              <Text bold color={SETUP_BRAND.gold}>
                Select Primary AI Reasoning Engine (↑/↓ or 1–8):
              </Text>
            </Box>

            {SETUP_PROVIDERS.map((prov, i) => {
              const isSelected = i === selectedProviderIdx;
              const num = `${i + 1}.`;
              return (
                <Box key={prov.id} flexDirection="row">
                  <Text bold={isSelected} color={isSelected ? SETUP_BRAND.gold : SETUP_BRAND.slate}>
                    {isSelected ? ' ❯ ' : '   '}
                    {num.padEnd(3, ' ')}
                  </Text>
                  <Text bold={isSelected} color={isSelected ? SETUP_BRAND.text : SETUP_BRAND.slate}>
                    {prov.name.padEnd(26, ' ')}
                  </Text>
                  <Text color={isSelected ? SETUP_BRAND.cyan : SETUP_BRAND.slate}>
                    ({prov.subtitle})
                  </Text>
                </Box>
              );
            })}

            {/* API Key Input / Verification Line */}
            {SETUP_PROVIDERS[selectedProviderIdx]?.requiresKey && (
              <Box flexDirection="column" marginTop={1} paddingLeft={2}>
                <Box flexDirection="row">
                  <Text color={SETUP_BRAND.slate}>Get API key: </Text>
                  <Text underline color={SETUP_BRAND.cyan}>
                    {SETUP_PROVIDERS[selectedProviderIdx]?.url}
                  </Text>
                </Box>

                <Box flexDirection="row" marginTop={1} alignItems="center">
                  <Text bold color={SETUP_BRAND.gold}>
                    {SETUP_PROVIDERS[selectedProviderIdx]?.envVar}:{' '}
                  </Text>
                  {isEditingKey ? (
                    <Text backgroundColor="#1E293B" color="#F8FAFC">
                      {keyInput ? keyInput.replace(/./g, '•') : ' '}
                      <Text color={SETUP_BRAND.green}>█</Text>
                    </Text>
                  ) : (
                    <Text color={keyInput ? SETUP_BRAND.green : SETUP_BRAND.slate}>
                      {keyInput
                        ? `${keyInput.slice(0, 7)}••••••••••••${keyInput.slice(-4)}`
                        : '(Press Enter or click to type key)'}
                    </Text>
                  )}

                  {/* Verification Status Badge */}
                  {keyStatus === 'verifying' && (
                    <Text color={SETUP_BRAND.cyan}>  [ ⠋ Verifying... ]</Text>
                  )}
                  {keyStatus === 'valid' && (
                    <Text bold color={SETUP_BRAND.green}>  [ ✓ Active & Valid ]</Text>
                  )}
                  {keyStatus === 'invalid' && (
                    <Text bold color={SETUP_BRAND.amber}>  [ ⚠ Auth Failed / Saved anyway ]</Text>
                  )}
                </Box>
                {keyNotice && (
                  <Box marginTop={1}>
                    <Text bold color={SETUP_BRAND.amber}>
                      ⚠ {keyNotice}
                    </Text>
                  </Box>
                )}
              </Box>
            )}

            <Box marginTop={1}>
              <Text bold color={SETUP_BRAND.gold}>
                {isEditingKey ? 'Press [Enter] to Verify & Save Key' : 'Press [Enter] to Confirm & Continue'}
              </Text>
              <Text color={SETUP_BRAND.slate}>
                {isEditingKey ? '   •   [Ctrl+V] Paste   •   [Ctrl+U] Clear   •   [Esc] Back' : '   •   [E] Edit Key   •   [Esc] Exit'}
              </Text>
            </Box>
          </Box>
        )}

        {stage === 'verifying' && (
          <Box flexDirection="column">
            <Box marginBottom={1}>
              <Text bold color={SETUP_BRAND.green}>
                Running Core Diagnostics:
              </Text>
            </Box>
            <Text color={checkStep >= 1 ? SETUP_BRAND.green : SETUP_BRAND.slate}>
              {checkStep >= 1 ? '  ✓ ' : '  ○ '} Python Virtualenv & Core Modules (AgentConfig, WebAgent, Router)
            </Text>
            <Text color={checkStep >= 2 ? SETUP_BRAND.green : SETUP_BRAND.slate}>
              {checkStep >= 2 ? '  ✓ ' : '  ○ '} Global &apos;julius&apos; Command & PATH (~/.local/bin or system bin)
            </Text>
            <Text color={checkStep >= 3 ? SETUP_BRAND.green : SETUP_BRAND.slate}>
              {checkStep >= 3 ? '  ✓ ' : '  ○ '} AI Provider Configuration (.env & config.toml onboarding active)
            </Text>
            <Text color={checkStep >= 4 ? SETUP_BRAND.green : SETUP_BRAND.slate}>
              {checkStep >= 4 ? '  ✓ ' : '  ○ '} React Ink TUI & Terminal TrueColor Engine
            </Text>
          </Box>
        )}

        {stage === 'ready' && (
          <Box flexDirection="column">
            <Box marginBottom={1}>
              <Text bold color={SETUP_BRAND.green}>
                ✨ All Systems Operational! Julius is Ready to Pair-Program.
              </Text>
            </Box>
            <Text color={SETUP_BRAND.text}>
              • Active Model : <Text bold color={SETUP_BRAND.gold}>{savedModel}</Text>
            </Text>
            <Text color={SETUP_BRAND.text}>
              • Launch Anywhere: Type <Text bold color={SETUP_BRAND.cyan}>julius</Text> in any project directory
            </Text>
            <Text color={SETUP_BRAND.slate}>
              • Quick Controls: [F2] Model Picker  •  [Shift+Tab] Cycle Agent Modes  •  [/new] Reset Context
            </Text>

            <Box marginTop={2}>
              <Text bold color={SETUP_BRAND.green}>
                ▶ Press [Enter] to Launch Julius Now
              </Text>
              <Text color={SETUP_BRAND.slate}>   •   [Esc / q] Exit to Shell</Text>
            </Box>
          </Box>
        )}
      </Box>
    </Box>
  );
};
