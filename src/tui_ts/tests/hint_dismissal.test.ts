import assert from 'node:assert';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import React from 'react';
import { PassThrough } from 'node:stream';
import { render } from 'ink';
import {
  recordShortcutUse,
  shouldShowHint,
  getShortcutCount,
  DEFAULT_MAX_HINT_COUNT,
  SHORTCUT_HINT_TTL_MS,
  shouldShowOnboardingHints,
} from '../src/utils/hintManager.js';
import {
  ensureFirstUsedAt,
  saveShortcutHintsOverride,
  loadUserPreferences,
  resetUserPreferencesCache,
} from '../src/utils/userPreferences.js';
import { StatusLine } from '../src/components/StatusLine.js';
import { ToolSummary } from '../src/components/ToolSummary.js';
import { ThinkingDot } from '../src/components/ThinkingDot.js';
import { VirtualConversationView } from '../src/components/VirtualConversationView.js';
import { DARK_THEME } from '../src/theme/tokens.js';

console.log('====================================================');
console.log('🧪 TESTING SHORTCUT HINTS & 30-DAY AUTO-EXPIRY');
console.log('====================================================\n');

function renderToPlain(el: React.ReactElement, cols: number = 110): string {
  const stdout = new PassThrough() as any;
  stdout.columns = cols;
  stdout.rows = 30;
  let out = '';
  stdout.on('data', (c: Buffer) => {
    out += c.toString();
  });
  const inst = render(el, { stdout, debug: true });
  inst.unmount();
  return out.replace(/\x1b\[[0-9;?]*[a-zA-Z~]/g, '');
}

const tempHome = fs.mkdtempSync(path.join(os.tmpdir(), 'julius-hints-test-'));
const origJuliusHome = process.env.JULIUS_HOME;
process.env.JULIUS_HOME = tempHome;
resetUserPreferencesCache();

try {
  // 1. 7-Times Rule verification
  const testKey = `test_shortcut_${Date.now()}`;
  assert.strictEqual(getShortcutCount(testKey), 0);
  assert.strictEqual(shouldShowHint(testKey), true);

  for (let i = 1; i <= DEFAULT_MAX_HINT_COUNT - 1; i++) {
    assert.strictEqual(recordShortcutUse(testKey), i);
    assert.strictEqual(shouldShowHint(testKey), true);
  }
  assert.strictEqual(recordShortcutUse(testKey), DEFAULT_MAX_HINT_COUNT);
  assert.strictEqual(shouldShowHint(testKey), false);
  console.log('✅ [Test 1] 7-times shortcut hint dismissal verified.');

  // 2. 30-Day TTL persistence & expiry (Day 29 vs Day 31)
  const day0 = 1_700_000_000_000;
  const prefsInit = ensureFirstUsedAt(day0);
  assert.strictEqual(prefsInit.firstUsedAt, day0);

  const prefsFile = path.join(tempHome, 'preferences.json');
  assert.ok(fs.existsSync(prefsFile), 'Expected preferences.json to be written atomically');
  resetUserPreferencesCache();
  const reloaded = loadUserPreferences();
  assert.strictEqual(reloaded.firstUsedAt, day0);

  const DAY_MS = 24 * 60 * 60 * 1000;
  assert.strictEqual(SHORTCUT_HINT_TTL_MS, 30 * DAY_MS);

  // Day 29: hints still visible
  assert.strictEqual(shouldShowOnboardingHints(reloaded, day0 + 29 * DAY_MS), true);
  // Day 30 exact & Day 31: hints auto-hidden
  assert.strictEqual(shouldShowOnboardingHints(reloaded, day0 + 30 * DAY_MS), false);
  assert.strictEqual(shouldShowOnboardingHints(reloaded, day0 + 31 * DAY_MS), false);

  // Override behavior (/hints show | hide | auto)
  const forcedShow = saveShortcutHintsOverride('show');
  assert.strictEqual(shouldShowOnboardingHints(forcedShow, day0 + 31 * DAY_MS), true);

  const forcedHide = saveShortcutHintsOverride('hide');
  assert.strictEqual(shouldShowOnboardingHints(forcedHide, day0 + 1 * DAY_MS), false);

  const backToAuto = saveShortcutHintsOverride('auto');
  assert.strictEqual(shouldShowOnboardingHints(backToAuto, day0 + 29 * DAY_MS), true);
  assert.strictEqual(shouldShowOnboardingHints(backToAuto, day0 + 31 * DAY_MS), false);
  console.log('✅ [Test 2] 30-day onboarding TTL (Day 29 show vs Day 31 hide) & overrides verified.');

  // 3. Component gating verification across StatusLine, ToolSummary, ThinkingDot, VirtualConversationView
  const sampleTools = [
    {
      tool_name: 'run_bash',
      summary: 'ls -la',
      command: 'ls -la',
      duration_s: 1.2,
      success: true,
      args: { command: 'ls -la' },
      output: 'ok',
    },
  ];
  const sampleMessages = [
    {
      id: 'ast_hint',
      role: 'assistant' as const,
      content: 'Done.',
      timestamp: Date.now(),
      tools: sampleTools,
    },
  ];

  // Day 29 (showHints = true)
  const slShown = renderToPlain(
    React.createElement(StatusLine, { appMode: 'manual', effortLevel: 'high', hintText: '', showHints: true, theme: DARK_THEME, columns: 100 }),
  );
  assert.ok(slShown.includes('Shift+Tab to switch modes'), `Expected Shift+Tab hint when showHints=true, got: ${slShown}`);

  const tsShown = renderToPlain(
    React.createElement(ToolSummary, { tools: sampleTools, isExpanded: false, showHints: true, theme: DARK_THEME, columns: 100 }),
  );
  assert.ok(tsShown.includes('Ctrl+O to expand'), `Expected Ctrl+O hint when showHints=true, got: ${tsShown}`);

  const tdShown = renderToPlain(
    React.createElement(ThinkingDot, { label: 'Checking files', isRunning: true, showHints: true, theme: DARK_THEME, columns: 100 }),
  );
  assert.ok(tdShown.includes('Ctrl+T for thinking'), `Expected Ctrl+T hint when showHints=true, got: ${tdShown}`);

  const vcvShown = renderToPlain(
    React.createElement(VirtualConversationView, {
      messages: sampleMessages,
      activeThinking: null,
      runningAction: '',
      streamingAnswer: '',
      currentTurnTools: [],
      isStepsPanelOpen: false,
      showHints: true,
      scrollOffset: 0,
      viewportHeight: 20,
      columns: 100,
    }),
  );
  assert.ok(vcvShown.includes('(Ctrl+O to expand)'), 'VirtualConversationView must show Ctrl+O hint when showHints=true');

  // Day 31 (showHints = false)
  const slHidden = renderToPlain(
    React.createElement(StatusLine, { appMode: 'manual', effortLevel: 'high', hintText: '', showHints: false, theme: DARK_THEME, columns: 100 }),
  );
  assert.ok(slHidden.includes('[Manual: Confirm]') && slHidden.includes('high'));
  assert.ok(!slHidden.includes('Shift+Tab'), `Expected Shift+Tab hint hidden on Day 31, got: ${slHidden}`);

  const tsHidden = renderToPlain(
    React.createElement(ToolSummary, { tools: sampleTools, isExpanded: false, showHints: false, theme: DARK_THEME, columns: 100 }),
  );
  assert.ok(tsHidden.includes('Worked for') && !tsHidden.includes('Ctrl+O'), `Expected clean ToolSummary without Ctrl+O hint, got: ${tsHidden}`);

  const tdHidden = renderToPlain(
    React.createElement(ThinkingDot, { label: 'Checking files', isRunning: true, showHints: false, theme: DARK_THEME, columns: 100 }),
  );
  assert.ok(tdHidden.includes('Thinking · Checking files') && !tdHidden.includes('Ctrl+T'), `Expected clean ThinkingDot without Ctrl+T hint, got: ${tdHidden}`);

  const vcvHidden = renderToPlain(
    React.createElement(VirtualConversationView, {
      messages: sampleMessages,
      activeThinking: null,
      runningAction: '',
      streamingAnswer: '',
      currentTurnTools: [],
      isStepsPanelOpen: false,
      showHints: false,
      scrollOffset: 0,
      viewportHeight: 20,
      columns: 100,
    }),
  );
  assert.ok(vcvHidden.includes('Worked for') && !vcvHidden.includes('Ctrl+O to expand'), 'VirtualConversationView must omit Ctrl+O hint on Day 31');

  console.log('✅ [Test 3] Verified all UI components cleanly gate onboarding hints on showHints.');
  console.log('\n🎉 ALL HINT EXPIRY & GATING TESTS PASSED!\n');
} finally {
  if (origJuliusHome === undefined) {
    delete process.env.JULIUS_HOME;
  } else {
    process.env.JULIUS_HOME = origJuliusHome;
  }
  resetUserPreferencesCache();
  fs.rmSync(tempHome, { recursive: true, force: true });
}
