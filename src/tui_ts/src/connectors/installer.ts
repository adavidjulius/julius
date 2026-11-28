import { createHash, randomUUID } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import {
  cpSync,
  existsSync,
  mkdirSync,
  readFileSync,
  renameSync,
  rmSync,
  statSync,
  writeFileSync,
} from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  fetchTextWithTimeout,
  getConnectorsRoot,
  loadCatalog,
  resolveCatalogEntry,
  resolveFileUrl,
} from './catalog.js';
import {
  type CatalogEntry,
  type ConnectorManifest,
  type InstalledConnectorRecord,
  type InstalledIndex,
  type LockfileData,
  isSafeRelativePath,
  validateManifest,
} from './schema.js';

export interface InstallOptions {
  yes?: boolean;
  version?: string;
  onStage?: (stage: 'resolving' | 'confirm' | 'downloading' | 'verifying' | 'bootstrapping' | 'activating' | 'done', detail?: string) => void;
  onConfirm?: (manifest: ConnectorManifest, matchInfo: string) => Promise<boolean>;
}

export function sha256Buffer(buf: Buffer): string {
  return createHash('sha256').update(buf).digest('hex');
}

function writeAtomicJson(filePath: string, data: unknown): void {
  const dir = dirname(filePath);
  mkdirSync(dir, { recursive: true });
  const tmpPath = join(dir, `.tmp-${randomUUID()}.json`);
  writeFileSync(tmpPath, JSON.stringify(data, null, 2) + '\n', 'utf8');
  renameSync(tmpPath, filePath);
}

export function readInstalledIndex(): InstalledIndex {
  const root = getConnectorsRoot();
  const indexPath = join(root, 'installed.json');
  if (!existsSync(indexPath)) {
    return { schema_version: '1.0', connectors: {} };
  }
  try {
    const parsed = JSON.parse(readFileSync(indexPath, 'utf8')) as InstalledIndex;
    if (!parsed || typeof parsed.connectors !== 'object') {
      return { schema_version: '1.0', connectors: {} };
    }
    for (const [cid, rec] of Object.entries(parsed.connectors)) {
      if (!rec || typeof rec !== 'object') continue;
      const recObj = rec as InstalledConnectorRecord & { path?: string; manifest_path?: string };
      const candidates: string[] = [];
      if (recObj.install_dir) candidates.push(join(recObj.install_dir, 'connector.json'));
      if (recObj.path) {
        candidates.push(recObj.path.endsWith('.json') ? recObj.path : join(recObj.path, 'connector.json'));
      }
      if (recObj.manifest_path && isSafeRelativePath(recObj.manifest_path)) {
        candidates.push(join(root, recObj.manifest_path));
      }
      candidates.push(join(root, 'packages', cid, 'connector.json'));
      candidates.push(join(root, cid, 'connector.json'));
      const foundManifest = candidates.find((p) => existsSync(p));
      if (!recObj.install_dir && foundManifest) {
        recObj.install_dir = dirname(foundManifest);
      }
      if (!recObj.manifest && foundManifest) {
        try {
          recObj.manifest = JSON.parse(readFileSync(foundManifest, 'utf8')) as ConnectorManifest;
        } catch {
          // Leave missing manifest unset
        }
      }
      if (recObj.enabled === undefined) recObj.enabled = true;
      if (!recObj.trust_tier) recObj.trust_tier = recObj.manifest?.trust_tier || 'community';
    }
    return parsed;
  } catch {
    return { schema_version: '1.0', connectors: {} };
  }
}

export function readLockfile(): LockfileData {
  const lockPath = join(getConnectorsRoot(), 'lock.json');
  if (!existsSync(lockPath)) {
    return { schema_version: '1.0', connectors: {} };
  }
  try {
    const parsed = JSON.parse(readFileSync(lockPath, 'utf8')) as LockfileData;
    if (!parsed || typeof parsed.connectors !== 'object') {
      return { schema_version: '1.0', connectors: {} };
    }
    return parsed;
  } catch {
    return { schema_version: '1.0', connectors: {} };
  }
}

