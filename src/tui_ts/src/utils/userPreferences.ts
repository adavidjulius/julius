import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import type { ReasoningEffort, ShortcutHintsOverride, UserPreferences } from '../types.js';

function getPrefsDir(): string {
  return process.env.JULIUS_HOME || path.join(os.homedir(), '.julius');
}

function getPrefsFile(): string {
  return path.join(getPrefsDir(), 'preferences.json');
}

function getLegacyPrefsFile(): string {
  return path.join(getPrefsDir(), 'user_preferences.json');
}

let inMemoryPrefs: UserPreferences | null = null;
let cachedPrefsPath: string | null = null;

function atomicWriteJson(filePath: string, data: unknown): void {
  const dir = path.dirname(filePath);
  if (!fs.existsSync(dir)) {
    fs.mkdirSync(dir, { recursive: true });
  }
  const tmpFile = `${filePath}.tmp.${process.pid}.${Math.random().toString(36).slice(2, 8)}`;
  fs.writeFileSync(tmpFile, JSON.stringify(data, null, 2), 'utf-8');
  fs.renameSync(tmpFile, filePath);
}

export function resetUserPreferencesCache(): void {
  inMemoryPrefs = null;
  cachedPrefsPath = null;
}

export function loadUserPreferences(customFile?: string): UserPreferences {
  const prefsFile = customFile || getPrefsFile();
  if (inMemoryPrefs && cachedPrefsPath === prefsFile) {
    return inMemoryPrefs;
  }
  try {
    if (fs.existsSync(prefsFile)) {
      const raw = fs.readFileSync(prefsFile, 'utf-8');
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === 'object') {
        inMemoryPrefs = parsed as UserPreferences;
        cachedPrefsPath = prefsFile;
        return inMemoryPrefs;
      }
    } else if (!customFile && fs.existsSync(getLegacyPrefsFile())) {
      const raw = fs.readFileSync(getLegacyPrefsFile(), 'utf-8');
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed === 'object') {
        inMemoryPrefs = parsed as UserPreferences;
        cachedPrefsPath = prefsFile;
        return inMemoryPrefs;
      }
    }
  } catch {
    // Non-blocking fallback
  }
  inMemoryPrefs = {};
  cachedPrefsPath = prefsFile;
  return inMemoryPrefs;
}

export function saveUserPreferences(
  updates: Partial<UserPreferences>,
  customFile?: string,
): UserPreferences {
  const prefsFile = customFile || getPrefsFile();
  const current = loadUserPreferences(prefsFile);
  const updated: UserPreferences = { ...current, ...updates };
  inMemoryPrefs = updated;
  cachedPrefsPath = prefsFile;
  try {
    atomicWriteJson(prefsFile, updated);
  } catch {
    // Non-blocking fallback
  }
  return updated;
}

/**
 * Initialize `firstUsedAt` atomically on first TUI launch when absent.
 */
export function ensureFirstUsedAt(
  nowMs: number = Date.now(),
  customFile?: string,
): UserPreferences {
  const prefsFile = customFile || getPrefsFile();
  const current = loadUserPreferences(prefsFile);
  if (typeof current.firstUsedAt === 'number' && Number.isFinite(current.firstUsedAt) && current.firstUsedAt > 0) {
    return current;
  }
  return saveUserPreferences({ firstUsedAt: nowMs }, prefsFile);
}

export function getShortcutHintsOverride(customFile?: string): ShortcutHintsOverride {
  const prefs = loadUserPreferences(customFile);
  return prefs.shortcutHintsOverride || 'auto';
}

export function saveShortcutHintsOverride(
  override: ShortcutHintsOverride,
  customFile?: string,
): UserPreferences {
  return saveUserPreferences({ shortcutHintsOverride: override }, customFile);
}

function readTomlModelFallback(): string | null {
  const candidates = [
    path.join(getPrefsDir(), 'config.toml'),
    path.join(os.homedir(), '.config', 'julius', 'config.toml'),
  ];
  for (const cfgPath of candidates) {
    try {
      if (!fs.existsSync(cfgPath)) continue;
      const raw = fs.readFileSync(cfgPath, 'utf-8');
      const match = raw.match(/^\s*model\s*=\s*["']([^"']+)["']/m);
      if (match && match[1]) {
        return match[1].trim();
      }
    } catch {
      // ignore fallback read failures
    }
  }
  return null;
}

export function getLastUsedModel(): string | null {
  const prefs = loadUserPreferences();
  return prefs.last_model || readTomlModelFallback();
}

export function saveLastUsedModel(modelId: string): void {
  if (!modelId) return;
  saveUserPreferences({ last_model: modelId });
  try {
    const cfgDir = getPrefsDir();
    const cfgPath = path.join(cfgDir, 'config.toml');
    const legacyPath = path.join(os.homedir(), '.config', 'julius', 'config.toml');
    fs.mkdirSync(cfgDir, { recursive: true });
    let nextContent = '';
    if (fs.existsSync(cfgPath)) {
      let raw = fs.readFileSync(cfgPath, 'utf-8');
      if (/^model\s*=\s*/m.test(raw)) {
        raw = raw.replace(/^model\s*=.*$/m, `model = "${modelId}"`);
      } else {
        raw += `\nmodel = "${modelId}"\n`;
      }
      nextContent = raw;
    } else {
      nextContent = `# Julius Configuration\nmodel = "${modelId}"\n`;
    }
    fs.writeFileSync(cfgPath, nextContent, 'utf-8');
    if (legacyPath !== cfgPath && fs.existsSync(legacyPath)) {
      let legacyRaw = fs.readFileSync(legacyPath, 'utf-8');
      if (/^model\s*=\s*/m.test(legacyRaw)) {
        legacyRaw = legacyRaw.replace(/^model\s*=.*$/m, `model = "${modelId}"`);
      } else {
        legacyRaw += `\nmodel = "${modelId}"\n`;
      }
      fs.writeFileSync(legacyPath, legacyRaw, 'utf-8');
    }
  } catch {
    // non-fatal TOML sync failure
  }
}

export function getSavedEffortLevel(): ReasoningEffort | null {
  const prefs = loadUserPreferences();
  return prefs.effort_level || null;
}

export function saveSavedEffortLevel(effort: ReasoningEffort): void {
  if (!effort) return;
  saveUserPreferences({ effort_level: effort });
}
