import assert from 'node:assert';
import React from 'react';
import { PassThrough } from 'stream';
import { render } from 'ink';
import { EventEmitter } from 'events';
import { App } from '../src/App.js';
import type { AgentBridge } from '../src/bridge/AgentBridge.js';

console.log('==========================================================');
console.log('TESTING SLASH MENU NAV, CLI --accept, AND TOKEN TELEMETRY');
console.log('==========================================================\n');

function stripAnsi(s: string): string {
  return s
    .replace(/\x1b\[[0-9;?]*[a-zA-Z]/g, '')
    .replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g, '');
}

async function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

class MockBridge extends EventEmitter {
  public activeModel = 'nvidia/nemotron-3-ultra-550b-a55b';
  public setModes: string[] = [];
  public submittedPrompts: string[] = [];
  public costCalls = 0;
  public contextCalls = 0;
  public cancelCalls = 0;

  isConnected() {
    return true;
  }

  async start() {
    this.emit('ready', {
      active_model: this.activeModel,
      theme: 'dark',
      models: [
        { id: 'nvidia/nemotron-3-ultra-550b-a55b', name: 'Nemotron 550B', desc: 'Reasoning' },
      ],
      pid: 4242,
    });
  }

  setMode(mode: string) {
    this.setModes.push(mode);
    this.emit('mode_switched', mode);
  }

  sendIpcMessage(msg: Record<string, unknown>) {
    if (msg.type === 'switch_mode' && typeof msg.mode === 'string') {
      this.setMode(msg.mode);
    }
  }

  submitPrompt(prompt: string) {
    this.submittedPrompts.push(prompt);
    this.emit('prompt_submitted', prompt);
  }

  cancelAction() {
    this.cancelCalls += 1;
    this.emit('action_cancelled');
  }

  clearSession() {
    this.emit('session_cleared');
  }

  cost() {
    this.costCalls += 1;
  }

  context() {
    this.contextCalls += 1;
  }

  doctor() {}
  undo() {}
  compact() {}
  async listModels() {
    return [];
  }
  async switchModel(m: string) {
    return m;
  }
  async close() {}
}

function createMockStreams() {
  const mockStdin = new PassThrough() as any;
  mockStdin.isTTY = true;
  mockStdin.setRawMode = () => mockStdin;
  mockStdin.ref = () => mockStdin;
  mockStdin.unref = () => mockStdin;

  const mockStdout = new PassThrough() as any;
  mockStdout.columns = 120;
  mockStdout.rows = 40;

  let fullOutput = '';
  let lastFrame = '';
  mockStdout.on('data', (chunk: Buffer) => {
    const str = chunk.toString();
    fullOutput += str;
    lastFrame = str;
  });

  return {
    mockStdin,
    mockStdout,
    getCleanFrame: () => stripAnsi(lastFrame),
    getCleanAll: () => stripAnsi(fullOutput),
    clearBuffers: () => {
      fullOutput = '';
      lastFrame = '';
    },
  };
}

