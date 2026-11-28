import React from 'react';
import { PassThrough } from 'stream';
import { render } from 'ink';
import { StatusLine } from '../src/components/StatusLine.js';
import { DARK_THEME } from '../src/theme/tokens.js';

console.log('\n====================================================');
console.log('🧪 TESTING STATUS LINE BOUNDING & OVERFLOW IMMUNITY');
console.log('====================================================\n');

const mockStdout = new PassThrough() as any;
mockStdout.columns = 100;
mockStdout.rows = 30;

let lastOutput = '';
mockStdout.on('data', (chunk: Buffer) => {
  lastOutput += chunk.toString();
});

console.log('🔹 [Test 1] Rendering StatusLine in 100 cols with long action text...');
const instance = render(
  React.createElement(StatusLine, {
    appMode: 'accept',
    hintText: '/ for commands',
    runningText: 'Executing bash: find /tmp/desktop -type f -name *simple*',
    theme: DARK_THEME,
    columns: 100,
  }),
  { stdout: mockStdout, debug: true }
);

setTimeout(() => {
  instance.unmount();
  const clean = lastOutput.replace(/\x1b\[[0-9;]*[a-zA-Z]/g, '').trim();
  const lines = clean.split('\n').filter((l) => l.trim().length > 0);

  console.log(`   Rendered line count: ${lines.length}`);
  if (lines.length > 1) {
    console.error(`❌ StatusLine wrapped into ${lines.length} lines:`, lines);
    process.exit(1);
  }
  console.log('   ✅ StatusLine stays strictly confined to 1 row.');

  const renderedText = lines[0] || '';
  console.log(`   Rendered row (${renderedText.length} chars): "${renderedText}"`);

  if (!renderedText.includes('[Accept: Full Access]')) {
    console.error('❌ Missing appMode badge');
    process.exit(1);
  }
  console.log('   ✅ Mode badge rendered.');

  if (!renderedText.includes('/ for commands')) {
    console.error('❌ Missing hint text');
    process.exit(1);
  }
  console.log('   ✅ Hint text rendered.');

  console.log('\n====================================================');
  console.log('🎉 STATUS LINE BOUNDING & OVERFLOW TESTS PASSED!');
  console.log('====================================================\n');
  process.exit(0);
}, 200);
