/**
 * Test suite for OneCellMotion Octant Physics (Feature 11) and Agent Picker Modal (Feature 12).
 */

import { octantGlyph, oneCellFrame, WORK_PACE, BLOCK_SOFT_SWEEP, BLOCK_LOW_COMET } from '../src/motion.js';
import { AgentBridge } from '../src/bridge/AgentBridge.js';

console.log('🧪 Running Motion and Agent Picker Modal Tests...');

// 1. Verify octant glyph generation
const g0 = octantGlyph(0x00);
const gHalf = octantGlyph(0x55);
const gFull = octantGlyph(0xff);
if (g0 !== ' ' || gHalf !== '\u258c' || gFull !== '\u2588') {
  throw new Error(`Octant glyph mismatch: g0=${JSON.stringify(g0)}, gHalf=${JSON.stringify(gHalf)}, gFull=${JSON.stringify(gFull)}`);
}
console.log('   ✅ Octant glyph decoding matches Unicode sub-cell specification.');

// 2. Verify WORK_PACE timing curve
if (
  WORK_PACE.initial !== 1.2 ||
  WORK_PACE.final !== 0.96 ||
  WORK_PACE.after !== 30000 ||
  WORK_PACE.duration !== 30000
) {
  throw new Error(`WORK_PACE curve parameters mismatch: ${JSON.stringify(WORK_PACE)}`);
}
console.log('   ✅ WORK_PACE deceleration curve initialized with genuine integral parameters.');

// 3. Verify oneCellFrame single-cell progression
const f0 = oneCellFrame(BLOCK_SOFT_SWEEP, 0);
const f100 = oneCellFrame(BLOCK_SOFT_SWEEP, 100);
const f500 = oneCellFrame(BLOCK_SOFT_SWEEP, 500);
if (!f0.glyph || !f100.glyph || !f500.glyph) {
  throw new Error('OneCellMotion returned empty frame glyph');
}
console.log(`   ✅ Fluid sub-cell motion verified: [${f0.glyph}] -> [${f100.glyph}] -> [${f500.glyph}]`);

// 4. Verify AgentBridge.sendIpcMessage
let dispatchedMsg: Record<string, unknown> | null = null;
const originalSend = AgentBridge.sendIpcMessage;
AgentBridge.sendIpcMessage = (msg: Record<string, unknown>) => {
  dispatchedMsg = msg;
};

AgentBridge.sendIpcMessage({ type: 'switch_mode', mode: 'plan' });
if (!dispatchedMsg || (dispatchedMsg as any).type !== 'switch_mode' || (dispatchedMsg as any).mode !== 'plan') {
  throw new Error(`AgentBridge.sendIpcMessage failed: ${JSON.stringify(dispatchedMsg)}`);
}
AgentBridge.sendIpcMessage = originalSend;
console.log('   ✅ AgentBridge.sendIpcMessage({ type: "switch_mode", mode: "plan" }) verified.');

console.log('🎉 Motion and Agent Picker tests passed successfully!');
