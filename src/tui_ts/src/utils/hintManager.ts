import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import type { ShortcutHintsOverride } from '../types.js';

function getHintsFile(): string {
  const baseDir = process.env.JULIUS_HOME || path.join(os.homedir(), '.julius');
  return path.join(baseDir, 'hints_state.json');
}

export const DEFAULT_MAX_HINT_COUNT = 7;
export const SHORTCUT_HINT_TTL_MS = 30 * 24 * 60 * 60 * 1000; // 30 days

interface HintsState {
  counts: Record<string, number>;
}

let inMemoryState: HintsState | null = null;
let cachedHintsFile: string | null = null;

function loadHintsState(): HintsState {
  const hintsFile = getHintsFile();
  if (inMemoryState && cachedHintsFile === hintsFile) return inMemoryState;
  try {
    if (fs.existsSync(hintsFile)) {
      const raw = fs.readFileSync(hintsFile, 'utf-8');
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed.counts === 'object') {
        inMemoryState = parsed as HintsState;
        cachedHintsFile = hintsFile;
        return inMemoryState;
      }
    }
  } catch {
    // Non-blocking fallback
  }
  inMemoryState = { counts: {} };
  cachedHintsFile = hintsFile;
  return inMemoryState;
}

function saveHintsState(state: HintsState): void {
  const hintsFile = getHintsFile();
  inMemoryState = state;
  cachedHintsFile = hintsFile;
  try {
    const dir = path.dirname(hintsFile);
    if (!fs.existsSync(dir)) {
      fs.mkdirSync(dir, { recursive: true });
    }
    fs.writeFileSync(hintsFile, JSON.stringify(state, null, 2), 'utf-8');
  } catch {
    // Non-blocking fallback
  }
}

/**
 * Determine whether onboarding shortcut hints should be shown based on a 30-day TTL
 * and optional user override (`auto` | `show` | `hide`).
 */
export function shouldShowOnboardingHints(
  prefs: { firstUsedAt?: number; shortcutHintsOverride?: ShortcutHintsOverride },
  nowMs: number = Date.now(),
): boolean {
  if (prefs.shortcutHintsOverride === 'show') return true;
  if (prefs.shortcutHintsOverride === 'hide') return false;
  if (!prefs.firstUsedAt) return true;
  return nowMs - prefs.firstUsedAt < SHORTCUT_HINT_TTL_MS;
}

/**
 * Record a shortcut use or step action (e.g. 'ctrl_o', 'ctrl_t', 'ctrl_y', 'ctrl_i', 'status_help', 'f2_model').
 * Persistently increments user familiarity count.
 */
export function recordShortcutUse(key: string): number {
  const state = loadHintsState();
  const current = (state.counts[key] || 0) + 1;
  state.counts[key] = current;
  saveHintsState(state);
  return current;
}

/**
 * Check whether a shortcut suggestion text should still be displayed.
 * 7-Times Rule: Once the user has performed the step or used the shortcut 7 times,
 * the hint suggestion text automatically disappears to keep the UI clean!
 */
export function shouldShowHint(key: string, maxCount: number = DEFAULT_MAX_HINT_COUNT): boolean {
  const state = loadHintsState();
  const count = state.counts[key] || 0;
  return count < maxCount;
}

export function getShortcutCount(key: string): number {
  const state = loadHintsState();
  return state.counts[key] || 0;
}
