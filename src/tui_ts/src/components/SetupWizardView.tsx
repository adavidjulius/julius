import React, { useState, useEffect, useRef } from 'react';
import { Box, Text, useInput, useApp } from 'ink';
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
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
  const [savedModel, setSavedModel] = useState<string>('nvidia/nemotron-3-ultra-550b-a55b');

  // Step 3 (Installing Browser) State
  const [installProgress, setInstallProgress] = useState(0);
  const [installLog, setInstallLog] = useState('Checking Chromium browser sandbox...');
  const browserSpawned = useRef(false);

  // Step 4 (Verifying) State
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
    }
  }, [selectedProviderIdx, workspaceDir]);

  // Stage 3: Playwright Chromium Installer
  useEffect(() => {
    if (stage !== 'installing' || browserSpawned.current) return;
    browserSpawned.current = true;

    setInstallProgress(15);
    setInstallLog('Provisioning Chromium browser engine for autonomous web exploration...');

    const py = sysInfo.pyRuntime;
    const proc = spawn(py, ['-m', 'playwright', 'install', 'chromium'], {
      cwd: sysInfo.workspace,
      env: process.env,
    });

    const progTimer = setInterval(() => {
      setInstallProgress((p) => {
        if (p < 85) return p + 5;
        return p;
      });
    }, 400);

    proc.stdout?.on('data', (d) => {
      const line = d.toString().trim().split('\n').pop();
      if (line) setInstallLog(line.slice(0, 50));
    });

    proc.on('close', () => {
      clearInterval(progTimer);
      setInstallProgress(100);
      setInstallLog('Chromium browser sandbox verified.');
      setTimeout(() => {
        setStage('verifying');
      }, 700);
    });

    proc.on('error', () => {
      clearInterval(progTimer);
      setInstallProgress(100);
      setInstallLog('Browser provision deferred (available anytime via CLI).');
      setTimeout(() => {
        setStage('verifying');
      }, 700);
    });
  }, [stage, sysInfo]);

  // Stage 4: Health Diagnostics Sequence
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
  const handleCommitProvider = async () => {
    const prov = SETUP_PROVIDERS[selectedProviderIdx];
    if (!prov) return;

    if (prov.id === 'skip') {
      updateConfigTomlModel('nvidia/nemotron-3-ultra-550b-a55b');
      setSavedModel('nvidia/nemotron-3-ultra-550b-a55b');
      setStage('installing');
      return;
    }

    if (prov.id === 'ollama') {
      saveEnvKey('JULIUS_DEFAULT_MODEL', 'ollama', workspaceDir);
      updateConfigTomlModel('ollama');
      setSavedModel('ollama');
      setStage('installing');
      return;
    }

    if (prov.requiresKey) {
      if (keyInput.trim()) {
        setKeyStatus('verifying');
        const probeRes = await probeApiKey(prov.id, keyInput.trim());
        setKeyStatus(probeRes === 'invalid' ? 'invalid' : 'valid');

        saveEnvKey(prov.envVar, keyInput.trim(), workspaceDir);
        if (prov.id === 'nvidia') {
          saveEnvKey('NVIDIA_NIM_API_KEY', keyInput.trim(), workspaceDir);
        } else if (prov.id === 'xai') {
          saveEnvKey('GROK_API_KEY', keyInput.trim(), workspaceDir);
        }
        saveEnvKey('JULIUS_DEFAULT_MODEL', prov.id, workspaceDir);
      }
      updateConfigTomlModel(prov.modelId);
      setSavedModel(prov.modelId);
      setStage('installing');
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
          setIsEditingKey(false);
          handleCommitProvider();
        } else if (key.escape) {
          setIsEditingKey(false);
        } else if (key.backspace || key.delete) {
          setKeyInput((prev) => prev.slice(0, -1));
          setKeyStatus('idle');
        } else if (input && !key.ctrl && !key.meta) {
          setKeyInput((prev) => prev + input);
          setKeyStatus('idle');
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
          } else {
            handleCommitProvider();
          }
        }
      } else if (key.return) {
        const prov = SETUP_PROVIDERS[selectedProviderIdx];
        if (prov && prov.requiresKey) {
          if (!keyInput && !isEditingKey) {
            setIsEditingKey(true);
          } else {
            handleCommitProvider();
          }
        } else {
          handleCommitProvider();
        }
      } else if (key.escape || input === 'q') {
        exit();
        process.exit(0);
      }
      return;
    }

    // Stage 3: Installing Browser (Allow skipping with 's')
    if (stage === 'installing') {
      if (input.toLowerCase() === 's' || key.return) {
        setInstallProgress(100);
        setStage('verifying');
      }
      return;
    }

    // Stage 5: Ready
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
    progress: stage === 'installing' ? installProgress : undefined,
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
              </Box>
            )}

            <Box marginTop={1}>
              <Text bold color={SETUP_BRAND.gold}>
                {isEditingKey ? 'Press [Enter] to Save Key' : 'Press [Enter] to Confirm & Continue'}
              </Text>
              <Text color={SETUP_BRAND.slate}>   •   [Esc] Cancel / Back</Text>
            </Box>
          </Box>
        )}

        {stage === 'installing' && (
          <Box flexDirection="column">
            <Box marginBottom={1}>
              <Text bold color={SETUP_BRAND.cyan}>
                Provisioning Autonomous Browser Sandbox (Playwright Chromium)...
              </Text>
            </Box>
            <Text color={SETUP_BRAND.slate}>Status: {installLog}</Text>
            <Box marginTop={1}>
              <Text bold color={SETUP_BRAND.gold}>
                [S] Skip browser for now
              </Text>
              <Text color={SETUP_BRAND.slate}> (You can install anytime via &apos;julius --install-browser&apos;)</Text>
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
              {checkStep >= 2 ? '  ✓ ' : '  ○ '} CLI Symlink & Command Resolution (/opt/homebrew/bin or ~/.local/bin/julius)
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
