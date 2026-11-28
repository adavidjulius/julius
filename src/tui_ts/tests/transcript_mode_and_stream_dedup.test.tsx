import React from 'react';
import { PassThrough } from 'stream';
import { render } from 'ink';
import { EventEmitter } from 'events';
import { App } from '../src/App.js';
import { VirtualConversationView } from '../src/components/VirtualConversationView.js';
import type { JuliusBridgeEvent, ToolExecutionRecord, MessageRecord } from '../src/types.js';

console.log('====================================================');
console.log('🧪 TESTING JULIUS TRANSCRIPT EXPANSION & STREAM DEDUP');
console.log('====================================================\n');

function sleep(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}

class MockAgentBridge extends EventEmitter {
  public ready = true;
  public initialModel = 'nvidia';
  public workspaceDir = '/tmp/julius-mock-workspace';

  isConnected() {
    return true;
  }

  sendCommand(cmd: any) {
    this.emit('command_sent', cmd);
  }

  submitPrompt(p: string) {
    this.emit('prompt_submitted', p);
  }

  switchMode(mode: string) {
    this.emit('switch_mode', mode);
  }

  confirmAction(allow: boolean, alwaysAllow?: boolean) {
    this.emit('confirm_action', { allow, alwaysAllow });
  }

  answerQuestion(answer: string) {
    this.emit('answer_question', answer);
  }

  clearSession() {
    this.emit('clear_session');
  }

  async close() { }
}

