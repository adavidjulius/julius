import React from 'react';
import { PassThrough } from 'stream';
import { render } from 'ink';
import { EventEmitter } from 'events';
import assert from 'assert';
import { App } from '../src/App.js';
import { Composer } from '../src/components/Composer.js';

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
    clearBuffer: () => {
      buffer = '';
    },
  };
}

class MockBridge extends EventEmitter {
  public ready = true;
  public initialModel = 'nvidia';
  public workspaceDir = '/tmp/julius-token-access-test';
  public confirmationsSent: Array<{ allow: boolean; alwaysAllow?: boolean }> = [];
  public promptsSubmitted: string[] = [];

  isConnected() {
    return true;
  }
  sendCommand(cmd: any) {
    this.emit('command_sent', cmd);
  }
  submitPrompt(p: string) {
    this.promptsSubmitted.push(p);
    this.emit('prompt_submitted', p);
  }
  switchMode(mode: string) {
    this.emit('switch_mode', mode);
  }
  confirmAction(allow: boolean, alwaysAllow?: boolean) {
    this.confirmationsSent.push({ allow, alwaysAllow });
    this.emit('confirm_action', { allow, alwaysAllow });
  }
  answerQuestion(ans: string) {
    this.emit('answer_question', ans);
  }
  clearSession() {
    this.emit('session_cleared');
  }
  async close() {}
}

async function runTests() {
  console.log('====================================================');
  console.log('🧪 TESTING COMPOSER TOKEN STABILITY & ACCESS ISOLATION');
  console.log('====================================================\n');

  // 1. Composer must NOT fall back to cumulative tokenCount (session_total_tokens) when turnOutputTokens === 0
  {
    const term = createMockTerminal();
    const inst = render(
      React.createElement(Composer, {
        onSubmit: () => {},
        isWorking: true,
        turnOutputTokens: 0,
        tokenCount: 45200,
      }),
      { stdout: term.stdout, stdin: term.stdin, patchConsole: false }
    );
    await sleep(120);
    const out = term.getCleanScreen();
    assert.ok(!out.includes('45.2K') && !out.includes('45K'), `Composer leaked cumulative session tokens before streaming began: ${out}`);
    inst.unmount();
    console.log('   ✅ [Composer 1] turnOutputTokens=0 never falls back to cumulative 45.2K session total.');
  }

  // 2. Composer shows current turnOutputTokens when streaming/completed
  {
    const term = createMockTerminal();
    const inst = render(
      React.createElement(Composer, {
        onSubmit: () => {},
        isWorking: false,
        turnOutputTokens: 7500,
        tokenCount: 45200,
      }),
      { stdout: term.stdout, stdin: term.stdin, patchConsole: false }
    );
    await sleep(120);
    const out = term.getCleanScreen();
    assert.ok(out.includes('7.5K'), `Expected Composer to display turnOutputTokens 7.5K, got: ${out}`);
    assert.ok(!out.includes('45.2K'), `Composer leaked session total instead of turnOutputTokens: ${out}`);
    inst.unmount();
    console.log('   ✅ [Composer 2] Displays turnOutputTokens (7.5K) cleanly without mixing cumulative session total.');
  }

  // 3. Composer legacy prop compatibility when turnOutputTokens is undefined
  {
    const term = createMockTerminal();
    const inst = render(
      React.createElement(Composer, {
        onSubmit: () => {},
        isWorking: true,
        tokenCount: 1450,
      }),
      { stdout: term.stdout, stdin: term.stdin, patchConsole: false }
    );
    await sleep(120);
    const out = term.getCleanScreen();
    assert.ok(out.includes('1.4K') || out.includes('1.5K'), `Expected legacy fallback tokenCount display, got: ${out}`);
    inst.unmount();
    console.log('   ✅ [Composer 3] Legacy standalone tokenCount prop (turnOutputTokens undefined) preserved.');
  }

  // 4. App: Workspace Always-Allow does NOT silently auto-approve outside-workspace actions; /goal resets turnOutputTokens
  {
    const bridge = new MockBridge();
    const term = createMockTerminal();
    const inst = render(React.createElement(App, { bridge: bridge as any }), {
      stdout: term.stdout,
      stdin: term.stdin,
      patchConsole: false,
    });
    await sleep(250);

    // Emit Turn 1 usage: big session_total_tokens=42000, turn_output_tokens=1800
    bridge.emit('bridge_event', {
      kind: 'usage_update',
      context_tokens: 18500,
      max_context_tokens: 200000,
      turn_output_tokens: 1800,
      session_total_tokens: 42000,
      is_estimated: false,
    });
    await sleep(100);

    // Press [A] on workspace run_bash
    bridge.emit('bridge_event', {
      kind: 'confirm_action',
      action: 'run_bash',
      args: { command: 'ls -la' },
    });
    await sleep(120);
    term.stdin.write('a');
    await sleep(120);
    assert.strictEqual(bridge.confirmationsSent.length, 1);
    assert.strictEqual(bridge.confirmationsSent[0].alwaysAllow, true);

    // Workspace edit_file auto-approves
    bridge.emit('bridge_event', {
      kind: 'confirm_action',
      action: 'edit_file',
      args: { path: 'src/index.ts' },
    });
    await sleep(120);
    assert.strictEqual(bridge.confirmationsSent.length, 2, 'Workspace edit_file should auto-approve in session');

    // Outside-workspace edit_file MUST still prompt instead of being bypassed silently by workspace Always Allow
    bridge.emit('bridge_event', {
      kind: 'confirm_action',
      action: 'edit_file',
      args: { path: '/Users/someone/external/secret.txt', _outside_workspace: true },
    });
    await sleep(120);
    assert.strictEqual(bridge.confirmationsSent.length, 2, 'Outside-workspace action must NOT auto-approve from workspace [A]');

    // Approve outside-workspace action with [Y]
    term.stdin.write('y');
    await sleep(120);
    assert.strictEqual(bridge.confirmationsSent.length, 3);
    assert.strictEqual(bridge.confirmationsSent[2].allow, true);

    // Finish turn and launch /goal via Enter -> must reset turn output tokens cleanly and submit
    bridge.emit('bridge_event', { kind: 'done', summary: 'Completed Turn 1' });
    await sleep(120);
    term.clearBuffer();
    term.stdin.write('/goal build something cleanly');
    await sleep(80);
    term.stdin.write('\r');
    await sleep(200);
    assert.ok(
      bridge.promptsSubmitted.includes('/goal build something cleanly'),
      `Expected /goal submission, got ${JSON.stringify(bridge.promptsSubmitted)}`
    );
    const goalScreen = term.getCleanScreen();
    assert.ok(!goalScreen.includes('42K') && !goalScreen.includes('42.0K'), `New /goal turn flashed cumulative 42K tokens: ${goalScreen}`);

    inst.unmount();
    console.log('   ✅ [App 4] Workspace [A] preserves outside-workspace prompt boundary & /goal resets turn token badge.');
  }

  console.log('\n🎉 ALL TOKEN STABILITY & ACCESS ISOLATION TUI TESTS PASSED!');
}

runTests().catch((err) => {
  console.error('TEST FAILED:', err);
  process.exit(1);
});
