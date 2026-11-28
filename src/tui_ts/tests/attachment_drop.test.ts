import assert from 'node:assert';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { fileURLToPath } from 'node:url';
import React from 'react';
import { PassThrough } from 'node:stream';
import { render } from 'ink';
import { extractDroppedPaths, getAttachmentDetails } from '../src/utils/fileDetector.js';
import { DroppedAttachmentCard } from '../src/components/DroppedAttachmentCard.js';
import { Composer } from '../src/components/Composer.js';
import type { AttachmentItem } from '../src/types.js';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

console.log('========================================================');
console.log('🧪 RUNNING ATTACHMENT DROP & MULTIMODAL TEST SUITE');
console.log('========================================================\n');

async function runTests() {
  // Test 1: extractDroppedPaths
  console.log('🔹 [Test 1] Testing path extraction from quoted, URL, and raw drops...');
  const homeDir = os.homedir();
  assert.strictEqual(fs.existsSync(homeDir), true, 'Home directory must exist');

  // Single quoted
  const quoted = `'${homeDir}'`;
  const extractedQuoted = extractDroppedPaths(quoted);
  assert.ok(extractedQuoted.includes(homeDir), `Expected ${homeDir} in ${JSON.stringify(extractedQuoted)}`);

  // Double quoted
  const doubleQuoted = `"${homeDir}"`;
  const extractedDouble = extractDroppedPaths(doubleQuoted);
  assert.ok(extractedDouble.includes(homeDir), `Expected ${homeDir} in ${JSON.stringify(extractedDouble)}`);

  // File URL
  const fileUrl = `file://${homeDir}`;
  const extractedUrl = extractDroppedPaths(fileUrl);
  assert.ok(extractedUrl.includes(homeDir), `Expected ${homeDir} in ${JSON.stringify(extractedUrl)}`);

  // Non-existent & system root filtering
  assert.deepStrictEqual(extractDroppedPaths('/'), []);
  assert.deepStrictEqual(extractDroppedPaths('/bin'), []);
  assert.deepStrictEqual(extractDroppedPaths('/help'), []);
  assert.deepStrictEqual(extractDroppedPaths('/some/non/existent/random/path/xyz'), []);
  console.log('✅ [Test 1 Passed] Path extraction verified.\n');

  // Test 2: getAttachmentDetails
  console.log('🔹 [Test 2] Testing attachment metadata & type detection...');
  const dirDetails = getAttachmentDetails(homeDir);
  assert.strictEqual(dirDetails.type, 'directory');
  assert.strictEqual(dirDetails.icon, '📁');
  assert.strictEqual(dirDetails.name, path.basename(homeDir));

  const pkgPath = path.resolve(__dirname, '../package.json');
  if (fs.existsSync(pkgPath)) {
    const codeDetails = getAttachmentDetails(pkgPath);
    assert.strictEqual(codeDetails.type, 'code');
    assert.strictEqual(codeDetails.icon, '⚡');
    assert.ok(codeDetails.sizeFormatted);
  }
  console.log('✅ [Test 2 Passed] Attachment metadata verified.\n');

  // Test 3: DroppedAttachmentCard ink render
  console.log('🔹 [Test 3] Testing DroppedAttachmentCard ASCII layout...');
  const mockStdout = new PassThrough() as any;
  mockStdout.columns = 80;
  mockStdout.rows = 24;

  let buffer = '';
  mockStdout.on('data', (c: Buffer) => {
    buffer += c.toString();
  });

  const attachments: AttachmentItem[] = [
    {
      id: 'att_img',
      name: 'screenshot.png',
      path: '/mock/desktop/screenshot.png',
      type: 'image',
      icon: '🖼️ ',
      sizeFormatted: '124.5 KB',
    },
    {
      id: 'att_doc',
      name: 'notes.md',
      path: '/mock/desktop/notes.md',
      type: 'document',
      icon: '📄',
      sizeFormatted: '1.2 KB',
    },
  ];

  const cardInstance = render(
    React.createElement(DroppedAttachmentCard, { attachments, columns: 80 }),
    { stdout: mockStdout, debug: true }
  );

  await new Promise((r) => setTimeout(r, 100));
  const cleanFrame = buffer.replace(/\x1b\[[0-9;]*[a-zA-Z]/g, '');

  assert.ok(cleanFrame.includes('<Image (PNG)>') || cleanFrame.includes('Image'), 'Should list common name Image (PNG)');
  assert.ok(cleanFrame.includes('<Markdown>') || cleanFrame.includes('Markdown'), 'Should list common name Markdown');
  assert.ok(cleanFrame.includes('[Esc to remove]'), 'Should contain detach hint');
  cardInstance.unmount();
  console.log('✅ [Test 3 Passed] DroppedAttachmentCard renders correctly.\n');

  console.log('🎉 ALL ATTACHMENT TESTS PASSED PERFECTLY!');
}

runTests().catch((err) => {
  console.error('❌ Test failed:', err);
  process.exit(1);
});
