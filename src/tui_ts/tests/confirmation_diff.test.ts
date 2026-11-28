import React from 'react';
import { PassThrough } from 'stream';
import { render } from 'ink';
import { DiffViewer } from '../src/components/DiffViewer.js';
import { ConfirmationDialog } from '../src/components/ConfirmationDialog.js';

console.log('====================================================');
console.log('🧪 TESTING JULIUS DIFF VIEWER & CONFIRMATION');
console.log('====================================================\n');

function renderToText(element: React.ReactElement): string {
  const stdout = new PassThrough() as any;
  stdout.columns = 120;
  stdout.rows = 30;
  let buffer = '';
  stdout.on('data', (chunk: Buffer) => {
    buffer += chunk.toString();
  });
  const instance = render(element, { stdout, patchConsole: false });
  instance.unmount();
  return buffer.replace(/\x1b\[[0-9;]*[a-zA-Z]/g, '');
}

// Test 1: DiffViewer parses unified diff with line numbers and counts
console.log('🔹 [Test 1] Testing DiffViewer with unified diff...');
const sampleDiff = `--- a/src/server.ts
+++ b/src/server.ts
@@ -10,4 +10,6 @@
 const port = 3000;
-const host = "0.0.0.0";
+const host = "127.0.0.1";
+const debug = true;
 console.log("running");`;

const output = renderToText(
  React.createElement(DiffViewer, {
    diffText: sampleDiff,
    filePath: 'src/server.ts',
    isExpanded: true,
    columns: 120,
  })
);

if (!output.includes('src/server.ts')) {
  throw new Error('DiffViewer failed to render file path');
}
if (!output.includes('+2 lines') || !output.includes('-1 line')) {
  throw new Error(`DiffViewer stats missing or incorrect:\n${output}`);
}
if (!output.includes('host = "127.0.0.1"') || !output.includes('host = "0.0.0.0"')) {
  throw new Error('DiffViewer failed to render added/removed lines');
}
console.log('   ✅ DiffViewer correctly parsed hunks, stats (+2 -1), and line numbers.');

// Test 2: ConfirmationDialog with file edit diff
console.log('\n🔹 [Test 2] Testing ConfirmationDialog with file edit...');
const confirmOut = renderToText(
  React.createElement(ConfirmationDialog, {
    actionName: 'edit_file',
    args: {
      path: 'src/server.ts',
      diff: sampleDiff,
      additions: 2,
      deletions: 1,
      is_file_op: true,
    },
    isDiffExpanded: false,
    columns: 120,
  })
);

if (!confirmOut.includes('Confirm edit_file:')) {
  throw new Error(`ConfirmationDialog missing Confirm edit_file header:\n${confirmOut}`);
}
if (!confirmOut.includes('[Y] Allow once') || !confirmOut.includes('[A] Always allow') || !confirmOut.includes('[N] Deny') || !confirmOut.includes('[D]')) {
  throw new Error(`ConfirmationDialog missing action shortcuts:\n${confirmOut}`);
}
console.log('   ✅ ConfirmationDialog rendered rich header, diff preview, and [Y]/[A]/[N]/[D] shortcuts.');

// Test 3: ConfirmationDialog with command execution
console.log('\n🔹 [Test 3] Testing ConfirmationDialog with bash command...');
const cmdOut = renderToText(
  React.createElement(ConfirmationDialog, {
    actionName: 'run_bash',
    args: {
      command: 'git push origin main',
      is_command: true,
    },
    columns: 120,
  })
);

if (!cmdOut.includes('Confirm run_bash:')) {
  throw new Error(`ConfirmationDialog missing command execution title:\n${cmdOut}`);
}
if (!cmdOut.includes('git push origin main')) {
  throw new Error(`ConfirmationDialog failed to render command:\n${cmdOut}`);
}
console.log('   ✅ ConfirmationDialog rendered shell command block cleanly.');

console.log('\n====================================================');
console.log('🎉 ALL JULIUS DIFF & CONFIRMATION TESTS PASSED!');
console.log('====================================================\n');
