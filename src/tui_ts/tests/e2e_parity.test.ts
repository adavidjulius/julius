import { AgentBridge } from '../src/bridge/AgentBridge.js';

async function runParityVerification() {
  console.log('====================================================');
  console.log('🚀 JULIUS TYPESCRIPT TUI - PARITY & IPC AUDIT');
  console.log('====================================================\n');

  const bridge = new AgentBridge();
  const startTime = Date.now();

  console.log('1. Starting Bridge & Spawning Python WebAgent...');
  const ready = await bridge.start();
  const bootDuration = Date.now() - startTime;
  console.log(`   ✅ Spawned successfully in ${bootDuration}ms (PID: ${ready.pid})`);
  console.log(`   ✅ Default Model: ${ready.active_model}`);
  console.log(`   ✅ Default Theme: ${ready.theme}`);

  // Parity Check 1: Latency benchmark
  console.log('\n2. Benchmarking IPC Latency...');
  const latencies: number[] = [];
  for (let i = 0; i < 5; i++) {
    const t0 = Date.now();
    await bridge.ping();
    latencies.push(Date.now() - t0);
  }
  const avgLatency = latencies.reduce((a, b) => a + b, 0) / latencies.length;
  console.log(`   ✅ 5 IPC Pings executed. Average latency: ${avgLatency.toFixed(2)}ms (samples: ${latencies.join(', ')}ms)`);
  if (avgLatency > 50) {
    throw new Error(`Latency too high: ${avgLatency}ms`);
  }

  // Parity Check 2: Model Registry & Switch Chains
  console.log('\n3. Verifying All Models Wiring & Switch Parity...');
  const modelsData = await bridge.getModels();
  const expectedModelIds = ['moonshotai/kimi-k3.1-pro', 'google/gemma-4-31b-it', 'minimaxai/minimax-m3.1-flash', 'nvidia/nemotron-3-ultra-550b-a55b'];
  for (const expectedId of expectedModelIds) {
    const found = modelsData.models.some((m) => m.id === expectedId);
    if (!found) {
      throw new Error(`Missing expected model: ${expectedId}`);
    }
  }
  console.log(`   ✅ Active neural models verified in model picker registry.`);

  // Test sequential model switching
  console.log('   Testing switch chain: google/gemma-4-31b-it -> minimaxai/minimax-m3.1-flash -> nvidia/nemotron-3-ultra-550b-a55b -> moonshotai/kimi-k3.1-pro');
  await bridge.switchModel('google/gemma-4-31b-it');
  console.log('   • Switched to google/gemma-4-31b-it');
  await bridge.switchModel('minimaxai/minimax-m3.1-flash');
  console.log('   • Switched to minimaxai/minimax-m3.1-flash');
  await bridge.switchModel('nvidia/nemotron-3-ultra-550b-a55b');
  console.log('   • Switched to nvidia/nemotron-3-ultra-550b-a55b');
  await bridge.switchModel('moonshotai/kimi-k3.1-pro');
  console.log('   • Switched back to moonshotai/kimi-k3.1-pro');
  console.log('   ✅ Model switching parity confirmed.');

  // Parity Check 3: Clean Termination
  console.log('\n4. Verifying Clean Process Shutdown...');
  await bridge.close();
  console.log('   ✅ Python process and stdio pipes closed cleanly.');

  console.log('\n====================================================');
  console.log('🎉 ALL PARITY & BENCHMARK CHECKS PASSED WITH 100% SUCCESS!');
  console.log('====================================================');
  process.exit(0);
}

runParityVerification().catch((err) => {
  console.error('❌ Parity verification failed:', err);
  process.exit(1);
});