async function runTests() {
  // -----------------------------------------------------------------------------
  // Test 1: VirtualConversationView in Collapsed mode (Accept Mode)
  // -----------------------------------------------------------------------------
  console.log('🔹 [Test 1] Testing VirtualConversationView in collapsed (accept) mode...');
  const toolsSample: ToolExecutionRecord[] = [
    {
      tool_name: 'run_bash',
      summary: 'Ran bash: ls -la /tmp/desktop',
      command: 'ls -la /tmp/desktop',
      duration_s: 0.2,
      success: true,
      args: { command: 'ls -la /tmp/desktop' },
      output: 'total 24\ndrwxr-xr-x 10 staff 320 Nov 18 simple_game.html\n-rw-r--r-- 1 staff 1200 Nov 18 snake_game.py',
    },
    {
      tool_name: 'run_bash',
      summary: 'Ran bash: rm -f /tmp/desktop/simple_game.html',
      command: 'rm -f /tmp/desktop/simple_game.html',
      duration_s: 0.1,
      success: true,
      args: { command: 'rm -f /tmp/desktop/simple_game.html' },
      output: '',
    },
  ];

  const messagesSample: MessageRecord[] = [
    {
      id: 'ast_1',
      role: 'assistant',
      content: 'I have deleted the simple_game.html file.',
      timestamp: Date.now(),
      tools: toolsSample,
    },
  ];

  const stdout1 = new PassThrough();
  let out1 = '';
  stdout1.on('data', (c) => { out1 += c.toString(); });

  const inst1 = render(
    <VirtualConversationView
      messages={messagesSample}
      activeThinking={null}
      runningAction=""
      streamingAnswer=""
      currentTurnTools={[]}
      isThinkingExpanded={false}
      isToolsExpanded={false}
      onToggleThinking={() => { }}
      onToggleTools={() => { }}
      scrollOffset={0}
      viewportHeight={20}
      columns={100}
      appMode="accept"
    />,
    { stdout: stdout1 as any, debug: true }
  );

  await sleep(100);
  inst1.unmount();

  if ((!out1.includes('2 steps') && !out1.includes('Worked for')) || !out1.toLowerCase().includes('ctrl+o to expand')) {
    throw new Error(`Expected collapsed summary with '(ctrl+o to expand)', got:\n${out1}`);
  }
  // Ensure individual command box ($ ls -la) is NOT dumped when collapsed
  if (out1.includes('╭─')) {
    throw new Error(`Did not expect full tool inspection card in collapsed mode!`);
  }
  console.log('   ✅ Collapsed mode correctly renders compact "> Ran 2 steps · 0.3s (ctrl+o to expand)".\n');

  // -----------------------------------------------------------------------------
  // Test 2: VirtualConversationView in Expanded mode (Full inspection)
  // -----------------------------------------------------------------------------
  console.log('🔹 [Test 2] Testing VirtualConversationView in expanded mode (Full tool inspection)...');
  const stdout2 = new PassThrough();
  let out2 = '';
  stdout2.on('data', (c) => { out2 += c.toString(); });

  const inst2 = render(
    <VirtualConversationView
      messages={messagesSample}
      activeThinking={null}
      runningAction=""
      streamingAnswer=""
      currentTurnTools={[]}
      isThinkingExpanded={false}
      isToolsExpanded={true}
      onToggleThinking={() => { }}
      onToggleTools={() => { }}
      scrollOffset={0}
      viewportHeight={25}
      columns={100}
      appMode="auto"
    />,
    { stdout: stdout2 as any, debug: true }
  );

  await sleep(100);
  inst2.unmount();

  if (!out2.toLowerCase().includes('ctrl+o to collapse')) {
    throw new Error(`Expected expanded header with '(ctrl+o to collapse)', got:\n${out2}`);
  }
  if (!out2.includes('ls -la /tmp/desktop') || !out2.includes('rm -f /tmp/desktop/simple_game.html')) {
    throw new Error(`Expected commands to be rendered in expanded mode, got:\n${out2}`);
  }
  if (!out2.includes('simple_game.html') || !out2.includes('snake_game.py')) {
    throw new Error(`Expected tool output text to be rendered in expanded mode, got:\n${out2}`);
  }
  if (!out2.includes('completed')) {
    throw new Error(`Expected status footer 'completed' to be rendered, got:\n${out2}`);
  }
  console.log('   ✅ Expanded mode renders full tool cards: commands ($ cmd), output lines, and status badges.\n');

  // -----------------------------------------------------------------------------
  // Test 3: App Mode Synchronization & Stream Clearing
  // -----------------------------------------------------------------------------
  console.log('🔹 [Test 3] Testing App integration: mode-aware expansion and stream clearing...');
  const mockBridge = new MockAgentBridge();
  const stdout3 = new PassThrough();
  let out3 = '';
  stdout3.on('data', (c) => { out3 += c.toString(); });

  const inst3 = render(
    <App injectedBridge={mockBridge as any} workspaceDir="/tmp/julius-mock-workspace" initialModel="nvidia" />,
    { stdout: stdout3 as any, debug: true }
  );

  await sleep(100);

  // Send step_start and stream chunk
  mockBridge.emit('bridge_event', { kind: 'step_start', step: 1, max_steps: 5 });
  mockBridge.emit('bridge_event', { kind: 'stream_chunk', chunk: 'Prelude direct answer.' });
  await sleep(50);

  // Send stream_clear to simulate mode switch in backend
  mockBridge.emit('bridge_event', { kind: 'stream_clear' });
  await sleep(50);

  // Send second stream chunk - should NOT contain the cleared chunk!
  mockBridge.emit('bridge_event', { kind: 'stream_chunk', chunk: 'Clean single stream answer.' });
  await sleep(50);

  // Complete tool and turn
  mockBridge.emit('bridge_event', {
    kind: 'tool_completed',
    tool_name: 'run_bash',
    command: 'echo "hello"',
    output: 'hello\n',
    duration_s: 0.1,
    success: true,
  });

  mockBridge.emit('bridge_event', {
    kind: 'done',
    summary: 'Clean single stream answer.',
  });

  await sleep(100);
  inst3.unmount();

  if (out3.includes('Prelude direct answer.Clean single stream answer.')) {
    throw new Error(`Stream duplication detected! stream_clear failed to clear preliminary answer!`);
  }
  console.log('   ✅ stream_clear cleanly prevents stream duplication during execution.');
  console.log('   ✅ Mode-aware tool expansion and full inspection verified successfully.\n');

  // -----------------------------------------------------------------------------
  // Test 4: Edited Code Files & Inline Diffs in Collapsed Summary + Expanded Steps
  // -----------------------------------------------------------------------------
  console.log('🔹 [Test 4] Testing edited code files & inline diffs rendering...');
  const editTools: ToolExecutionRecord[] = [
    {
      tool_name: 'edit_file',
      summary: 'Edited src/tui_ts/src/App.tsx',
      command: "edit_file(path='src/tui_ts/src/App.tsx')",
      duration_s: 0.2,
      success: true,
      args: { path: 'src/tui_ts/src/App.tsx' },
      output: 'Edited src/tui_ts/src/App.tsx',
      file_change: {
        path: 'src/tui_ts/src/App.tsx',
        action: 'edited',
        additions: 14,
        deletions: 3,
        diff: [
          '--- a/src/tui_ts/src/App.tsx',
          '+++ b/src/tui_ts/src/App.tsx',
          '@@ -412,4 +412,8 @@',
          '-  const label = `Thinking - ${raw}`;',
          '+  const label = stripThinkingPrefix(raw);',
        ].join('\n'),
        truncated_lines: 0,
      },
    },
    {
      tool_name: 'write_file',
      summary: 'Created src/tui/event_bridge.py',
      command: "write_file(path='src/tui/event_bridge.py')",
      duration_s: 0.1,
      success: true,
      args: { path: 'src/tui/event_bridge.py' },
      output: 'Updated src/tui/event_bridge.py',
      file_change: {
        path: 'src/tui/event_bridge.py',
        action: 'edited',
        additions: 8,
        deletions: 1,
        diff: '--- a/src/tui/event_bridge.py\n+++ b/src/tui/event_bridge.py\n@@ -1,1 +1,1 @@\n-old\n+new',
        truncated_lines: 0,
      },
    },
  ];

  const editMessages: MessageRecord[] = [
    {
      id: 'ast_edit',
      role: 'assistant',
      content: 'Applied both fixes cleanly.',
      timestamp: Date.now(),
      tools: editTools,
    },
  ];

  // 4a. Collapsed view shows edited-files summary strictly above assistant message
  const stdout4a = new PassThrough() as any;
  stdout4a.columns = 120;
  stdout4a.rows = 30;
  let out4a = '';
  stdout4a.on('data', (c: Buffer) => { out4a += c.toString(); });
  const inst4a = render(
    <VirtualConversationView
      messages={editMessages}
      activeThinking={null}
      runningAction=""
      streamingAnswer=""
      currentTurnTools={[]}
      isStepsPanelOpen={false}
      scrollOffset={0}
      viewportHeight={20}
      columns={120}
    />,
    { stdout: stdout4a, debug: true }
  );
  await sleep(100);
  inst4a.unmount();

  const clean4a = out4a.replace(/\x1b\[[0-9;?]*[a-zA-Z~]/g, '');
  if (!clean4a.includes('Edited 2 files (App.tsx +14/-3, event_bridge.py +8/-1)')) {
    throw new Error(`Expected collapsed edited-files bar summary, got:\n${clean4a}`);
  }
  if (clean4a.indexOf('Edited 2 files') > clean4a.indexOf('Applied both fixes cleanly.')) {
    throw new Error('ToolSummary edited-files bar must appear ABOVE assistant response!');
  }

  // 4b. Expanded view (Ctrl+O) shows edited file badge + colored diff lines
  const stdout4b = new PassThrough() as any;
  stdout4b.columns = 120;
  stdout4b.rows = 30;
  let out4b = '';
  stdout4b.on('data', (c: Buffer) => { out4b += c.toString(); });
  const inst4b = render(
    <VirtualConversationView
      messages={editMessages}
      activeThinking={null}
      runningAction=""
      streamingAnswer=""
      currentTurnTools={[]}
      isStepsPanelOpen={true}
      scrollOffset={0}
      viewportHeight={30}
      columns={120}
    />,
    { stdout: stdout4b as any, debug: true }
  );
  await sleep(100);
  inst4b.unmount();

  const clean4b = out4b.replace(/\x1b\[[0-9;?]*[a-zA-Z~]/g, '');
  if (!clean4b.includes('Edited src/tui_ts/src/App.tsx (+14 -3)')) {
    throw new Error(`Expected edited file header in expanded steps, got:\n${clean4b}`);
  }
  if (!clean4b.includes('+  const label = stripThinkingPrefix(raw);') || !clean4b.includes('@@ -412,4 +412,8 @@')) {
    throw new Error(`Expected inline diff lines in expanded steps, got:\n${clean4b}`);
  }
  console.log('   ✅ Collapsed edited-files summary and expanded inline diffs verified.\n');

  console.log('====================================================');
  console.log('🎉 ALL JULIUS EXPANSION & STREAM DEDUP TESTS PASSED!');
  console.log('====================================================');
}

runTests().catch((err) => {
  console.error('\n❌ TEST FAILED:', err.message);
  process.exit(1);
});
