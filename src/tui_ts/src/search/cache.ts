import { createHash } from 'node:crypto';
import {
  existsSync,
  mkdirSync,
  readdirSync,
  readFileSync,
  renameSync,
  rmSync,
  statSync,
  unlinkSync,
  writeFileSync,
} from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import type { ConcreteSearchTopic, SearchFreshness } from './types.js';

export const TTL_NEWS_MS = 15 * 60 * 1000;
export const TTL_GITHUB_LINK_MS = 30 * 60 * 1000;
export const TTL_GENERAL_MS = 6 * 60 * 60 * 1000;
export const DEFAULT_MAX_CACHE_ENTRIES = 500;

interface CacheEnvelope<T> {
  key: string;
  createdAt: number;
  expiresAt: number;
  value: T;
}

export function computeSearchTtl(
  topic: ConcreteSearchTopic | 'auto',
  freshness?: SearchFreshness | null
): number {
  if (topic === 'news' || freshness === 'day' || freshness === 'week') {
    return TTL_NEWS_MS;
  }
  return TTL_GENERAL_MS;
}

export function defaultCacheDir(): string {
  const override = process.env.JULIUS_SEARCH_CACHE_DIR?.trim();
  if (override) return path.resolve(override);
  return path.join(os.homedir(), '.julius', 'cache', 'web_search');
}

export class SearchCache {
  private readonly dir: string;
  private readonly maxEntries: number;
  private readonly memory = new Map<string, CacheEnvelope<unknown>>();
  private readonly nowFn: () => number;

  constructor(options?: { dir?: string; maxEntries?: number; nowFn?: () => number }) {
    this.dir = options?.dir ? path.resolve(options.dir) : defaultCacheDir();
    this.maxEntries = options?.maxEntries ?? DEFAULT_MAX_CACHE_ENTRIES;
    this.nowFn = options?.nowFn ?? (() => Date.now());
  }

  public getDirectory(): string {
    return this.dir;
  }

  public makeKey(namespace: string, payload: unknown): string {
    const raw = `${namespace}:${JSON.stringify(payload)}`;
    return createHash('sha256').update(raw).digest('hex');
  }

  public get<T>(key: string): T | null {
    const now = this.nowFn();
    const memHit = this.memory.get(key);
    if (memHit) {
      if (memHit.expiresAt > now) {
        // Refresh LRU order
        this.memory.delete(key);
        this.memory.set(key, memHit);
        return memHit.value as T;
      }
      this.memory.delete(key);
    }

    const filePath = path.join(this.dir, `${key}.json`);
    if (!existsSync(filePath)) return null;

    try {
      const raw = readFileSync(filePath, 'utf8');
      const parsed = JSON.parse(raw) as CacheEnvelope<T>;
      if (!parsed || typeof parsed.expiresAt !== 'number' || parsed.expiresAt <= now) {
        try {
          unlinkSync(filePath);
        } catch {
          // ignore cleanup failure
        }
        return null;
      }
      this.setMemory(key, parsed);
      return parsed.value;
    } catch {
      return null;
    }
  }

  public set<T>(key: string, value: T, ttlMs: number): void {
    const now = this.nowFn();
    const envelope: CacheEnvelope<T> = {
      key,
      createdAt: now,
      expiresAt: now + Math.max(1, ttlMs),
      value,
    };
    this.setMemory(key, envelope);

    try {
      mkdirSync(this.dir, { recursive: true });
      const tmpPath = path.join(this.dir, `.tmp_${key}_${process.pid}_${Math.random().toString(36).slice(2)}.json`);
      const finalPath = path.join(this.dir, `${key}.json`);
      writeFileSync(tmpPath, JSON.stringify(envelope), 'utf8');
      renameSync(tmpPath, finalPath);
      this.pruneDiskIfNeeded();
    } catch {
      // Cache write failure is never fatal
    }
  }

  private setMemory(key: string, envelope: CacheEnvelope<unknown>): void {
    if (this.memory.has(key)) {
      this.memory.delete(key);
    }
    this.memory.set(key, envelope);
    while (this.memory.size > this.maxEntries) {
      const oldestKey = this.memory.keys().next().value;
      if (oldestKey === undefined) break;
      this.memory.delete(oldestKey);
    }
  }

  private pruneDiskIfNeeded(): void {
    try {
      const files = readdirSync(this.dir).filter((f) => f.endsWith('.json') && !f.startsWith('.tmp_'));
      if (files.length <= this.maxEntries) return;

      const entries = files.map((f) => {
        const full = path.join(this.dir, f);
        try {
          const st = statSync(full);
          return { full, mtimeMs: st.mtimeMs };
        } catch {
          return { full, mtimeMs: 0 };
        }
      });
      entries.sort((a, b) => a.mtimeMs - b.mtimeMs);
      const excess = entries.length - this.maxEntries;
      for (let i = 0; i < excess; i++) {
        try {
          unlinkSync(entries[i]!.full);
        } catch {
          // ignore
        }
      }
    } catch {
      // ignore
    }
  }

  public clear(): { removedDiskEntries: number } {
    this.memory.clear();
    let removed = 0;
    if (existsSync(this.dir)) {
      try {
        for (const f of readdirSync(this.dir)) {
          if (f.endsWith('.json')) {
            rmSync(path.join(this.dir, f), { force: true });
            removed += 1;
          }
        }
      } catch {
        // ignore
      }
    }
    return { removedDiskEntries: removed };
  }

  public stats(): { dir: string; memoryEntries: number; diskEntries: number; maxEntries: number } {
    let diskEntries = 0;
    if (existsSync(this.dir)) {
      try {
        diskEntries = readdirSync(this.dir).filter((f) => f.endsWith('.json') && !f.startsWith('.tmp_')).length;
      } catch {
        diskEntries = 0;
      }
    }
    return {
      dir: this.dir,
      memoryEntries: this.memory.size,
      diskEntries,
      maxEntries: this.maxEntries,
    };
  }
}

let defaultCacheInstance: SearchCache | null = null;
let defaultCacheDirSnapshot: string | null = null;

export function getDefaultSearchCache(): SearchCache {
  const currentDir = defaultCacheDir();
  if (!defaultCacheInstance || defaultCacheDirSnapshot !== currentDir) {
    defaultCacheInstance = new SearchCache({ dir: currentDir });
    defaultCacheDirSnapshot = currentDir;
  }
  return defaultCacheInstance;
}
