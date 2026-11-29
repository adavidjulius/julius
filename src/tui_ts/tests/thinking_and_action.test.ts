import assert from 'node:assert';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import React from 'react';
import { PassThrough } from 'stream';
import { render } from 'ink';
import { EventEmitter } from 'events';
import { App } from '../src/App.js';
import { ThinkingDot, sanitizeThought } from '../src/components/ThinkingDot.js';
import { resetUserPreferencesCache } from '../src/utils/userPreferences.js';
import {
  stripThinkingPrefix,
  cleanThinkingLabel,
  formatThinkingHeader,
  dedupeThoughtLines,
  mergeThoughtLines,
  mergeThoughtContent,
} from '../src/utils/thinkingFormat.js';
import type { AgentBridge } from '../src/bridge/AgentBridge.js';
import type { JuliusBridgeEvent } from '../src/types.js';

console.log('====================================================');
console.log('🧪 TESTING TWO-TIER CTRL+O / CTRL+T & THINKING FORMAT');
console.log('====================================================\n');

class MockBridge extends EventEmitter {
  public activeModel = 'deepseek';
  public isStarted = true;
  public cancelled = false;

  isConnected() {
    return true;
  }

  async start() {
    this.emit('ready', {
      active_model: 'deepseek',
      theme: 'dark',
      models: [
        { id: 'deepseek', name: 'DeepSeek-R1', desc: 'Reasoning' },
        { id: 'openai', name: 'OpenAI API', desc: 'Fast' },
      ],
      pid: 1234,
    });
  }

  submitPrompt(prompt: string) {
    this.emit('prompt_submitted', prompt);
  }

  cancelAction() {
    this.cancelled = true;
    this.emit('cancelled');
  }

  async close() {}
}

const mockStdin = new PassThrough() as any;
mockStdin.isTTY = true;
mockStdin.setRawMode = () => mockStdin;
mockStdin.ref = () => mockStdin;
mockStdin.unref = () => mockStdin;

const mockStdout = new PassThrough() as any;
mockStdout.columns = 120;
mockStdout.rows = 50;

let screenBuffer = '';
let lastChunk = '';
mockStdout.on('data', (chunk: Buffer) => {
  lastChunk = chunk.toString();
  screenBuffer += chunk.toString();
});

function getCleanScreen(): string {
  return screenBuffer.replace(/\x1b\[[0-9;?]*[a-zA-Z~]/g, '').replace(/\x1b\]22;[^\x07\x1b]*(\x07|\x1b\\)/g, '');
}

