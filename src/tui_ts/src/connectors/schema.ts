export type ConnectorKind = 'provider' | 'tool' | 'mcp' | 'skill' | 'bundle';
export type TrustTier = 'official' | 'verified' | 'community';
export type ConnectorRuntime = 'none' | 'node' | 'python' | 'binary';
export type ProviderProtocol = 'openai-compat' | 'anthropic-messages' | 'ollama';

export interface ConnectorPermissions {
  network: Array<'none' | 'localhost' | 'outbound-http'>;
  filesystem: 'none' | 'workspace-only' | 'read-only' | 'host';
  subprocess: boolean;
  env_vars: string[];
}

export interface ConnectorInstallSpec {
  files: string[];
  runtime: ConnectorRuntime;
  bootstrap_cmd?: string[];
}

export interface ConnectorProviderModel {
  id: string;
  name: string;
  desc?: string;
  max_context?: number;
}

export interface ConnectorProviderEndpointSpec {
  base_url?: string;
  url?: string;
  models_path?: string;
  models_endpoint?: string;
}

export interface ConnectorProviderSpec {
  protocol: ProviderProtocol;
  endpoint: string | ConnectorProviderEndpointSpec;
  models_endpoint?: string;
  default_model?: string;
  api_key_env?: string;
  models: ConnectorProviderModel[];
  lifecycle?: {
    start_command?: string[];
    health_timeout_ms?: number;
  };
}

export interface ConnectorToolSpec {
  name: string;
  description: string;
  input_schema: Record<string, unknown>;
  timeout_ms?: number;
}

export interface ConnectorWorkerSpec {
  transport: 'stdio-ndjson';
  command: string[];
  idle_ttl_seconds?: number;
}

export interface ConnectorMcpSpec {
  server_name: string;
  command: string[];
}

export interface ConnectorSkillSpec {
  path: string;
}

export interface ConnectorCapabilities {
  provider?: ConnectorProviderSpec;
  tools?: ConnectorToolSpec[];
  worker?: ConnectorWorkerSpec;
  mcp?: ConnectorMcpSpec;
  skill?: ConnectorSkillSpec;
}

export interface ConnectorManifest {
  $schema?: string;
  schema_version: '1.0';
  id: string;
  display_name: string;
  version: string;
  kind: ConnectorKind;
  description: string;
  aliases?: string[];
  tags?: string[];
  homepage?: string;
  trust_tier: TrustTier;
  notice?: string | null;
  permissions: ConnectorPermissions;
  install: ConnectorInstallSpec;
  capabilities: ConnectorCapabilities;
}

export interface CatalogFileEntry {
  sha256: string;
  bytes?: number;
}

export interface CatalogEntry {
  id: string;
  display_name: string;
  version: string;
  kind: ConnectorKind;
  description: string;
  aliases?: string[];
  tags?: string[];
  homepage?: string;
  trust_tier: TrustTier;
  notice?: string | null;
  runtime?: string;
  tools?: string[];
  models?: string[];
  total_bytes?: number;
  estimated_schema_tokens?: number;
  path?: string;
  manifest_path: string;
  files: Record<string, string>;
}

export interface CatalogIndex {
  schema_version: string;
  repo?: string;
  repository?: string;
  commit?: string;
  generated_at?: string;
  count?: number;
  connectors: CatalogEntry[];
}

export interface InstalledConnectorRecord {
  id: string;
  display_name: string;
  version: string;
  kind: ConnectorKind;
  enabled: boolean;
  trust_tier: TrustTier;
  source: string;
  installed_at: string;
  install_dir: string;
  manifest: ConnectorManifest;
}

export interface InstalledIndex {
  schema_version: '1.0';
  connectors: Record<string, InstalledConnectorRecord>;
}

export interface LockfileData {
  schema_version: '1.0';
  connectors: Record<string, Record<string, string>>;
}

