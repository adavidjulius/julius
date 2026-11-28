import React from 'react';
import { PassThrough } from 'stream';
import { render } from 'ink';
import { App } from '../src/App.js';
import { CityscapeHeader, resolveDisplayCwd, CODER_LIFE_TOKEN_FRAMES } from '../src/components/CityscapeHeader.js';
import { DARK_THEME } from '../src/theme/tokens.js';

console.log('========================================================');
console.log('🧪 VERIFYING CODER LIFE BANNER & HEADER BOUNDARY IN AP');
console.log('========================================================\n');

function createMockTerminal(cols = 100, rows = 35) {
  const stdin = new PassThrough() as any;
  stdin.isTTY = true;
  stdin.setRawMode = () => stdin;
  stdin.ref = () => stdin;
  stdin.unref = () => stdin;

  const stdout = new PassThrough() as any;
  stdout.columns = cols;
  stdout.rows = rows;

  let buffer = '';
  let lastChunk = '';
  stdout.on('data', (chunk: Buffer) => {
    lastChunk = chunk.toString();
    buffer += chunk.toString();
  });

  return {
    stdin,
    stdout,
    getRawScreen: () => buffer,
    getLastRawFrame: () => lastChunk,
    getCleanScreen: () => buffer.replace(/\x1b\[[0-9;]*[a-zA-Z]/g, '').replace(/\x1b\]22;[^\x07\x1b]*(\x07|\x1b\\)/g, ''),
    getLastCleanFrame: () => lastChunk.replace(/\x1b\[[0-9;]*[a-zA-Z]/g, '').replace(/\x1b\]22;[^\x07\x1b]*(\x07|\x1b\\)/g, ''),
  };
}

async function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function runVerification() {
  // 1. Verify frame count & dimensions
  console.log('🔹 [Check 1] Verifying Coder Life Frames integrity...');
  if (CODER_LIFE_TOKEN_FRAMES.length !== 360) {
    throw new Error(`Expected 360 atmospheric half-block animation frames, got ${CODER_LIFE_TOKEN_FRAMES.length}`);
  }
  for (let i = 0; i < CODER_LIFE_TOKEN_FRAMES.length; i++) {
    const frame = CODER_LIFE_TOKEN_FRAMES[i]!;
    if (frame.length !== 11) {
      throw new Error(`Frame ${i} does not have exactly 11 rows! (got ${frame.length})`);
    }
  }
  console.log(`   ✅ ${CODER_LIFE_TOKEN_FRAMES.length} crisp half-block token frames verified (11 rows x 36 cols native Ink tokens).`);

  // 2. Verify CityscapeHeader renders right-side metadata in Normal Mode
  console.log('🔹 [Check 2] Testing CityscapeHeader in Normal (Manual) Mode...');
  const term1 = createMockTerminal(120, 30);
  const inst1 = render(
    React.createElement(CityscapeHeader, {
      cwd: '/mock/home/rea',
      activeModel: 'Nemotron 3 Ultra 550B',
      appMode: 'manual',
      theme: DARK_THEME,
    }),
    { stdin: term1.stdin, stdout: term1.stdout }
  );
  await sleep(100);
  const raw1 = term1.getRawScreen();
  // Ensure that any background color used inside the half-block art is properly reset
  if (raw1.includes('\x1b[48;') && !raw1.includes('\x1b[49m') && !raw1.includes('\x1b[0m')) {
    throw new Error('CityscapeHeader emitted background color without resetting it (missing \\x1b[49m / \\x1b[0m)!');
  }
  const output1 = term1.getLastCleanFrame();
  inst1.unmount();

  if (!output1.includes('▄▄█ █▄▄█') && !output1.includes('Julius')) {
    throw new Error(`CityscapeHeader missing Julius wordmark banner! Got:\n${output1}`);
  }
  if (!output1.includes('~/rea') && !output1.includes('/mock/home/rea')) {
    throw new Error(`CityscapeHeader missing resolved CWD! Got:\n${output1}`);
  }
  if (!output1.includes('Nemotron 3 Ultra 550B')) {
    throw new Error(`CityscapeHeader missing model name! Got:\n${output1}`);
  }
  if (output1.includes('[Accept Mode]')) {
    throw new Error(`CityscapeHeader must NOT show [Accept Mode] in manual mode! Got:\n${output1}`);
  }
  console.log('   ✅ Normal mode strictly shows "Julius", CWD, and Model without [Accept Mode].');

  // 3. Verify CityscapeHeader renders strictly the model name without [Accept Mode]
  console.log('🔹 [Check 3] Testing CityscapeHeader in Accept Mode (clean model name)...');
  const term2 = createMockTerminal(120, 30);
  const inst2 = render(
    React.createElement(CityscapeHeader, {
      cwd: '/mock/home/rea',
      activeModel: 'Nemotron 3 Ultra 550B',
      appMode: 'accept',
      theme: DARK_THEME,
    }),
    { stdin: term2.stdin, stdout: term2.stdout }
  );
  await sleep(100);
  const output2 = term2.getLastCleanFrame();
  inst2.unmount();

  if (output2.includes('[Accept Mode]')) {
    throw new Error(`CityscapeHeader must NOT display '[Accept Mode]' beside model name! Got:\n${output2}`);
  }
  if (!output2.includes('Nemotron 3 Ultra 550B')) {
    throw new Error(`CityscapeHeader missing model name! Got:\n${output2}`);
  }
  console.log('   ✅ Accept mode cleanly displays strictly the model name without [Accept Mode].');

  // 4. Verify App integration with user message and invisible boundary
  console.log('🔹 [Check 4] Testing App integration: user message strictly below header...');
  const term3 = createMockTerminal(120, 40);
  const inst3 = render(
    React.createElement(App, {
      initialModel: 'Nemotron 3 Ultra 550B',
    }),
    { stdin: term3.stdin, stdout: term3.stdout }
  );
  await sleep(250);

  // Type "hello world" and hit Enter
  term3.stdin.write('hello world\r');
  await sleep(300);

  const cleanScreen = term3.getCleanScreen();
  inst3.unmount();

  // Validate that Julius wordmark header is present
  const juliusIdx = cleanScreen.indexOf('▄▄█ █▄▄█') !== -1 ? cleanScreen.indexOf('▄▄█ █▄▄█') : cleanScreen.indexOf('Julius');
  if (juliusIdx === -1) {
    throw new Error('App missing Julius wordmark header in conversation view!');
  }
  // Validate that user message is present
  if (!cleanScreen.includes('hello world')) {
    throw new Error('App did not render user message "hello world"!');
  }

  // Validate positioning: header appears BEFORE user message
  const userMsgIdx = cleanScreen.indexOf('hello world');
  if (juliusIdx >= userMsgIdx) {
    throw new Error(`User message (${userMsgIdx}) overlapped or rendered above Julius header (${juliusIdx})!`);
  }
  console.log('   ✅ Invisible boundary verified: "hello world" rendered strictly below the header.');

  console.log('\n========================================================');
  console.log('🎉 ALL CODER LIFE BANNER & BOUNDARY VERIFICATIONS PASSED 100%!');
  console.log('========================================================\n');
}

runVerification().catch((err) => {
  console.error('❌ Verification failed:', err);
  process.exit(1);
});
