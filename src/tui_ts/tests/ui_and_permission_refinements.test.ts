import React from 'react';
import { PassThrough } from 'stream';
import { render } from 'ink';
import { ConfirmationDialog } from '../src/components/ConfirmationDialog.js';
import { ToastNotification } from '../src/components/ToastNotification.js';
import { StatusLine } from '../src/components/StatusLine.js';
import { Composer } from '../src/components/Composer.js';
import { sanitizeAssistantText } from '../src/components/AssistantMessage.js';
import { DARK_THEME } from '../src/theme/tokens.js';

console.log('========================================================');
console.log('🧪 TESTING UI, PERMISSION & REFINEMENT FIXES');
console.log('========================================================\n');

function renderComponent(element: React.ReactElement, cols: number = 80): string {
  const stream = new PassThrough() as any;
  stream.columns = cols;
  stream.rows = 24;
  let out = '';
  stream.on('data', (d: Buffer) => {
    out += d.toString();
  });
  const inst = render(element, { stdout: stream, debug: true });
  inst.unmount();
  return out.replace(/\x1b\[[0-9;]*[a-zA-Z]/g, '');
}

// ----------------------------------------------------
// TEST 1: Compact Yes/No Box, No Border Line, No Emojis
// ----------------------------------------------------
console.log('🔹 [Test 1] Testing ConfirmationDialog styling & structure...');
const confirmFrame = renderComponent(
  React.createElement(ConfirmationDialog, {
    actionName: 'list_dir',
    args: { path: '/mock/desktop', _outside_workspace: true },
    theme: DARK_THEME,
    columns: 80,
  })
);

// 1. Must NOT contain warning emoji ⚠️
if (confirmFrame.includes('⚠️')) {
  throw new Error('ConfirmationDialog must not contain any emojis!');
}

// 2. Must contain structured title and action
if (!confirmFrame.includes('Permission Request') || !confirmFrame.includes('list_dir')) {
  throw new Error('ConfirmationDialog missing Permission Request title or action name!');
}

// 3. Must contain clean prompt options without 1, 2, 3
if (!confirmFrame.includes('[Y] Allow once') || !confirmFrame.includes('[A] Always allow') || !confirmFrame.includes('[N] Deny')) {
  throw new Error('ConfirmationDialog must contain [Y] Allow once, [A] Always allow, [N] Deny!');
}

// 4. Must NOT contain horizontal rule divider line (─ repeated)
if (confirmFrame.includes('───────────────────')) {
  throw new Error('ConfirmationDialog should have visible divider border line removed!');
}

console.log('   ✅ ConfirmationDialog has no border line, no emojis, compact layout, and clean Y/A/N prompt.\n');

// ----------------------------------------------------
// TEST 2: ToastNotification as Plain Text (No Border, No Checkmark)
// ----------------------------------------------------
console.log('🔹 [Test 2] Testing ToastNotification plain text rendering...');
const toastFrame = renderComponent(
  React.createElement(ToastNotification, {
    message: 'Model switched to Nemotron 3 Ultra',
    theme: DARK_THEME,
  })
);

// 1. Must contain message text
if (!toastFrame.includes('Model switched to Nemotron 3 Ultra')) {
  throw new Error('ToastNotification missing message text!');
}

// 2. Must NOT contain checkmark emoji or rounded border
if (toastFrame.includes('✓') || toastFrame.includes('╭') || toastFrame.includes('╰')) {
  throw new Error('ToastNotification must not have borders or checkmark emojis!');
}

console.log('   ✅ ToastNotification renders as simple, plain status text without borders.\n');

// ----------------------------------------------------
// TEST 3: StatusLine Minimal Bottom-Right (No Ctrl+I hint)
// ----------------------------------------------------
console.log('🔹 [Test 3] Testing StatusLine bottom-right status text & absence of Ctrl+I...');
const statusFrame = renderComponent(
  React.createElement(StatusLine, {
    runningText: 'Executing commands...',
    appMode: 'auto',
    theme: DARK_THEME,
    columns: 100,
  }),
  100
);

// 1. Must contain active execution text
if (!statusFrame.includes('Executing commands...')) {
  throw new Error('StatusLine missing running action text!');
}

// 2. Must NOT contain Ctrl+I hint
if (statusFrame.includes('Ctrl+I')) {
  throw new Error('StatusLine must NOT display [Ctrl+I] hint!');
}

console.log('   ✅ StatusLine bottom-right strictly shows active status text without Ctrl+I.\n');

// ----------------------------------------------------
// TEST 4: Composer Thin Single Border & Thin Cursor
// ----------------------------------------------------
console.log('🔹 [Test 4] Testing Composer thin cursor & single border...');
const composerFrame = renderComponent(
  React.createElement(Composer, {
    onSubmit: () => {},
    isFocused: true,
    placeholder: 'Ask Julius anything',
    theme: DARK_THEME,
    columns: 80,
  })
);

// 1. Must NOT contain thick block cursor █
if (composerFrame.includes('█')) {
  throw new Error('Composer must not use thick block cursor █!');
}

// 2. Must contain thin cursor │
if (!composerFrame.includes('│')) {
  throw new Error('Composer should use thin cursor │!');
}

// 3. Must use single border (┌, ─, ┐, └, ┘) instead of rounded border (╭, ╰)
if (composerFrame.includes('╭') || composerFrame.includes('╰')) {
  throw new Error('Composer must use uniform single thin border instead of rounded border!');
}
if (!composerFrame.includes('┌') && !composerFrame.includes('─')) {
  throw new Error('Composer missing single border characters!');
}

console.log('   ✅ Composer renders with thin cursor │ and uniform thin single border.\n');

// ----------------------------------------------------
// TEST 5: Degenerate "Julius:" Prefix Stripping
// ----------------------------------------------------
console.log('🔹 [Test 5] Testing sanitizeAssistantText degenerate prefix elimination...');
const corrupted = 'Julius:\nJulius: Let me first inspect the AutoCAD scripts.\nJulius:\n';
const sanitized = sanitizeAssistantText(corrupted);

if (sanitized.includes('Julius:')) {
  throw new Error(`Degenerate "Julius:" prefixes were not cleanly removed! Got:\n${sanitized}`);
}
if (!sanitized.includes('Let me first inspect the AutoCAD scripts.')) {
  throw new Error('Valid content was lost during sanitization!');
}

console.log('   ✅ Compounding "Julius:" echo prefixes completely eliminated.\n');

console.log('========================================================');
console.log('🎉 ALL UI, PERMISSION & REFINEMENT TESTS PASSED 100%!');
console.log('========================================================');
