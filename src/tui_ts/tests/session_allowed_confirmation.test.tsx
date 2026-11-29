import React from 'react';
import { PassThrough } from 'stream';
import { render } from 'ink';
import { EventEmitter } from 'events';
import assert from 'assert';
import { App } from '../src/App.js';

console.log('====================================================');
console.log('🧪 TESTING SESSION-ALLOWED CONFIRMATION PERSISTENCE');
console.log('====================================================\n');

function sleep(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}

function createMockTerminal(cols = 120, rows = 35) {
  const stdin = new PassThrough() as any;
  stdin.isTTY = true;
  stdin.setRawMode = () => stdin;
  stdin.ref = () => stdin;
  stdin.unref = () => stdin;

  const stdout = new PassThrough() as any;
  stdout.columns = cols;
  stdout.rows = rows;

  let buffer = '';
  stdout.on('data', (chunk: Buffer) => {
    buffer += chunk.toString();
  });

  return {
    stdin,
    stdout,
    getCleanScreen: () => buffer.replace(/\x1b\[[0-9;]*[a-zA-Z]/g, ''),
  };
}

class MockAgentBridge extends EventEmitter {
  public ready = true;
  public initialModel = 'nvidia';
  public workspaceDir = '/tmp/julius-mock-workspace';
  public confirmationsSent: Array<{ allow: boolean; alwaysAllow?: boolean }> = [];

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
    this.confirmationsSent.push({ allow, alwaysAllow });
    this.emit('confirm_action', { allow, alwaysAllow });
  }

  answerQuestion(answer: string) {
    this.emit('answer_question', answer);
  }

  clearSession() {
    this.emit('clear_session');
  }

  async close() {}
}

async function runTests() {
  const bridge = new MockAgentBridge();
  const term = createMockTerminal();

  const instance = render(React.createElement(App, { bridge: bridge as any }), {
    stdout: term.stdout,
    stdin: term.stdin,
    patchConsole: false,
  });

  await sleep(300);

  // 1. First confirmation request arrives
  console.log('🔹 [Test 1] Simulating first confirm_action event...');
  bridge.emit('bridge_event', {
    kind: 'confirm_action',
    action: 'run_bash',
    args: { command: 'npm install' },
  });
  await sleep(150);

  // Press 'A' for always allow / allow for session
  console.log('🔹 [Test 2] Pressing [A] to always allow for session...');
  term.stdin.write('a');
  await sleep(150);

  assert.strictEqual(bridge.confirmationsSent.length, 1, 'Bridge should have received 1 confirmation');
  assert.strictEqual(bridge.confirmationsSent[0].allow, true, 'Confirmation 1 must allow=true');
  assert.strictEqual(bridge.confirmationsSent[0].alwaysAllow, true, 'Confirmation 1 must alwaysAllow=true');
  console.log('   ✅ First confirmation granted with alwaysAllow=true');

  // 2. Second confirmation arrives in the same session
  console.log('🔹 [Test 3] Simulating second confirm_action in same session...');
  bridge.emit('bridge_event', {
    kind: 'confirm_action',
    action: 'run_bash',
    args: { command: 'npm test' },
  });
  await sleep(150);

  assert.strictEqual(
    bridge.confirmationsSent.length,
    2,
    'Second confirmation must be auto-approved without prompting user'
  );
  assert.strictEqual(bridge.confirmationsSent[1].allow, true, 'Confirmation 2 must allow=true');
  console.log('   ✅ Second confirmation auto-approved without prompting user');

  // 3. Third confirmation with different action (e.g. edit_file) in same session
  console.log('🔹 [Test 4] Simulating third confirm_action for edit_file in same session...');
  bridge.emit('bridge_event', {
    kind: 'confirm_action',
    action: 'edit_file',
    args: { path: 'src/main.ts' },
  });
  await sleep(150);

  assert.strictEqual(
    bridge.confirmationsSent.length,
    3,
    'Session-wide auto-allow must auto-approve subsequent actions without prompting user'
  );
  assert.strictEqual(bridge.confirmationsSent[2].allow, true, 'Confirmation 3 must allow=true');
  console.log('   ✅ Session-wide auto-allow auto-approved edit_file seamlessly');

  // 4. Session cleared resets the session approvals
  console.log('🔹 [Test 5] Triggering session_cleared to verify reset...');
  bridge.emit('session_cleared');
  await sleep(150);

  // Fourth confirmation arrives after reset — must prompt again and NOT auto-approve
  bridge.emit('bridge_event', {
    kind: 'confirm_action',
    action: 'run_bash',
    args: { command: 'npm run build' },
  });
  await sleep(150);

  assert.strictEqual(
    bridge.confirmationsSent.length,
    3,
    'After session_cleared, confirmation must prompt and NOT auto-approve'
  );
  console.log('   ✅ session_cleared safely resets session permissions so fresh sessions prompt again');

  instance.unmount();
  console.log('\n====================================================');
  console.log('🎉 ALL SESSION ALLOW CONFIRMATION TESTS PASSED 100%!');
  console.log('====================================================');
}

runTests().catch((err) => {
  console.error('TEST FAILED:', err);
  process.exit(1);
});