const ID_RE = /^[a-z0-9][a-z0-9_-]{1,48}$/;
const TOOL_NAME_RE = /^[a-z][a-z0-9_]{1,48}$/;
const SEMVER_RE = /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$/;
const SHELL_META_RE = /[;&|`$<>()\r\n]/;
const VALID_KINDS = new Set<ConnectorKind>(['provider', 'tool', 'mcp', 'skill', 'bundle']);
const VALID_TRUST = new Set<TrustTier>(['official', 'verified', 'community']);
const VALID_RUNTIMES = new Set<ConnectorRuntime>(['none', 'node', 'python', 'binary']);
const VALID_PROTOCOLS = new Set<ProviderProtocol>(['openai-compat', 'anthropic-messages', 'ollama']);
const VALID_NETWORK = new Set(['none', 'localhost', 'outbound-http']);
const VALID_FS = new Set(['none', 'workspace-only', 'read-only', 'host']);

export function normalizeConnectorKey(value: string): string {
  return value.trim().toLowerCase().replace(/_/g, '-');
}

export function isSafeRelativePath(relPath: string): boolean {
  if (!relPath || typeof relPath !== 'string') return false;
  if (relPath.startsWith('/') || relPath.startsWith('\\') || /^[A-Za-z]:/.test(relPath)) return false;
  const parts = relPath.replace(/\\/g, '/').split('/');
  if (parts.some((p) => p === '..' || p === '')) return false;
  return true;
}

export function validateArgv(argv: unknown, label: string): void {
  if (!Array.isArray(argv) || argv.length === 0) {
    throw new Error(`${label} must be a non-empty argument array`);
  }
  for (const token of argv) {
    if (typeof token !== 'string' || !token.trim()) {
      throw new Error(`${label} contains an empty or non-string argument`);
    }
    if (SHELL_META_RE.test(token)) {
      throw new Error(`${label} contains forbidden shell metacharacter in "${token}"`);
    }
  }
}

export function resolveProviderEndpointUrl(rawEp: unknown): string {
  if (typeof rawEp === 'string') return rawEp.trim();
  if (rawEp && typeof rawEp === 'object' && !Array.isArray(rawEp)) {
    const obj = rawEp as ConnectorProviderEndpointSpec;
    return String(obj.base_url || obj.url || '').trim();
  }
  return '';
}

export function isLoopbackUrl(rawUrl: string | ConnectorProviderEndpointSpec): boolean {
  try {
    const urlStr = resolveProviderEndpointUrl(rawEpOrStr(rawUrl));
    if (!urlStr) return false;
    const parsed = new URL(urlStr);
    const host = parsed.hostname.toLowerCase().replace(/^\[|\]$/g, '').split('%')[0];
    if (host === 'localhost' || host === '::1') return true;
    if (/^127\.(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.(?:25[0-5]|2[0-4]\d|[01]?\d\d?)$/.test(host)) {
      return true;
    }
    if (/^::ffff:127\./.test(host) || /^::ffff:7f[0-9a-f]{2}:[0-9a-f]{1,4}$/.test(host)) {
      return true;
    }
    return false;
  } catch {
    return false;
  }
}

function rawEpOrStr(v: string | ConnectorProviderEndpointSpec): unknown {
  return v;
}

export function validateManifest(raw: unknown): ConnectorManifest {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new Error('Connector manifest must be a JSON object');
  }
  const obj = raw as Record<string, any>;

  if (obj.schema_version !== '1.0') {
    throw new Error(`Unsupported connector schema_version: "${String(obj.schema_version)}"`);
  }
  if (typeof obj.id !== 'string' || !ID_RE.test(obj.id)) {
    throw new Error(`Invalid connector id: "${String(obj.id)}"`);
  }
  if (typeof obj.display_name !== 'string' || obj.display_name.trim().length < 2) {
    throw new Error('display_name must be at least 2 characters');
  }
  if (typeof obj.version !== 'string' || !SEMVER_RE.test(obj.version)) {
    throw new Error(`Invalid semver version: "${String(obj.version)}"`);
  }
  if (!VALID_KINDS.has(obj.kind)) {
    throw new Error(`Invalid connector kind: "${String(obj.kind)}"`);
  }
  if (typeof obj.description !== 'string' || obj.description.trim().length < 5) {
    throw new Error('description must be at least 5 characters');
  }
  if (!VALID_TRUST.has(obj.trust_tier)) {
    throw new Error(`Invalid trust_tier: "${String(obj.trust_tier)}"`);
  }

  if (obj.aliases !== undefined) {
    if (!Array.isArray(obj.aliases)) throw new Error('aliases must be an array');
    for (const a of obj.aliases) {
      if (typeof a !== 'string' || !ID_RE.test(a)) {
        throw new Error(`Invalid alias: "${String(a)}"`);
      }
    }
  }

  const perms = obj.permissions;
  if (!perms || typeof perms !== 'object' || Array.isArray(perms)) {
    throw new Error('permissions block is required');
  }
  if (!Array.isArray(perms.network) || perms.network.length === 0 || perms.network.some((n: string) => !VALID_NETWORK.has(n))) {
    throw new Error('permissions.network must be a non-empty array of none|localhost|outbound-http');
  }
  if (!VALID_FS.has(perms.filesystem)) {
    throw new Error(`Invalid permissions.filesystem: "${String(perms.filesystem)}"`);
  }
  if (typeof perms.subprocess !== 'boolean') {
    throw new Error('permissions.subprocess must be boolean');
  }
  if (!Array.isArray(perms.env_vars) || perms.env_vars.some((v: unknown) => typeof v !== 'string')) {
    throw new Error('permissions.env_vars must be an array of strings');
  }

  const install = obj.install;
  if (!install || typeof install !== 'object' || !Array.isArray(install.files) || install.files.length === 0) {
    throw new Error('install.files must be a non-empty array');
  }
  if (!VALID_RUNTIMES.has(install.runtime)) {
    throw new Error(`Invalid install.runtime: "${String(install.runtime)}"`);
  }
  if (!install.files.includes('connector.json')) {
    throw new Error('install.files must include "connector.json"');
  }
  for (const rel of install.files) {
    if (!isSafeRelativePath(rel) || String(rel).includes('node_modules')) {
      throw new Error(`Unsafe file path in install.files: "${String(rel)}"`);
    }
  }
  if (install.bootstrap_cmd !== undefined) {
    validateArgv(install.bootstrap_cmd, 'install.bootstrap_cmd');
  }

  const caps = obj.capabilities;
  if (!caps || typeof caps !== 'object') {
    throw new Error('capabilities block is required');
  }

  if (obj.kind === 'provider' && !caps.provider) {
    throw new Error('provider connector must define capabilities.provider');
  }
  if (caps.provider) {
    if (!VALID_PROTOCOLS.has(caps.provider.protocol)) {
      throw new Error(`Invalid provider protocol: "${String(caps.provider.protocol)}"`);
    }
    const epUrl = resolveProviderEndpointUrl(caps.provider.endpoint);
    if (!epUrl || !/^https?:\/\//i.test(epUrl)) {
      throw new Error('capabilities.provider.endpoint must start with http:// or https://');
    }
    if (!Array.isArray(caps.provider.models)) {
      throw new Error('capabilities.provider.models must be an array');
    }
    if (caps.provider.lifecycle?.start_command) {
      validateArgv(caps.provider.lifecycle.start_command, 'capabilities.provider.lifecycle.start_command');
    }
  }

  if (caps.tools !== undefined) {
    if (!Array.isArray(caps.tools)) throw new Error('capabilities.tools must be an array');
    for (const t of caps.tools) {
      if (!t || typeof t.name !== 'string' || !TOOL_NAME_RE.test(t.name)) {
        throw new Error(`Invalid tool name: "${String(t?.name)}"`);
      }
      if (typeof t.description !== 'string' || !t.description.trim()) {
        throw new Error(`Tool "${t.name}" requires a non-empty description`);
      }
      if (!t.input_schema || typeof t.input_schema !== 'object' || Array.isArray(t.input_schema)) {
        throw new Error(`Tool "${t.name}" requires an object input_schema`);
      }
    }
  }

  if (obj.kind === 'tool' && (!caps.tools?.length || !caps.worker)) {
    throw new Error('tool connector requires capabilities.tools and capabilities.worker');
  }
  if (caps.tools && caps.tools.length > 0 && !caps.worker) {
    throw new Error('connectors exposing tools must define capabilities.worker');
  }
  if (caps.worker) {
    if (caps.worker.transport !== 'stdio-ndjson') {
      throw new Error('Only stdio-ndjson worker transport is supported');
    }
    validateArgv(caps.worker.command, 'capabilities.worker.command');
  }

  if (obj.kind === 'mcp' && !caps.mcp) {
    throw new Error('mcp connector requires capabilities.mcp');
  }
  if (caps.mcp) {
    if (typeof caps.mcp.server_name !== 'string' || !ID_RE.test(caps.mcp.server_name)) {
      throw new Error(`Invalid mcp.server_name: "${String(caps.mcp.server_name)}"`);
    }
    validateArgv(caps.mcp.command, 'capabilities.mcp.command');
  }

  if (obj.kind === 'skill' && !caps.skill) {
    throw new Error('skill connector requires capabilities.skill');
  }
  if (caps.skill && !isSafeRelativePath(caps.skill.path)) {
    throw new Error(`Unsafe capabilities.skill.path: "${String(caps.skill.path)}"`);
  }

  return obj as ConnectorManifest;
}
