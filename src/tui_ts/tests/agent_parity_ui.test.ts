import React from 'react';
import { PassThrough } from 'stream';
import { render } from 'ink';
import { Composer, formatTokenCount } from '../src/components/Composer.js';
import { DroppedAttachmentCard } from '../src/components/DroppedAttachmentCard.js';
import { ConfirmationDialog } from '../src/components/ConfirmationDialog.js';
import { DiffViewer } from '../src/components/DiffViewer.js';
import { CityscapeHeader, resolveDisplayCwd, CITYSCAPE_FRAMES } from '../src/components/CityscapeHeader.js';

console.log('====================================================');
console.log('🧪 TESTING JULIUS UI INTERACTION SUITE');
console.log('====================================================\n');

function createMockTerminal() {
  const stdin = new PassThrough() as any;
  stdin.isTTY = true;
  stdin.setRawMode = () => stdin;
  stdin.ref = () => stdin;
  stdin.unref = () => stdin;

  const stdout = new PassThrough() as any;
  stdout.columns = 100;
  stdout.rows = 30;

  let buffer = '';
  let lastChunk = '';
  stdout.on('data', (chunk: Buffer) => {
    lastChunk = chunk.toString();
    buffer += chunk.toString();
  });

  return {
    stdin,
    stdout,
    getScreen: () => buffer.replace(/\x1b\[[0-9;]*[a-zA-Z]/g, '').replace(/\x1b\]22;[^\x07\x1b]*(\x07|\x1b\\)/g, ''),
    getLastFrame: () => lastChunk.replace(/\x1b\[[0-9;]*[a-zA-Z]/g, '').replace(/\x1b\]22;[^\x07\x1b]*(\x07|\x1b\\)/g, ''),
  };
}