export function verifyInstalledConnectorDigests(id: string): { ok: boolean; reason?: string } {
  const installed = readInstalledIndex();
  const lock = readLockfile();
  const rec = installed.connectors[id];
  if (!rec) return { ok: false, reason: `Connector "${id}" is not installed.` };

  let expectedMap: Record<string, string> | undefined = lock.connectors[id];
  if (!expectedMap || Object.keys(expectedMap).length === 0) {
    const inlineFiles = (rec as unknown as { files?: Record<string, unknown> }).files;
    const validHashes: Record<string, string> = {};
    if (inlineFiles && typeof inlineFiles === 'object') {
      for (const [k, v] of Object.entries(inlineFiles)) {
        if (typeof v === 'string' && /^[a-f0-9]{64}$/i.test(v.trim())) {
          validHashes[k] = v.trim();
        }
      }
    }
    if (Object.keys(validHashes).length > 0) {
      expectedMap = validHashes;
    } else if (rec.manifest?.kind === 'provider' && !rec.manifest.capabilities?.worker && !rec.manifest.capabilities?.mcp) {
      return existsSync(join(rec.install_dir, 'connector.json'))
        ? { ok: true }
        : { ok: false, reason: `Missing connector.json for provider "${id}".` };
    } else {
      return { ok: false, reason: `Missing lockfile digest entries for "${id}".` };
    }
  }

  for (const [relPath, expectedHex] of Object.entries(expectedMap)) {
    if (!isSafeRelativePath(relPath)) {
      return { ok: false, reason: `Unsafe locked path "${relPath}" for "${id}".` };
    }
    const full = join(rec.install_dir, relPath);
    if (!existsSync(full)) {
      return { ok: false, reason: `Missing locked file "${relPath}" for "${id}".` };
    }
    const actualHex = sha256Buffer(readFileSync(full));
    if (actualHex !== expectedHex) {
      return {
        ok: false,
        reason: `SHA-256 tamper detected in "${id}/${relPath}" (expected ${expectedHex.slice(0, 12)}, got ${actualHex.slice(0, 12)}).`,
      };
    }
  }
  return { ok: true };
}

function getPackageBaseUrl(entryBaseUrl: string, manifestPath: string): string {
  const cleanManifest = manifestPath.replace(/\\/g, '/');
  const lastSlash = cleanManifest.lastIndexOf('/');
  const relDir = lastSlash >= 0 ? cleanManifest.slice(0, lastSlash) : '';
  if (/^https?:\/\//i.test(entryBaseUrl) || entryBaseUrl.startsWith('file://')) {
    return relDir ? `${entryBaseUrl.replace(/\/+$/, '')}/${relDir}` : entryBaseUrl.replace(/\/+$/, '');
  }
  return relDir ? join(entryBaseUrl, relDir) : entryBaseUrl;
}

async function fetchBinaryFile(urlOrPath: string): Promise<Buffer> {
  if (urlOrPath.startsWith('file://')) {
    return readFileSync(fileURLToPath(urlOrPath));
  }
  if (!/^https?:\/\//i.test(urlOrPath)) {
    return readFileSync(resolve(urlOrPath));
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 15000);
  try {
    const resp = await fetch(urlOrPath, {
      headers: { 'User-Agent': 'Julius-Connector-CLI/1.0' },
      signal: controller.signal,
    });
    if (!resp.ok) {
      throw new Error(`HTTP ${resp.status} downloading ${urlOrPath}`);
    }
    return Buffer.from(await resp.arrayBuffer());
  } finally {
    clearTimeout(timer);
  }
}

function moveDirAtomic(srcDir: string, dstDir: string): void {
  mkdirSync(dirname(dstDir), { recursive: true });
  if (existsSync(dstDir)) {
    rmSync(dstDir, { recursive: true, force: true });
  }
  try {
    renameSync(srcDir, dstDir);
  } catch {
    cpSync(srcDir, dstDir, { recursive: true });
    rmSync(srcDir, { recursive: true, force: true });
  }
}