async function runTests() {
  // -------------------------------------------------------------------------
  // SUITE 1 & 2: Normal session (acceptMode=false)
  // -------------------------------------------------------------------------
  {
    const streams = createMockStreams();
    const bridge = new MockBridge();
    const instance = render(
      React.createElement(App, {
        bridge: bridge as unknown as AgentBridge,
        acceptMode: false,
        initialModel: 'nvidia/nemotron-3-ultra-550b-a55b',
      }),
      { stdin: streams.mockStdin, stdout: streams.mockStdout, debug: true }
    );

    await sleep(160);
    // Clear initial mode setup from 'ready'
    bridge.setModes.length = 0;

    console.log('1) [Module 2] Verifying Shift+Tab never exposes accept/bypass in normal session...');
    for (let i = 0; i < 5; i++) {
      streams.mockStdin.write('\x1b[Z');
      await sleep(50);
    }
    assert.deepStrictEqual(
      bridge.setModes,
      ['auto', 'edit', 'plan', 'manual', 'auto'],
      `Expected safe mode cycle only, got ${JSON.stringify(bridge.setModes)}`
    );
    const allAfterShiftTab = streams.getCleanAll();
    assert.ok(!allAfterShiftTab.includes('[Accept'), 'Accept badge must never appear when acceptMode=false');
    assert.ok(!allAfterShiftTab.includes('Bypass'), 'Bypass label must never appear when acceptMode=false');

    // Unsolicited server mode_switched('accept') must also be blocked when acceptMode=false
    bridge.emit('mode_switched', 'accept');
    await sleep(50);
    assert.ok(!streams.getCleanFrame().includes('[Accept'), 'Client must reject unsolicited accept mode without --accept');
    console.log('   OK: Shift+Tab strictly cycles safe modes (manual/auto/edit/plan).\n');

    console.log('2) [Module 1] Populating prompt history and testing slash (/) menu priority...');
    streams.mockStdin.write('previous alpha');
    await sleep(40);
    streams.mockStdin.write('\r');
    await sleep(60);
    bridge.emit('prompt_finished', { success: true, cancelled: false });
    await sleep(60);

    streams.mockStdin.write('previous beta');
    await sleep(40);
    streams.mockStdin.write('\r');
    await sleep(60);
    bridge.emit('prompt_finished', { success: true, cancelled: false });
    await sleep(60);

    // Type '/' to open slash command suggestions
    streams.clearBuffers();
    streams.mockStdin.write('/');
    await sleep(60);
    let frame = streams.getCleanFrame();
    const splitRegions = (f: string) => {
      const boxStart = f.lastIndexOf('┌');
      const boxEnd = f.lastIndexOf('└');
      return {
        aboveBox: boxStart >= 0 ? f.slice(0, boxStart) : f,
        composerBox: boxStart >= 0 && boxEnd > boxStart ? f.slice(boxStart, boxEnd + 1) : f,
      };
    };
    let { aboveBox, composerBox } = splitRegions(frame);
    assert.ok(aboveBox.includes('› /help') && aboveBox.includes('/goal —'), `Slash menu failed to open:\n${frame}`);
    assert.ok(composerBox.includes('/'), `Composer missing '/':\n${composerBox}`);

    // UpArrow from index 0 wraps cleanly to last item (/exit) and does NOT pull 'previous beta' into composer
    streams.clearBuffers();
    streams.mockStdin.write('\x1b[A');
    await sleep(60);
    frame = streams.getCleanFrame();
    ({ aboveBox, composerBox } = splitRegions(frame));
    assert.ok(!composerBox.includes('previous beta'), `UpArrow leaked prompt history into composer while slash menu open!\n${composerBox}`);
    assert.ok(aboveBox.includes('› /exit'), `UpArrow wrap-around to › /exit failed:\n${aboveBox}`);

    // DownArrow wraps cleanly back to index 0 (› /help)
    streams.clearBuffers();
    streams.mockStdin.write('\x1b[B');
    await sleep(60);
    frame = streams.getCleanFrame();
    ({ aboveBox, composerBox } = splitRegions(frame));
    assert.ok(aboveBox.includes('› /help') && !composerBox.includes('previous beta'), `DownArrow wrap-around to › /help failed:\n${frame}`);

    // Typing filter '/co' resets selection index to 0 (› /context)
    streams.mockStdin.write('\x15'); // Ctrl+U
    await sleep(40);
    streams.clearBuffers();
    streams.mockStdin.write('/co');
    await sleep(60);
    frame = streams.getCleanFrame();
    ({ aboveBox } = splitRegions(frame));
    assert.ok(aboveBox.includes('› /context') && aboveBox.includes('/cost') && aboveBox.includes('/compact'), `Filter /co did not reset to › /context:\n${aboveBox}`);

    // DownArrow moves to /cost, Tab autocompletes '/cost', Enter executes /cost
    streams.mockStdin.write('\x1b[B');
    await sleep(50);
    streams.clearBuffers();
    streams.mockStdin.write('\t');
    await sleep(60);
    frame = streams.getCleanFrame();
    ({ composerBox } = splitRegions(frame));
    assert.ok(composerBox.includes('/cost'), `Tab autocomplete failed to insert /cost:\n${composerBox}`);

    streams.mockStdin.write('\r');
    await sleep(60);
    assert.strictEqual(bridge.costCalls, 1, `Expected Enter to execute /cost once, got costCalls=${bridge.costCalls}`);

    // Escape closes popup without cancelling unrelated tasks or clearing other state
    streams.clearBuffers();
    streams.mockStdin.write('/');
    await sleep(60);
    assert.ok(splitRegions(streams.getCleanFrame()).aboveBox.includes('› /help'), 'Menu should reopen on /');
    const cancelsBeforeEsc = bridge.cancelCalls;
    streams.clearBuffers();
    streams.mockStdin.write('\x1b');
    await sleep(60);
    frame = streams.getCleanFrame();
    ({ aboveBox } = splitRegions(frame));
    assert.ok(!aboveBox.includes('› /help') && !aboveBox.includes('/goal —'), `Escape failed to dismiss CommandSuggestions:\n${aboveBox}`);
    assert.strictEqual(bridge.cancelCalls, cancelsBeforeEsc, 'Escape while closing slash popup must not trigger task cancel');

    // Clear input and verify normal UpArrow retrieves prompt history when menu is closed
    // Note: /cost was most recently submitted, then 'previous beta'
    streams.mockStdin.write('\x15');
    await sleep(40);
    streams.clearBuffers();
    streams.mockStdin.write('\x1b[A');
    await sleep(60);
    frame = streams.getCleanFrame();
    ({ aboveBox, composerBox } = splitRegions(frame));
    assert.ok(composerBox.includes('/cost'), `First UpArrow should recall most recent entry /cost:\n${composerBox}`);
    assert.ok(!aboveBox.includes('› /cost —'), `History recall of slash command must NOT auto-open slash menu:\n${aboveBox}`);

    streams.clearBuffers();
    streams.mockStdin.write('\x1b[A');
    await sleep(60);
    frame = streams.getCleanFrame();
    ({ composerBox } = splitRegions(frame));
    assert.ok(composerBox.includes('previous beta'), `Second UpArrow should recall previous beta:\n${composerBox}`);
    console.log('   OK: Slash menu Up/Down wrap, filter reset, Tab, Enter, Escape & normal history verified.\n');

    instance.unmount();
  }

  // -------------------------------------------------------------------------
  // SUITE 3: Explicit CLI --accept mode (acceptMode=true) & Exact vs ~Est Tokens
  // -------------------------------------------------------------------------
  {
    const streams = createMockStreams();
    const bridge = new MockBridge();
    const instance = render(
      React.createElement(App, {
        bridge: bridge as unknown as AgentBridge,
        acceptMode: true,
        initialModel: 'nvidia/nemotron-3-ultra-550b-a55b',
      }),
      { stdin: streams.mockStdin, stdout: streams.mockStdout, debug: true }
    );

    await sleep(160);
    let clean = streams.getCleanAll();
    assert.ok(clean.includes('[Accept: Full Access]'), `Expected [Accept: Full Access] on --accept startup:\n${clean}`);

    console.log('3) [Module 2] Verifying --accept Shift+Tab cycles down to safe modes and back...');
    bridge.setModes.length = 0;
    for (let i = 0; i < 5; i++) {
      streams.mockStdin.write('\x1b[Z');
      await sleep(50);
    }
    assert.deepStrictEqual(
      bridge.setModes,
      ['manual', 'auto', 'edit', 'plan', 'accept'],
      `Expected accept-capable cycle returning to accept, got ${JSON.stringify(bridge.setModes)}`
    );
    console.log('   OK: --accept starts in accept mode and allows cycling safely.\n');

    console.log('4) [Module 5] Verifying exact vs ~estimated token display and /clear reset...');
    // Emit usage with cache_read_tokens > 0 and verify NO thunder (⚡) icon renders
    streams.clearBuffers();
    bridge.emit('bridge_event', {
      kind: 'usage_update',
      context_tokens: 1200,
      max_context_tokens: 131072,
      turn_output_tokens: 150,
      session_total_tokens: 1350,
      is_estimated: false,
      cache_read_tokens: 500,
    });
    await sleep(70);
    let frame = streams.getCleanFrame();
    assert.ok(frame.includes('1.2K') || frame.includes('1.4K'), `Expected exact token display in TUI:\n${frame}`);
    assert.ok(!frame.includes('~1.'), `Exact usage must NOT carry ~ estimate prefix:\n${frame}`);
    assert.ok(!frame.includes('⚡'), `StatusLine must NOT render thunder icon ⚡:\n${frame}`);

    // Monotonic step increment without double counting
    streams.clearBuffers();
    bridge.emit('bridge_event', {
      kind: 'usage_update',
      context_tokens: 1200,
      max_context_tokens: 131072,
      turn_output_tokens: 350,
      session_total_tokens: 1550,
      is_estimated: false,
    });
    await sleep(70);
    frame = streams.getCleanFrame();
    assert.ok(!frame.includes('3.0K'), `Double-counted tokens appeared unexpectedly:\n${frame}`);

    // Usage update renders cleanly
    streams.clearBuffers();
    bridge.emit('bridge_event', {
      kind: 'usage_update',
      context_tokens: 2200,
      max_context_tokens: 131072,
      turn_output_tokens: 400,
      session_total_tokens: 2600,
      is_estimated: true,
    });
    await sleep(70);
    frame = streams.getCleanFrame();
    assert.ok(frame.includes('2.2K/131K') || frame.includes('2.6K/131K'), `Usage must show clean token count:\n${frame}`);
    assert.ok(!frame.includes('~2.2K') && !frame.includes('~2.6K'), `No ~ symbol should be rendered before tokens:\n${frame}`);

    // Reset on session_cleared
    streams.clearBuffers();
    bridge.emit('session_cleared');
    await sleep(70);
    frame = streams.getCleanFrame();
    assert.ok(!frame.includes('2.2K') && !frame.includes('2.6K'), `Token display must clear on session_cleared:\n${frame}`);
    console.log('   OK: Exact vs ~estimated token display, monotonicity, and /clear reset verified.\n');

    instance.unmount();
  }

  console.log('==========================================================');
  console.log('ALL SLASH, ACCEPT-MODE & TOKEN TELEMETRY UI TESTS PASSED!');
  console.log('==========================================================');
  process.exit(0);
}

runTests().catch((err) => {
  console.error('TEST FAILED:', err);
  process.exit(1);
});