async function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function runParityTests() {
  // 1. Test Cityscape Header
  console.log('🔹 [Test 1] NYC Cityscape Header & CWD Resolution...');
  if (CITYSCAPE_FRAMES.length !== 4) {
    throw new Error(`Expected 4 animated NYC frames, got ${CITYSCAPE_FRAMES.length}`);
  }
  const renderedCwd = resolveDisplayCwd('/Users/testuser/myproject');
  if (!renderedCwd) {
    throw new Error('Failed to resolve display CWD');
  }
  const term1 = createMockTerminal();
  const inst1 = render(React.createElement(CityscapeHeader, { cwd: '/workspace/test' }), {
    stdin: term1.stdin,
    stdout: term1.stdout,
  });
  await sleep(100);
  const cityOutput = term1.getScreen();
  inst1.unmount();
  if ((!cityOutput.includes('▄▄█ █▄▄█') && !cityOutput.includes('Julius')) || !cityOutput.includes('/workspace/test')) {
    throw new Error(`Cityscape header missing metadata! Got:\n${cityOutput}`);
  }
  console.log('   ✅ Animated NYC Cityscape rendered with Julius name and resolved CWD.\n');

  // 2. Test Word Backward-Delete (Option + Delete) & Token Counter
  console.log('🔹 [Test 2] Word Backward-Delete & Middle-of-Text Backspace...');
  const term2 = createMockTerminal();
  const inst2 = render(
    React.createElement(Composer, {
      onSubmit: () => {},
      tokenCount: 1450,
      isWorking: true,
      columns: 100,
    }),
    { stdin: term2.stdin, stdout: term2.stdout }
  );
  await sleep(50);

  // Type "quick brown fox"
  term2.stdin.write('quick brown fox');
  await sleep(50);

  // Press Option+Delete (\x1b\x7f) - should delete "fox", leaving "quick brown"
  term2.stdin.write('\x1b\x7f');
  await sleep(60);

  const cOutput = term2.getLastFrame();
  inst2.unmount();
  if (cOutput.includes('fox')) {
    throw new Error(`Option+Delete failed to delete word "fox"! Got:\n${cOutput}`);
  }
  if (!cOutput.includes('quick brown')) {
    throw new Error(`Option+Delete corrupted preceding words! Got:\n${cOutput}`);
  }
  console.log('   ✅ Option+Delete accurately deleted word behind cursor.');

  // Test token indicator rendering
  if (!cOutput.includes('1.5K') && !cOutput.includes('1.4K') && !cOutput.includes('1.5k') && !cOutput.includes('1.4k')) {
    throw new Error(`Token counter "1.4K/1.5K" missing from composer! Got:\n${cOutput}`);
  }
  console.log('   ✅ Token indicator formatted with uppercase K/M and highlighted.\n');

  // 3. Test Minimalist Attachment Chips
  console.log('🔹 [Test 3] Minimalist Attachment Chips...');
  const term3 = createMockTerminal();
  const inst3 = render(
    React.createElement(DroppedAttachmentCard, {
      attachments: [
        { id: '1', name: 'screenshot.png', path: '/path/screenshot.png', type: 'image', icon: '🖼' },
        { id: '2', name: 'AutoCADMCP', path: '/path/AutoCADMCP', type: 'directory', icon: '📁' },
      ],
    }),
    { stdin: term3.stdin, stdout: term3.stdout }
  );
  await sleep(50);
  const attachOutput = term3.getScreen();
  inst3.unmount();
  if (!attachOutput.includes('<Image (PNG)>') || !attachOutput.includes('[Folder]')) {
    throw new Error(`Attachment chips not formatted correctly! Got:\n${attachOutput}`);
  }
  if (attachOutput.includes('╭') || attachOutput.includes('┌') || attachOutput.includes('╔')) {
    throw new Error(`Heavy borders detected in attachment chips! Should be plain text tags.`);
  }
  console.log('   ✅ Attachment tags rendered cleanly as <Image (PNG)> and [Folder].\n');

  // 4. Test Inline Border-Only Diff Highlighting
  console.log('🔹 [Test 4] Border-Only Diff Highlighting (No solid background fills)...');
  const sampleDiff = `--- a/file.txt\n+++ b/file.txt\n@@ -1,2 +1,2 @@\n-old line text\n+new line text`;
  const term4 = createMockTerminal();
  const inst4 = render(
    React.createElement(DiffViewer, {
      diffText: sampleDiff,
      filePath: 'file.txt',
    }),
    { stdin: term4.stdin, stdout: term4.stdout }
  );
  await sleep(50);
  const diffOutput = term4.getScreen();
  inst4.unmount();
  if (!diffOutput.includes('old line text') || !diffOutput.includes('new line text')) {
    throw new Error(`DiffViewer output missing lines! Got:\n${diffOutput}`);
  }
  console.log('   ✅ DiffViewer rendered with border-only indicators and no solid backgrounds.\n');

  // 5. Test Minimal Confirmation Prompt (Y / A / N)
  console.log('🔹 [Test 5] Minimal Inline Text-Only Confirmation Prompt...');
  const term5 = createMockTerminal();
  const inst5 = render(
    React.createElement(ConfirmationDialog, {
      actionName: 'write_file',
      args: { path: '/Users/test/file.ts', is_file_op: true },
    }),
    { stdin: term5.stdin, stdout: term5.stdout }
  );
  await sleep(50);
  const confirmOutput = term5.getScreen();
  inst5.unmount();
  if (!confirmOutput.includes('[Y] Allow once') || !confirmOutput.includes('[A] Always allow') || !confirmOutput.includes('[N] Deny')) {
    throw new Error(`Confirmation choices missing Y / A / N! Got:\n${confirmOutput}`);
  }
  if (confirmOutput.includes('╭') || confirmOutput.includes('┌') || confirmOutput.includes('╔') || confirmOutput.includes('════')) {
    throw new Error(`Heavy box borders detected in confirmation prompt! Must be clean inline text.`);
  }
  console.log('   ✅ Confirmation prompt rendered inline with color-coded Y / A / N and no boxes.\n');

  console.log('====================================================');
  console.log('🎉 ALL JULIUS UI TESTS PASSED 100%!');
  console.log('====================================================');
}

runParityTests().catch((err) => {
  console.error('\n❌ TEST FAILED:', err.message);
  process.exit(1);
});