export async function linkConnector(
  target: string,
  options: InstallOptions = {},
): Promise<{
  record: InstalledConnectorRecord;
  matchNote?: string;
}> {
  const trimmed = target.trim();
  if (!trimmed) {
    throw new Error('Connector name, URL, or path is required.');
  }

  options.onStage?.('resolving', trimmed);

  let sourceLabel = trimmed;
  let packageBaseUrl = '';
  let manifest: ConnectorManifest;
  let expectedFiles: Record<string, string> | undefined;
  let matchNote: string | undefined;

  const looksLikeUrl = /^https?:\/\//i.test(trimmed) || trimmed.startsWith('file://');
  const looksLikeLocalPath =
    !looksLikeUrl &&
    (trimmed.startsWith('./') ||
      trimmed.startsWith('../') ||
      trimmed.startsWith('/') ||
      /^[A-Za-z]:[\\/]/.test(trimmed) ||
      existsSync(trimmed));

  if (looksLikeUrl) {
    const manifestUrl = trimmed.endsWith('.json') ? trimmed : `${trimmed.replace(/\/+$/, '')}/connector.json`;
    const res = await fetchTextWithTimeout(manifestUrl, 15000);
    if (res.status < 200 || res.status >= 300) {
      throw new Error(`Failed to fetch connector manifest (${res.status}): ${manifestUrl}`);
    }
    manifest = validateManifest(JSON.parse(res.text));
    packageBaseUrl = manifestUrl.slice(0, manifestUrl.lastIndexOf('/'));
    sourceLabel = manifestUrl;
  } else if (looksLikeLocalPath) {
    const resolved = resolve(trimmed);
    const manifestFile = statSync(resolved).isDirectory() ? join(resolved, 'connector.json') : resolved;
    if (!existsSync(manifestFile)) {
      throw new Error(`Missing connector.json at ${manifestFile}`);
    }
    manifest = validateManifest(JSON.parse(readFileSync(manifestFile, 'utf8')));
    packageBaseUrl = dirname(manifestFile);
    sourceLabel = packageBaseUrl;
  } else {
    const { index, baseUrl } = await loadCatalog();
    const resolved = resolveCatalogEntry(index, trimmed);
    if (resolved.matchType === 'none' || !resolved.entry) {
      throw new Error(`Connector "${trimmed}" was not found in catalog.`);
    }
    const entry: CatalogEntry = resolved.entry;
    if (options.version && entry.version !== options.version) {
      throw new Error(`Requested version ${options.version} for "${entry.id}", catalog has ${entry.version}.`);
    }
    if (resolved.matchType === 'alias') {
      matchNote = `Matched alias "${entry.id}" (${entry.trust_tier} · ${entry.kind} · v${entry.version})`;
    } else if (resolved.matchType === 'fuzzy') {
      matchNote = `Did you mean "${entry.id}" (${entry.trust_tier} · ${entry.kind} · v${entry.version})?`;
    } else {
      matchNote = `Resolved "${entry.id}" (${entry.trust_tier} · ${entry.kind} · v${entry.version})`;
    }

    packageBaseUrl = getPackageBaseUrl(baseUrl, entry.manifest_path);
    const manifestUrl = resolveFileUrl(baseUrl, entry.manifest_path.slice(0, entry.manifest_path.lastIndexOf('/')), 'connector.json');
    const res = await fetchTextWithTimeout(manifestUrl, 15000);
    if (res.status < 200 || res.status >= 300) {
      throw new Error(`Failed to download manifest for ${entry.id}: HTTP ${res.status}`);
    }
    manifest = validateManifest(JSON.parse(res.text));
    expectedFiles = entry.files;
    sourceLabel = `${baseUrl}/${entry.manifest_path}`;
  }

  if (options.onConfirm) {
    const ok = await options.onConfirm(manifest, matchNote || `${manifest.id} (${manifest.trust_tier} · ${manifest.kind} · v${manifest.version})`);
    if (!ok) {
      throw new Error('Installation cancelled by user.');
    }
  }

  const root = getConnectorsRoot();
  const stagingDir = join(root, '.staging', `${manifest.id}-${randomUUID()}`);
  mkdirSync(stagingDir, { recursive: true });

  const cleanupStaging = () => {
    try {
      if (existsSync(stagingDir)) rmSync(stagingDir, { recursive: true, force: true });
    } catch {
      // Best-effort cleanup
    }
  };
  const onSignal = () => {
    cleanupStaging();
    process.exit(130);
  };
  process.once('SIGINT', onSignal);
  process.once('SIGTERM', onSignal);

  try {
    options.onStage?.('downloading', manifest.id);

    const pinnedDigests: Record<string, string> = {};
    for (const relPath of manifest.install.files) {
      if (!isSafeRelativePath(relPath)) {
        throw new Error(`Refusing unsafe relative file path "${relPath}"`);
      }
      const fileUrl = /^https?:\/\//i.test(packageBaseUrl) || packageBaseUrl.startsWith('file://')
        ? `${packageBaseUrl.replace(/\/+$/, '')}/${relPath.replace(/^\/+/, '')}`
        : join(packageBaseUrl, relPath);
      const data = await fetchBinaryFile(fileUrl);
      const digest = sha256Buffer(data);
      pinnedDigests[relPath] = digest;

      const outPath = join(stagingDir, relPath);
      mkdirSync(dirname(outPath), { recursive: true });
      writeFileSync(outPath, data);
    }

    options.onStage?.('verifying', manifest.id);
    if (expectedFiles) {
      for (const [relPath, expectedHex] of Object.entries(expectedFiles)) {
        const actual = pinnedDigests[relPath];
        if (!actual) {
          throw new Error(`Expected file "${relPath}" missing from downloaded install set for "${manifest.id}"`);
        }
        if (actual !== expectedHex) {
          throw new Error(`Checksum mismatch on "${manifest.id}/${relPath}": expected ${expectedHex}, got ${actual}`);
        }
      }
    }

    if (manifest.install.bootstrap_cmd && manifest.install.bootstrap_cmd.length > 0) {
      options.onStage?.('bootstrapping', manifest.id);
      const [bin, ...cmdArgs] = manifest.install.bootstrap_cmd;
      const isWin = process.platform === 'win32';
      const resolvedBin = isWin && ['npm', 'npx', 'pnpm', 'yarn', 'tsx'].includes(bin) ? `${bin}.cmd` : bin;
      const res = spawnSync(resolvedBin, cmdArgs, {
        cwd: stagingDir,
        shell: false,
        windowsHide: true,
        stdio: ['ignore', 'pipe', 'pipe'],
        encoding: 'utf8',
      });
      if (res.status !== 0) {
        throw new Error(`Bootstrap failed (${res.status}): ${(res.stderr || res.stdout || '').trim()}`);
      }
    }

    options.onStage?.('activating', manifest.id);
    const targetDir = join(root, 'packages', manifest.id);
    moveDirAtomic(stagingDir, targetDir);

    const installed = readInstalledIndex();
    const record: InstalledConnectorRecord = {
      id: manifest.id,
      display_name: manifest.display_name,
      version: manifest.version,
      kind: manifest.kind,
      enabled: true,
      trust_tier: manifest.trust_tier,
      source: sourceLabel,
      installed_at: new Date().toISOString(),
      install_dir: targetDir,
      manifest,
    };
    installed.connectors[manifest.id] = record;

    const lock = readLockfile();
    lock.connectors[manifest.id] = pinnedDigests;

    writeAtomicJson(join(root, 'lock.json'), lock);
    writeAtomicJson(join(root, 'installed.json'), installed);

    options.onStage?.('done', manifest.id);
    return { record, matchNote };
  } catch (err) {
    cleanupStaging();
    throw err;
  } finally {
    process.off('SIGINT', onSignal);
    process.off('SIGTERM', onSignal);
  }
}

