import React from 'react';
import { PassThrough } from 'stream';
import { render } from 'ink';
import { EventEmitter } from 'events';
import { App } from '../src/App.js';
import type { AgentBridge } from '../src/bridge/AgentBridge.js';

console.log('====================================================');
console.log('🧪 TESTING TUI prompt_finished EMPTY-REPORT SAFETY NET');
console.log('====================================================\n');

class MockBridge extends EventEmitter {
  public activeModel = 'nvidia/nemotron-3-ultra-550b-a55b';
  public isStarted = true;

  isConnected() {
    return true;
  }

  async start() {
    this.emit('ready', {
      active_model: 'nvidia/nemotron-3-ultra-550b-a55b',
      theme: 'dark',
      models: [{ id: 'nvidia/nemotron-3-ultra-550b-a55b', name: 'Nemotron 550B', desc: 'Fast' }],
      pid: 4321,
    });
  }

  submitPrompt(prompt: string) {
    this.emit('prompt_submitted', prompt);
  }

  cancelAction() {}
  async close() {}
}

const mockStdin = new PassThrough() as any;
mockStdin.isTTY = true;
mockStdin.setRawMode = () => mockStdin;
mockStdin.ref = () => mockStdin;
mockStdin.unref = () => mockStdin;

const mockStdout = new PassThrough() as any;
mockStdout.columns = 120;
mockStdout.rows = 40;

let screenBuffer = '';
mockStdout.on('data', (chunk: Buffer) => {
  screenBuffer += chunk.toString();
});

function getCleanScreen(): string {
  return screenBuffer.replace(/\x1b\[[0-9;]*[a-zA-Z]/g, '').replace(/\x1b\]22;[^\x07\x1b]*(\x07|\x1b\\)/g, '');
}

async function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function runTest() {
  const mockBridge = new MockBridge() as unknown as AgentBridge;

  const instance = render(React.createElement(App, {
    bridge: mockBridge,
    initialModel: 'nvidia/nemotron-3-ultra-550b-a55b',
  }), {
    stdin: mockStdin,
    stdout: mockStdout,
    debug: true,
  });

  await sleep(150);

  // Submit a user prompt
  mockStdin.write('why does windows julius render old version gimme report');
  await sleep(40);
  mockStdin.write('\r');
  await sleep(120);

  // Simulate a tool execution without any streamed answer or done event
  (mockBridge as any).emit('bridge_event', {
    kind: 'action_scheduled',
    action: 'read_file',
    args: { path: 'julius.spec' },
  });
  await sleep(30);
  (mockBridge as any).emit('bridge_event', {
    kind: 'tool_completed',
    tool_name: 'read_file',
    summary: 'File: julius.spec',
    duration_s: 0.2,
    success: true,
    command: 'read_file',
    args: { path: 'julius.spec' },
    output: 'datas=[]',
  });
  await sleep(50);

  // Emit prompt_finished with zero assistant text and stop_reason='max_steps'
  screenBuffer = '';
  (mockBridge as any).emit('prompt_finished', {
    success: false,
    cancelled: false,
    stop_reason: 'max_steps',
  });
  await sleep(150);

  const clean = getCleanScreen();
  if (clean.includes('Completed 1 step(s).')) {
    throw new Error(`TUI fell back to silent "Completed 1 step(s)." instead of diagnostic notice:\n${clean}`);
  }
  if (!clean.includes('Run stopped (max_steps) without a final report') || !clean.includes('Ctrl+O')) {
    throw new Error(`Missing diagnostic empty-report notice in TUI output:\n${clean}`);
  }

  console.log('   ✅ Empty-report prompt_finished renders explicit diagnostic notice with stop_reason and Ctrl+O hint.');
  instance.unmount();
  process.exit(0);
}

runTest().catch((err) => {
  console.error('❌ Test failed:', err);
  process.exit(1);
});
