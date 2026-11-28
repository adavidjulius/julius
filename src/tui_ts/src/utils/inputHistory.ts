import { homedir } from 'node:os';
import { join } from 'node:path';
import { existsSync, readFileSync, appendFileSync, mkdirSync } from 'node:fs';

const HISTORY_FILE = join(homedir(), '.julius', 'input_history.jsonl');
const MAX_HISTORY = 500;

export function loadInputHistory(): string[] {
  try {
    mkdirSync(join(homedir(), '.julius'), { recursive: true });
    if (!existsSync(HISTORY_FILE)) return [];
    const lines = readFileSync(HISTORY_FILE, 'utf8').trim().split('\n').filter(Boolean);
    const all = lines.map(l => { try { return JSON.parse(l).text as string; } catch { return ''; } }).filter(Boolean);
    // Return only the last MAX_HISTORY entries
    return all.slice(-MAX_HISTORY);
  } catch { return []; }
}

export function appendInputHistory(text: string): void {
  if (!text || text.trim().length < 2) return;
  try {
    mkdirSync(join(homedir(), '.julius'), { recursive: true });
    appendFileSync(HISTORY_FILE, JSON.stringify({ text: text.trim(), ts: Date.now() }) + '\n', 'utf8');
  } catch {}
}