export function unlinkConnector(id: string): boolean {
  const installed = readInstalledIndex();
  const rec = installed.connectors[id];
  if (!rec) return false;

  if (existsSync(rec.install_dir)) {
    rmSync(rec.install_dir, { recursive: true, force: true });
  }
  delete installed.connectors[id];

  const lock = readLockfile();
  delete lock.connectors[id];

  const root = getConnectorsRoot();
  writeAtomicJson(join(root, 'lock.json'), lock);
  writeAtomicJson(join(root, 'installed.json'), installed);
  return true;
}

export function setConnectorEnabled(id: string, enabled: boolean): InstalledConnectorRecord {
  const installed = readInstalledIndex();
  const rec = installed.connectors[id];
  if (!rec) {
    throw new Error(`Connector "${id}" is not installed.`);
  }
  rec.enabled = enabled;
  writeAtomicJson(join(getConnectorsRoot(), 'installed.json'), installed);
  return rec;
}

export function listInstalledConnectors(): InstalledConnectorRecord[] {
  const installed = readInstalledIndex();
  return Object.values(installed.connectors).sort((a, b) => a.id.localeCompare(b.id));
}

export async function updateInstalledConnectors(targetId?: string, yes = true): Promise<string[]> {
  const records = listInstalledConnectors();
  const targets = targetId ? records.filter((r) => r.id === targetId) : records;
  const updated: string[] = [];
  if (targets.length === 0) return updated;

  const { index } = await loadCatalog(true);
  for (const rec of targets) {
    const entry = index.connectors.find((c) => c.id === rec.id);
    if (!entry) continue;
    if (entry.version !== rec.version) {
      await linkConnector(rec.id, { yes });
      updated.push(`${rec.id}@${entry.version}`);
    }
  }
  return updated;
}