async function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function testDynamicThinkingAndTwoTierControls() {
  const tempHome = fs.mkdtempSync(path.join(os.tmpdir(), 'julius-thinking-test-'));
  const origHome = process.env.JULIUS_HOME;
  process.env.JULIUS_HOME = tempHome;
  resetUserPreferencesCache();
  try {
  // ----------------------------------------------------
  // UNIT CHECKS: Thinking Prefix Normalization & Dedup
  // ----------------------------------------------------
  assert.strictEqual(
    stripThinkingPrefix('Thinking - Thinking - Check 5 completed'),
    'Check 5 completed',
  );
  assert.strictEqual(
    stripThinkingPrefix('Thought: Reasoning — Thinking · Inspecting models'),
    'Inspecting models',
  );
  assert.strictEqual(stripThinkingPrefix('Thinking...'), '');
  assert.strictEqual(
    cleanThinkingLabel('Thinking - Thinking - I will inspect the provider tests'),
    'Inspect the provider tests',
  );
  const clampedHdr = formatThinkingHeader('Thinking - Thinking - Check 5 completed across all provider modules and validate routing paths', 45);
  assert.ok(!clampedHdr.includes('Thinking · Thinking'), `Duplicate prefix leaked: ${clampedHdr}`);
  assert.ok(clampedHdr.startsWith('Thinking · '), `Expected single Thinking · prefix, got: ${clampedHdr}`);
  assert.ok(clampedHdr.length <= 45, `Header exceeded max width 45: ${clampedHdr.length}`);

  const deduped = dedupeThoughtLines([
    "SSRF provider test correctly failed with 'Blocked'. SSRF provider test correctly failed with 'Blocked'.",
    "SSRF provider test correctly failed with 'Blocked'.",
    'Moving to step 6.',
  ]);
  assert.strictEqual(deduped.length, 2);
  assert.strictEqual(deduped[0], "SSRF provider test correctly failed with 'Blocked'.");
  assert.strictEqual(deduped[1], 'Moving to step 6.');

  // Incremental prefix lines inside dedupeThoughtLines & mergeThoughtLines must collapse in-place
  const collapsedPrefixes = dedupeThoughtLines([
    'We need execute task. First run_bash mkdir.',
    'I will',
    'I will create a',
    'I will create a self',
    'I will create a self-contained login page project',
  ]);
  assert.deepStrictEqual(collapsedPrefixes, [
    'We need execute task. First run_bash mkdir.',
    'I will create a self-contained login page project',
  ]);

  let mergedStream: string[] = [];
  const pingPongEvents = [
    'We need execute task. First run_bash mkdir.',
    'I will',
    'We need execute task. First run_bash mkdir.',
    'I will create a',
    'We need execute task. First run_bash mkdir.',
    'I will create a self',
    'I will create a self-contained login page project on the Desktop with separate HTML, CSS, and JavaScript files',
  ];
  for (const ev of pingPongEvents) {
    mergedStream = mergeThoughtLines(mergedStream, ev);
  }
  assert.strictEqual(mergedStream.length, 2, `Expected 2 merged lines, got: ${JSON.stringify(mergedStream)}`);
  assert.strictEqual(mergedStream[0], 'We need execute task. First run_bash mkdir.');
  assert.ok(mergedStream[1]?.endsWith('JavaScript files'));

  const mergedContent = mergeThoughtContent(
    'Step 1 analysis complete.',
    'Step 2 will inspect package.json',
    { sealed: true },
  );
  assert.strictEqual(mergedContent, 'Step 1 analysis complete.\nStep 2 will inspect package.json');

  // cleanThinkingLabel must strip dangling prepositions when truncating
  const cleanTruncHdr = cleanThinkingLabel(
    'I will create a self-contained login page project on the Desktop with separate HTML, CSS, and JavaScript files',
  );
  assert.ok(
    !cleanTruncHdr.endsWith(' with') && cleanTruncHdr.endsWith('…'),
    `Expected clean ellipsis without dangling preposition, got: "${cleanTruncHdr}"`,
  );

  // sanitizeThought preserves paragraphs and does not corrupt prose mentioning "thought"
  const proseMentioningThought = sanitizeThought(
    '<think>First paragraph checking code.\nSecond paragraph notes "thought": "foo" in regex.</think>',
  );
  assert.ok(proseMentioningThought.includes('First paragraph checking code.'));
  assert.ok(proseMentioningThought.includes('Second paragraph notes "thought": "foo" in regex.'));

  // Also test ThinkingDot directly with duplicated prefix label
  const tdOut = new PassThrough() as any;
  tdOut.columns = 90;
  tdOut.rows = 24;
  let tdLast = '';
  tdOut.on('data', (c: Buffer) => { tdLast = c.toString(); });
  const tdInst = render(
    React.createElement(ThinkingDot, {
      label: 'Thinking - Thinking - Check 5 completed',
      fullThought: "SSRF provider test correctly failed with 'Blocked'.\nSSRF provider test correctly failed with 'Blocked'.",
      isThinkingTextOpen: true,
      isRunning: false,
      columns: 90,
    }),
    { stdout: tdOut, debug: true },
  );
  await sleep(60);
  const tdClean = tdLast.replace(/\x1b\[[0-9;?]*[a-zA-Z~]/g, '');
  tdInst.unmount();
  assert.ok(tdClean.includes('Thinking · Check 5 completed'), `Expected clean ThinkingDot header, got:\n${tdClean}`);
  assert.ok(!tdClean.includes('Thinking - Thinking') && !tdClean.includes('Thinking · Thinking'));
  const occurrences = tdClean.split("SSRF provider test correctly failed with 'Blocked'.").length - 1;
  assert.strictEqual(occurrences, 1, `Expected duplicate thought line deduplicated to 1, got ${occurrences}`);
  console.log('   ✅ Duplicate "Thinking - Thinking -" prefixes and duplicate thought sentences normalized cleanly.');

  // ----------------------------------------------------
  // INTEGRATION CHECKS: Two-Tier Ctrl+O & Ctrl+T in App
  // ----------------------------------------------------
  const mockBridge = new MockBridge() as unknown as AgentBridge;

  const instance = render(React.createElement(App, {
    bridge: mockBridge,
    initialModel: 'deepseek',
  }), {
    stdin: mockStdin,
    stdout: mockStdout,
    debug: true,
  });

  await sleep(150);

  // TEST 1: Submit prompt & verify initial thinking state
  console.log('🔹 [Test 1] Submitting prompt "List files in my desktop"...');
  mockStdin.write('List files in my desktop');
  await sleep(50);
  mockStdin.write('\r');
  await sleep(150);

  let frame = getCleanScreen();
  if (!frame.includes('List files in my desktop') || !frame.includes('Thinking')) {
    throw new Error(`User message or Thinking indicator missing! Frame:\n${frame}`);
  }
  console.log('   ✅ User message rendered and Thinking initiated.\n');

  // TEST 2: Dynamic Thinking Label Changes on Thoughts (including duplicated prefix)
  console.log('🔹 [Test 2] Simulating incoming contextual thoughts...');
  screenBuffer = '';
  (mockBridge as any).emit('bridge_event', {
    kind: 'thought',
    thought: 'Thinking - Thinking - I will list all files on the desktop using bash command ls',
  } as JuliusBridgeEvent);
  await sleep(150);

  frame = getCleanScreen();
  assert.ok(
    frame.includes('Thinking · List all files on the desktop'),
    `Expected clean "Thinking · List all files on the desktop", got:\n${frame}`,
  );
  assert.ok(
    !frame.includes('Thinking - Thinking') && !frame.includes('Thinking · Thinking'),
    `Duplicate Thinking prefix leaked into App screen:\n${frame}`,
  );
  console.log('   ✅ Dynamic label normalized cleanly: "Thinking · List all files on the desktop...".\n');

  // TEST 3: Action scheduled routing
  console.log('🔹 [Test 3] Simulating action_scheduled event (ls -la ~/Desktop)...');
  screenBuffer = '';
  (mockBridge as any).emit('bridge_event', {
    kind: 'action_scheduled',
    action: 'run_bash',
    command: 'ls -la ~/Desktop',
  } as JuliusBridgeEvent);
  await sleep(150);

  frame = getCleanScreen();
  assert.ok(frame.includes('ls -la ~/Desktop'), `Active action missing:\n${frame}`);
  assert.ok(!frame.includes('[Ctrl+I'), 'Ctrl+I shortcut hint must not appear');
  console.log('   ✅ Active action cleanly routed to status line without Ctrl+I clutter.\n');

  // TEST 4: Tool execution with file_change + subsequent thought
  console.log('🔹 [Test 4] Simulating tool_completed (with file_change) & subsequent thought...');
  (mockBridge as any).emit('bridge_event', {
    kind: 'tool_completed',
    tool_name: 'edit_file',
    command: "edit_file(path='src/App.tsx')",
    output: 'Edited src/App.tsx',
    success: true,
    file_change: {
      path: 'src/App.tsx',
      action: 'edited',
      additions: 1,
      deletions: 1,
      diff: '--- a/src/App.tsx\n+++ b/src/App.tsx\n@@ -10,1 +10,1 @@\n-const x = 1;\n+const x = 2;',
    },
  } as JuliusBridgeEvent);
  await sleep(100);

  screenBuffer = '';
  (mockBridge as any).emit('bridge_event', {
    kind: 'thought',
    thought: 'Analyzing the listed directory contents to formulate final response',
  } as JuliusBridgeEvent);
  await sleep(150);

  frame = getCleanScreen();
  assert.ok(frame.includes('Thinking · Analyzing the listed directory'), `Got:\n${frame}`);
  // Since Ctrl+O is closed by default, full diff lines must NOT be expanded yet
  assert.ok(!frame.includes('+const x = 2;'), 'Diff should stay collapsed when Ctrl+O is closed');
  // Collapsed progress bar should show Edited 1 file summary
  assert.ok(frame.includes('Edited 1 file (App.tsx +1/-1)'), `Expected edited-files summary on collapsed bar, got:\n${frame}`);
  console.log('   ✅ Collapsed view keeps diffs hidden and shows compact edited-files bar.\n');

  // TEST 5: Ctrl+T during active run with Ctrl+O closed toggles live thinking prose
  console.log('🔹 [Test 5] Pressing Ctrl+T with Ctrl+O closed to watch live reasoning...');
  screenBuffer = '';
  mockStdin.write('\x14'); // Ctrl+T
  await sleep(150);

  frame = getCleanScreen();
  assert.ok(frame.includes('Thinking'), 'Missing Thinking header');
  assert.ok(
    frame.includes('Analyzing the listed directory contents'),
    `Expected live thinking text after Ctrl+T, got:\n${frame}`,
  );
  assert.ok(!frame.includes('+const x = 2;'), 'Ctrl+T alone must NOT open full Ctrl+O tool diffs');

  // Toggle Ctrl+T back off
  mockStdin.write('\x14');
  await sleep(120);
  console.log('   ✅ Ctrl+T toggled live thinking text independently of Ctrl+O.\n');

  // TEST 6: Ctrl+O opens full steps + edited file diff while keeping thinking prose closed; then Ctrl+T opens thinking prose inside steps!
  console.log('🔹 [Test 6] Testing two-tier Ctrl+O (steps+diffs) then Ctrl+T (inner thinking prose)...');
  screenBuffer = '';
  mockStdin.write('\x0f'); // Ctrl+O -> open full steps panel
  await sleep(150);
  frame = getCleanScreen();
  assert.ok(frame.includes('Edited src/App.tsx (+1 -1)'), `Expected edited file badge inside Ctrl+O panel, got:\n${frame}`);
  assert.ok(frame.includes('+const x = 2;'), `Expected inline diff inside Ctrl+O panel, got:\n${frame}`);
  assert.ok(!frame.includes('› List all files on the desktop using bash command ls'), 'Inner thinking prose must stay hidden until Ctrl+T');

  // Now press Ctrl+T while Ctrl+O is open -> inner thinking prose opens while tool diff stays visible
  screenBuffer = '';
  mockStdin.write('\x14'); // Ctrl+T
  await sleep(150);
  frame = getCleanScreen();
  assert.ok(frame.includes('Edited src/App.tsx (+1 -1)'), 'Tool diff should remain open after Ctrl+T');
  assert.ok(frame.includes('List all files on the desktop using bash command ls'), 'Inner thinking prose should open inside expanded steps');

  // Close Ctrl+O (preserves isThinkingTextOpen)
  screenBuffer = '';
  mockStdin.write('\x0f'); // Ctrl+O -> collapse
  await sleep(150);
  frame = getCleanScreen();
  assert.ok(!frame.includes('+const x = 2;'), 'Ctrl+O collapse must close diff block');
  console.log('   ✅ Two-tier Ctrl+O and Ctrl+T state matrix verified.\n');

  // TEST 7: Incremental prefix thought snapshots + ping-pong re-emissions never create duplicate lines
  console.log('🔹 [Test 7] Verifying incremental thought snapshots collapse in-place with Ctrl+T open...');
  // Note: Test 6 left isThinkingTextOpen=true when closing Ctrl+O, so Ctrl+T prose is already ON!
  const baseThought = 'We need execute task cleanly before editing files.';
  const progressiveSeq = [
    baseThought,
    'I will',
    baseThought,
    'I will create a',
    baseThought,
    'I will create a self',
    'I will create a self-contained login page project on the Desktop with separate HTML, CSS, and JavaScript files',
  ];
  for (const th of progressiveSeq) {
    (mockBridge as any).emit('bridge_event', { kind: 'thought', thought: th } as JuliusBridgeEvent);
    await sleep(25);
  }
  await sleep(140);
  const lastFrame7 = lastChunk.replace(/\x1b\[[0-9;?]*[a-zA-Z~]/g, '').replace(/\x1b\]22;[^\x07\x1b]*(\x07|\x1b\\)/g, '');
  assert.ok(lastFrame7.includes('I will create a self-contained login page project'), `Missing final merged thought:\n${lastFrame7}`);
  assert.ok(lastFrame7.includes(baseThought), `Missing base thought:\n${lastFrame7}`);
  const linesInFrame = lastFrame7.split('\n').map((l) => l.trim());
  assert.ok(
    !linesInFrame.some((l) => l === '› I will' || l === '› I will create a' || l === '› I will create a self'),
    `Incremental prefix lines leaked into Thinking panel:\n${lastFrame7}`,
  );
  assert.strictEqual(
    lastFrame7.split(baseThought).length - 1,
    1,
    `Ping-pong baseThought appeared multiple times in rendered frame:\n${lastFrame7}`,
  );
  console.log('   ✅ Progressive thought snapshots & ping-pong duplicates collapsed cleanly into 1 line.\n');

  // TEST 8: step_start restores live thinking spinner during multi-step runs
  console.log('🔹 [Test 8] Verifying step_start reactivates live spinner across steps...');
  (mockBridge as any).emit('bridge_event', { kind: 'action_scheduled', action: 'run_bash', command: 'ls' } as JuliusBridgeEvent);
  await sleep(50);
  (mockBridge as any).emit('bridge_event', {
    kind: 'tool_completed',
    tool_name: 'run_bash',
    command: 'ls',
    output: 'ok',
    duration_s: 0.2,
    success: true,
  } as JuliusBridgeEvent);
  await sleep(50);
  (mockBridge as any).emit('bridge_event', { kind: 'step_start', step: 2, max_steps: 5 } as JuliusBridgeEvent);
  await sleep(140);
  const step2Frame = lastChunk.replace(/\x1b\[[0-9;?]*[a-zA-Z~]/g, '').replace(/\x1b\]22;[^\x07\x1b]*(\x07|\x1b\\)/g, '');
  assert.ok(
    /[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]/.test(step2Frame),
    `Expected live spinner after step_start on step 2, got:\n${step2Frame}`,
  );
  console.log('   ✅ Multi-step step_start reactivated active thinking spinner.\n');

  // TEST 9: Ctrl+I ignored, Escape cancels active task
  screenBuffer = '';
  mockStdin.write('\x09');
  await sleep(100);
  assert.ok(!getCleanScreen().includes('Action Inspector'));

  mockStdin.write('\x1b');
  await sleep(150);
  assert.strictEqual((mockBridge as any).cancelled, true, 'Cancel signal was not dispatched to bridge!');
  console.log('   ✅ Ctrl+I ignored and Escape cancelled active task.\n');

  instance.unmount();
  console.log('====================================================');
  console.log('🎉 ALL TWO-TIER THINKING & ACTION TESTS PASSED!');
  console.log('====================================================');
  } finally {
    if (origHome === undefined) delete process.env.JULIUS_HOME;
    else process.env.JULIUS_HOME = origHome;
    resetUserPreferencesCache();
    fs.rmSync(tempHome, { recursive: true, force: true });
  }
  process.exit(0);
}

testDynamicThinkingAndTwoTierControls().catch((err) => {
  console.error('\n❌ TEST FAILED:', err);
  process.exit(1);
});
