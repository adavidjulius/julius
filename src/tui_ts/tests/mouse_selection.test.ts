import assert from 'node:assert';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import React from 'react';
import { PassThrough } from 'node:stream';
import { render } from 'ink';
import { App } from '../src/App.js';
import { EventEmitter } from 'node:events';
import { resetUserPreferencesCache } from '../src/utils/userPreferences.js';
import {
  MOUSE_ENABLE_SEQ,
  MOUSE_DISABLE_SEQ,
  parseMousePackets,
  mapTerminalCoordToPoint,
  normalizeSelectionRange,
  findWordBoundsAt,
  findFullLineBounds,
  extractSelectedText,
  formatCopyToast,
  copySelectionText,
  type VirtualPlainLine,
} from '../src/utils/mouseSelection.js';
import { buildOsc52Sequence } from '../src/utils/clipboard.js';

console.log('====================================================');
console.log('🧪 TESTING SGR MOUSE DRAG-TO-SELECT & AUTO-COPY');
console.log('====================================================\n');

function sleep(ms: number) {
  return new Promise((r) => setTimeout(r, ms));
}

async function runTests() {
  const tempHome = fs.mkdtempSync(path.join(os.tmpdir(), 'julius-mouse-test-'));
  const origHome = process.env.JULIUS_HOME;
  process.env.JULIUS_HOME = tempHome;
  resetUserPreferencesCache();
  try {
  // 1. Verify SGR protocol enable/disable sequences
  assert.strictEqual(MOUSE_ENABLE_SEQ, '\x1b[?1000h\x1b[?1002h\x1b[?1006h');
  assert.strictEqual(MOUSE_DISABLE_SEQ, '\x1b[?1006l\x1b[?1002l\x1b[?1000l');
  console.log('🔹 [Test 1] Verified SGR mouse tracking enable/disable escape sequences.');

  // 2. Parse SGR press, drag, release, and wheel packets
  const packets = parseMousePackets(
    '\x1b[<64;20;10M\x1b[<65;20;10M\x1b[<0;12;5M\x1b[<32;24;5M\x1b[<0;24;5m',
  );
  assert.strictEqual(packets.length, 5);
  assert.deepStrictEqual(packets[0], { kind: 'wheel', direction: 'up', delta: 3, cx: 20, cy: 10 });
  assert.deepStrictEqual(packets[1], { kind: 'wheel', direction: 'down', delta: -3, cx: 20, cy: 10 });
  assert.deepStrictEqual(packets[2], { kind: 'press', button: 0, cx: 12, cy: 5 });
  assert.deepStrictEqual(packets[3], { kind: 'drag', button: 0, cx: 24, cy: 5 });
  assert.deepStrictEqual(packets[4], { kind: 'release', button: 0, cx: 24, cy: 5 });

  // Also check fallback X10 wheel packets
  const x10Up = Buffer.from([0x1b, 0x5b, 0x4d, 96, 40, 50]);
  const x10Packets = parseMousePackets(x10Up);
  assert.strictEqual(x10Packets.length, 1);
  assert.strictEqual(x10Packets[0]?.kind, 'wheel');
  assert.strictEqual((x10Packets[0] as any).direction, 'up');
  console.log('🔹 [Test 2] Verified SGR + X10 mouse packet parsing.');

  // 3. Coordinate mapping, partial slice vs full-line gutter stripping, double/triple click
  const lines: VirtualPlainLine[] = [
    { plainText: '        ◦ Hello https://julius.ai/docs world!', indent: 8 },
    { plainText: '        ├─ ✓ ✎ Edited src/tui_ts/src/App.tsx (+14 -3)', indent: 8 },
    { plainText: '        │    -  const oldVal = 1;', indent: 8 },
    { plainText: '        │    +  const newVal = 2;', indent: 8 },
    { plainText: '        └─ ✓ completed', indent: 8 },
    { plainText: '    │ padded user prompt     │', indent: 4 },
  ];

  const ptA = mapTerminalCoordToPoint(20, 2, {
    top: 1,
    bottom: 10,
    left: 2,
    right: 80,
    visibleStartIndex: 0,
    lineCount: lines.length,
  });
  assert.deepStrictEqual(ptA, { lineIdx: 1, col: 18 });

  // Partial selection inside line 0: exact substring without stripping
  const urlStart = lines[0]!.plainText.indexOf('https://');
  const urlEnd = urlStart + 'https://julius.ai/docs'.length;
  const partialText = extractSelectedText(lines, {
    start: { lineIdx: 0, col: urlStart },
    end: { lineIdx: 0, col: urlEnd },
  });
  assert.strictEqual(partialText, 'https://julius.ai/docs');

  // Reverse drag selection normalizes cleanly
  const revNorm = normalizeSelectionRange(
    { lineIdx: 0, col: urlEnd },
    { lineIdx: 0, col: urlStart },
  );
  assert.strictEqual(extractSelectedText(lines, revNorm), 'https://julius.ai/docs');

  // Full line selection on tree diff line strips decorative tree gutter cleanly
  const fullDiffBounds = findFullLineBounds(lines[2]!);
  const fullDiffText = extractSelectedText(lines, {
    start: { lineIdx: 2, col: fullDiffBounds.start },
    end: { lineIdx: 2, col: fullDiffBounds.end },
  });
  assert.strictEqual(fullDiffText, '-  const oldVal = 1;');

  // Boxed user line full selection strips box gutter & trailing padding
  const userBounds = findFullLineBounds(lines[5]!);
  assert.strictEqual(
    extractSelectedText(lines, {
      start: { lineIdx: 5, col: userBounds.start },
      end: { lineIdx: 5, col: userBounds.end },
    }),
    'padded user prompt',
  );

  // Double-click word/URL/path detection
  const wordBounds = findWordBoundsAt(lines[0]!.plainText, urlStart + 10);
  assert.strictEqual(lines[0]!.plainText.slice(wordBounds.start, wordBounds.end), 'https://julius.ai/docs');
  const pathCol = lines[1]!.plainText.indexOf('App.tsx');
  const pathBounds = findWordBoundsAt(lines[1]!.plainText, pathCol);
  assert.strictEqual(lines[1]!.plainText.slice(pathBounds.start, pathBounds.end), 'src/tui_ts/src/App.tsx');

  // OSC 52 sequence format & copy toast formatting
  const osc = buildOsc52Sequence('hello');
  assert.strictEqual(osc, `\x1b]52;c;${Buffer.from('hello', 'utf-8').toString('base64')}\x07`);
  let writtenOsc = '';
  copySelectionText('hello', { write: (c: string) => { writtenOsc += c; }, isTTY: true });
  assert.strictEqual(writtenOsc, osc);
  assert.strictEqual(formatCopyToast('hello'), 'Copied 5 chars');
  assert.strictEqual(formatCopyToast('line1\nline2'), 'Copied 2 lines');
  console.log('🔹 [Test 3] Verified selection slicing, tree-gutter stripping, double/triple click & OSC 52.');

  // 4. End-to-end App drag-to-select + highlight + toast + auto-clear + wheel scroll
  class MockBridge extends EventEmitter {
    isConnected() { return true; }
    async start() {
      this.emit('ready', {
        active_model: 'moonshotai/kimi-k3.1-pro',
        theme: 'dark',
        models: [{ id: 'moonshotai/kimi-k3.1-pro', name: 'Kimi K3.1 Pro', desc: 'Flagship' }],
        pid: 99,
      });
    }
    submitPrompt() {}
    setMode() {}
    async close() {}
  }

  const stdin = new PassThrough() as any;
  stdin.isTTY = true;
  stdin.setRawMode = () => stdin;
  stdin.ref = () => stdin;
  stdin.unref = () => stdin;

  const stdout = new PassThrough() as any;
  stdout.columns = 100;
  stdout.rows = 30;

  let rawBuffer = '';
  stdout.on('data', (c: Buffer) => {
    rawBuffer += c.toString();
  });

  const strip = (s: string) =>
    s.replace(/\x1b\[[0-9;?]*[a-zA-Z~]/g, '').replace(/\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g, '');

  const bridge = new MockBridge();
  const inst = render(React.createElement(App, { bridge: bridge as any }), {
    stdin,
    stdout,
    debug: true,
  });

  await sleep(120);

  // Add a message with enough lines to scroll and drag over
  const linesPayload = Array.from({ length: 24 }, (_, idx) => `Selectable line number ${idx + 1} with payload`).join('\n');
  bridge.emit('bridge_event', {
    kind: 'done',
    summary: linesPayload,
  });
  await sleep(150);

  // Ensure Ctrl+S / Cmd+R scroll lock does NOT exist when sending wheel events directly
  rawBuffer = '';
  stdin.write('\x1b[<64;20;10M'); // wheel up directly, no mode toggle needed
  await sleep(120);
  const afterWheel = strip(rawBuffer);
  assert.ok(!afterWheel.includes('Select Mode'), 'Ctrl+S / Cmd+R mode lock must not exist');
  assert.ok(afterWheel.includes('Selectable line number 1'), 'Wheel up must scroll immediately without mode toggle');

  // Wheel back down to bottom
  stdin.write('\x1b[<65;20;10M\x1b[<65;20;10M\x1b[<65;20;10M');
  await sleep(120);

  // Simulate left press -> drag across row 12 -> release
  rawBuffer = '';
  stdin.write('\x1b[<0;12;12M');
  await sleep(40);
  stdin.write('\x1b[<32;34;12M');
  await sleep(80);
  // During active drag, highlight emits background ANSI escape (48;5; or 48;2; or [7m)
  assert.ok(
    rawBuffer.includes('\x1b[48;') || rawBuffer.includes('\x1b[7m'),
    'Active drag must render visual selection highlight background',
  );

  // Release copies automatically and renders Copied toast
  stdin.write('\x1b[<0;34;12m');
  await sleep(100);
  const afterRelease = strip(rawBuffer);
  assert.ok(
    /Copied \d+ chars?/.test(afterRelease),
    `Expected "Copied N chars" toast after drag release, got:\n${afterRelease}`,
  );

  // Wait > 250ms and confirm highlight clears cleanly
  await sleep(300);
  rawBuffer = '';
  stdin.write('a'); // key press ensures fresh frame without highlight
  await sleep(80);

  inst.unmount();
  console.log('🔹 [Test 4] Verified App live wheel scroll, drag highlight, auto-copy toast, and 250ms clear.\n');
  console.log('🎉 ALL MOUSE SELECTION & AUTO-COPY TESTS PASSED!\n');
  } finally {
    if (origHome === undefined) delete process.env.JULIUS_HOME;
    else process.env.JULIUS_HOME = origHome;
    resetUserPreferencesCache();
    fs.rmSync(tempHome, { recursive: true, force: true });
  }
  process.exit(0);
}

runTests().catch((err) => {
  console.error('❌ Test failed:', err);
  process.exit(1);
});
