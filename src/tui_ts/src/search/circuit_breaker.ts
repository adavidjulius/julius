export type BreakerState = 'closed' | 'open' | 'half_open';

export interface EngineBreakerStatus {
  state: BreakerState;
  failures: number;
  openedUntil: number;
  lastError?: string;
}

export class CircuitBreaker {
  private readonly failureThreshold: number;
  private readonly cooldownMs: number;
  private readonly nowFn: () => number;
  private readonly engines = new Map<string, EngineBreakerStatus>();

  constructor(options?: { failureThreshold?: number; cooldownMs?: number; nowFn?: () => number }) {
    this.failureThreshold = options?.failureThreshold ?? 3;
    this.cooldownMs = options?.cooldownMs ?? 60_000;
    this.nowFn = options?.nowFn ?? (() => Date.now());
  }

  public canExecute(engine: string): boolean {
    const rec = this.engines.get(engine);
    if (!rec) return true;
    if (rec.state === 'closed') return true;

    const now = this.nowFn();
    if (rec.state === 'open') {
      if (now >= rec.openedUntil) {
        rec.state = 'half_open';
        return true;
      }
      return false;
    }

    // half_open allows a single probe
    return true;
  }

  public recordSuccess(engine: string): void {
    this.engines.set(engine, {
      state: 'closed',
      failures: 0,
      openedUntil: 0,
    });
  }

  public recordFailure(engine: string, errorMessage?: string, immediateOpen = false): void {
    const now = this.nowFn();
    const prev = this.engines.get(engine) ?? { state: 'closed' as BreakerState, failures: 0, openedUntil: 0 };
    const failures = prev.failures + 1;

    if (immediateOpen || prev.state === 'half_open' || failures >= this.failureThreshold) {
      this.engines.set(engine, {
        state: 'open',
        failures,
        openedUntil: now + this.cooldownMs,
        lastError: errorMessage,
      });
      return;
    }

    this.engines.set(engine, {
      state: 'closed',
      failures,
      openedUntil: 0,
      lastError: errorMessage,
    });
  }

  public getState(engine: string): EngineBreakerStatus {
    const rec = this.engines.get(engine);
    if (!rec) return { state: 'closed', failures: 0, openedUntil: 0 };
    if (rec.state === 'open' && this.nowFn() >= rec.openedUntil) {
      return { ...rec, state: 'half_open' };
    }
    return { ...rec };
  }

  public getSnapshot(): Record<string, EngineBreakerStatus> {
    const out: Record<string, EngineBreakerStatus> = {};
    for (const [k] of this.engines) {
      out[k] = this.getState(k);
    }
    return out;
  }

  public reset(engine?: string): void {
    if (engine) {
      this.engines.delete(engine);
    } else {
      this.engines.clear();
    }
  }
}

export const defaultCircuitBreaker = new CircuitBreaker();
