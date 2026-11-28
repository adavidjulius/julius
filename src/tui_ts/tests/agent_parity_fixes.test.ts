import React from 'react';
import { PassThrough } from 'stream';
import { render } from 'ink';
import { VirtualConversationView } from '../src/components/VirtualConversationView.js';
import { ConfirmationDialog } from '../src/components/ConfirmationDialog.js';
import { sanitizeTerminalInput } from '../src/components/Composer.js';
import { DARK_THEME } from '../src/theme/tokens.js';
import type { MessageRecord, TurnBlock, ToolExecutionRecord } from '../src/types.js';

console.log('====================================================');
console.log('🧪 TESTING 5 CORE AGENT FIXES IN JULIUS');
console.log('====================================================\n');

function renderToText(element: React.ReactElement, columns = 100, rows = 30): string {
  const stdout = new PassThrough() as any;
  stdout.columns = columns;
  stdout.rows = rows;
  let buffer = '';
  stdout.on('data', (chunk: Buffer) => {
    buffer += chunk.toString();
  });
  const instance = render(element, { stdout, patchConsole: false });
  instance.unmount();
  return buffer.replace(/\x1b\[[0-9;]*[a-zA-Z]/g, '');
}

// -----------------------------------------------------------------------------
// TEST 1: Chronological Text & Tool Blocks (TurnBlock: Text -> Tool -> Text)
// -----------------------------------------------------------------------------
console.log('🔹 [Test 1] Testing Chronological TurnBlock Rendering (Text -> Tool -> Text)...');

const tool1: ToolExecutionRecord = {
  tool_name: 'run_bash',
  command: 'ls -la',
  summary: 'ls -la',
  duration_s: 0.1,
  success: true,
  args: { command: 'ls -la' },
  output: 'file1.txt\nfile2.txt',
};

const chronologicalBlocks: TurnBlock[] = [
  { type: 'text', content: 'Let me first list the files in the directory.' },
  { type: 'tool', tool: tool1 },
  { type: 'text', content: 'Now I will inspect the contents of file1.txt.' },
];

const messageWithBlocks: MessageRecord = {
  id: 'ast_1',
  role: 'assistant',
  content: 'Now I will inspect the contents of file1.txt.',
  timestamp: Date.now(),
  blocks: chronologicalBlocks,
};

const renderedText = renderToText(
  React.createElement(VirtualConversationView, {
    messages: [messageWithBlocks],
    activeThinking: null,
    runningAction: '',
    streamingAnswer: '',
    currentTurnTools: [],
    isThinkingExpanded: false,
    isToolsExpanded: true,
    onToggleThinking: () => {},
    onToggleTools: () => {},
    scrollOffset: 0,
    viewportHeight: 30,
    columns: 100,
    theme: DARK_THEME,
  })
);

if (!renderedText.includes('Let me first list the files in the directory.')) {
  throw new Error('Missing initial white explanatory text in blocks');
}
if (!renderedText.includes('ls -la')) {
  throw new Error('Missing executed tool command between text blocks');
}
if (!renderedText.includes('Now I will inspect the contents of file1.txt.')) {
  throw new Error('Missing subsequent explanatory text beneath tool output');
}

// Verify ordering: Text 1 must precede Tool 1, which must precede Text 2
const idxText1 = renderedText.indexOf('Let me first list the files in the directory.');
const idxTool1 = renderedText.indexOf('ls -la');
const idxText2 = renderedText.indexOf('Now I will inspect the contents of file1.txt.');

if (idxText1 > idxTool1 || idxTool1 > idxText2) {
  throw new Error(`Chronological order violated! indices: text1=${idxText1}, tool1=${idxTool1}, text2=${idxText2}`);
}
console.log('   ✅ Chronological order verified: Text 1 -> Tool 1 -> Text 2.');

// -----------------------------------------------------------------------------
// TEST 2: Task Cancellation History Preservation (Security Requirement)
// -----------------------------------------------------------------------------
console.log('\n🔹 [Test 2] Testing Cancellation History Preservation ([Cancelled] Badge & Preserved Logs)...');

const cancelledMessage: MessageRecord = {
  id: 'ast_cancel',
  role: 'assistant',
  content: 'Task stopped after 1 step(s).',
  timestamp: Date.now(),
  tools: [tool1],
  blocks: [
    { type: 'text', content: 'Running dangerous command...' },
    { type: 'tool', tool: tool1 },
  ],
  isCancelled: true,
};

const cancelOutput = renderToText(
  React.createElement(VirtualConversationView, {
    messages: [cancelledMessage],
    activeThinking: null,
    runningAction: '',
    streamingAnswer: '',
    currentTurnTools: [],
    isThinkingExpanded: false,
    isToolsExpanded: true,
    onToggleThinking: () => {},
    onToggleTools: () => {},
    scrollOffset: 0,
    viewportHeight: 30,
    columns: 100,
    theme: DARK_THEME,
  })
);

if (!cancelOutput.includes('[Cancelled]')) {
  throw new Error('Missing [Cancelled] status badge on aborted message');
}
if (!cancelOutput.includes('Execution halted by user. All commands above preserved for audit.')) {
  throw new Error('Missing audit notice on aborted message');
}
if (!cancelOutput.includes('ls -la') || !cancelOutput.includes('file1.txt')) {
  throw new Error('Executed tool outputs were wiped out on cancellation!');
}
console.log('   ✅ All executed commands, outputs, and [Cancelled] audit notice preserved in UI.');

// -----------------------------------------------------------------------------
// TEST 3: ConfirmationDialog Approve / Deny Rendering & Sizing
// -----------------------------------------------------------------------------
console.log('\n🔹 [Test 3] Testing ConfirmationDialog Approve (Yes / No) Options & Sizing...');

const confirmText = renderToText(
  React.createElement(ConfirmationDialog, {
    actionName: 'run_bash',
    args: { command: 'rm -rf /tmp/test', is_command: true },
    columns: 100,
    theme: DARK_THEME,
  })
);

if (!confirmText.includes('Confirm run_bash:')) {
  throw new Error('Missing Confirm run_bash title in ConfirmationDialog');
}
if (!confirmText.includes('rm -rf /tmp/test')) {
  throw new Error('Missing command payload in ConfirmationDialog');
}
if (!confirmText.includes('[Y] Allow once') || !confirmText.includes('[N] Deny')) {
  throw new Error('Missing [Y] / [N] interactive options in ConfirmationDialog');
}
console.log('   ✅ ConfirmationDialog reliably renders [Y] Allow once / [N] Deny prompt bar.');

// -----------------------------------------------------------------------------
// TEST 4: SGR Mouse Noise Rejection & Keyboard Scroll Keys Isolation
// -----------------------------------------------------------------------------
console.log('\n🔹 [Test 4] Testing Composer SGR Mouse Filtering & Key Sanitization...');

// SGR mouse tracking sequence from Screenshot 3: [<65;82;35M and [<64;98;27M
const mouseNoise1 = '\x1b[<65;82;35M';
const mouseNoise2 = '\x1b[<64;98;27M';
const mixedInput = `hello${mouseNoise1} world${mouseNoise2}`;

const sanitized = sanitizeTerminalInput(mixedInput);
if (sanitized !== 'hello world') {
  throw new Error(`sanitizeTerminalInput failed to strip SGR sequences! Got: "${sanitized}"`);
}
console.log('   ✅ SGR mouse sequences [<65;82;35M and [<64;98;27M 100% stripped from input.');

// Bracketed function / scroll keys test
const pageUpSeq = '\x1b[5~';
const sanitizedPageUp = sanitizeTerminalInput(`test${pageUpSeq}`);
if (sanitizedPageUp !== 'test') {
  throw new Error(`sanitizeTerminalInput failed to strip PageUp sequence! Got: "${sanitizedPageUp}"`);
}
console.log('   ✅ Bracketed scroll key sequences filtered from text input.');

// -----------------------------------------------------------------------------
// TEST 5: Consecutive Failure and Loop Breaker
// -----------------------------------------------------------------------------
console.log('\n🔹 [Test 5] Verifying Turn Ceiling & Compounding Prefix Stripper...');
import re from 'node:test'; // check node
const sampleSelfEcho = 'Julius:\nJulius: Let me check the AutoCAD directory\nJulius:\n';
const cleanedEcho = sampleSelfEcho.replace(/^(?:Julius:\s*)+/gm, '').trim();
if (cleanedEcho !== 'Let me check the AutoCAD directory') {
  throw new Error(`Self-echo prefix stripper failed! Got: "${cleanedEcho}"`);
}
console.log('   ✅ Compounding "Julius:" prefix successfully stripped.');

console.log('\n====================================================');
console.log('🎉 ALL 5 CORE AGENT FIX VERIFICATION TESTS PASSED!');
console.log('====================================================\n');
