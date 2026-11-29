import { existsSync, rmSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { loadCatalog } from './catalog.js';
import { generateConnectorFromTarget, verifyConnectorPackage } from './factory.js';
import {
  getInstalledConnector,
  linkConnector,
  listInstalledConnectors,
  setConnectorEnabled,
  unlinkConnector,
  updateInstalledConnectors,
} from './installer.js';
import { DotLoader, formatTrustSummary, promptInstallConfirmation } from './ui_progress.js';

function formatCapabilitiesSummary(manifest: {
  capabilities: {
    tools?: Array<{ name: string }>;
    provider?: { models: Array<{ id: string }> };
    mcp?: { server_name: string };
    skill?: { path: string };
  };
}): string {
  const parts: string[] = [];
  if (manifest.capabilities.tools?.length) {
    parts.push(`tools: ${manifest.capabilities.tools.map((t) => t.name).join(', ')}`);
  }
  if (manifest.capabilities.provider) {
    parts.push(`provider models: ${manifest.capabilities.provider.models.length}`);
  }
  if (manifest.capabilities.mcp) {
    parts.push(`mcp: ${manifest.capabilities.mcp.server_name}`);
  }
  if (manifest.capabilities.skill) {
    parts.push(`skill: ${manifest.capabilities.skill.path}`);
  }
  return parts.length ? ` (${parts.join(' · ')})` : '';
}

const NESTED_SUBCMDS = new Set(['search', 'list', 'links', 'update', 'enable', 'disable', 'unlink', 'verify', 'make']);

function printCliHelp(): void {
  console.log('Usage:');
  console.log('  julius link <name|url|path> [-y] [--version x.y.z]');
  console.log('  julius link search [query]');
  console.log('  julius link update [id] [--all] [-y]');
  console.log('  julius link <enable|disable> <id>');
  console.log('  julius link verify <connector-dir>');
  console.log('  julius make <github-url|http-url|path|cli-bin> [--name <id>] [--out <dir>] [--no-link] [-y]');
  console.log('  julius links');
  console.log('  julius unlink <id>');
}

function parseFlags(args: string[]): {
  yes: boolean;
  all: boolean;
  help: boolean;
  noLink: boolean;
  version?: string;
  name?: string;
  out?: string;
  positionals: string[];
} {
  let yes = false;
  let all = false;
  let help = false;
  let noLink = false;
  let version: string | undefined;
  let name: string | undefined;
  let out: string | undefined;
  const positionals: string[] = [];

  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    if (a === '-y' || a === '--yes') yes = true;
    else if (a === '--all') all = true;
    else if (a === '-h' || a === '--help') help = true;
    else if (a === '--no-link') noLink = true;
    else if (a === '--version' && i + 1 < args.length) version = args[++i];
    else if (a === '--name' && i + 1 < args.length) name = args[++i];
    else if (a === '--out' && i + 1 < args.length) out = args[++i];
    else positionals.push(a);
  }
  return { yes, all, help, noLink, version, name, out, positionals };
}

export async function runConnectorCli(argv: string[]): Promise<number> {
  const [raw0, ...rawRest] = argv;
  let subcmd = (raw0 || 'list').toLowerCase();
  let rest = rawRest;

  if (subcmd === 'connectors' || subcmd === 'connector') {
    subcmd = (rawRest[0] || 'list').toLowerCase();
    rest = rawRest.slice(1);
  } else if (subcmd === 'link' && rawRest[0] && !rawRest[0].startsWith('-') && NESTED_SUBCMDS.has(rawRest[0].toLowerCase()) && !existsSync(rawRest[0])) {
    subcmd = rawRest[0].toLowerCase();
    rest = rawRest.slice(1);
  }

  const { yes, all, help, noLink, version, name, out, positionals } = parseFlags(rest);
  if (help || subcmd === 'help') {
    printCliHelp();
    return 0;
  }
  const loader = new DotLoader();

  const onSigInt = () => {
    loader.stop(false);
    process.stdout.write('\x1b[?25h\x1b[2 q\n');
    process.exit(130);
  };
  process.once('SIGINT', onSigInt);

  try {
    if (subcmd === 'link') {
      const target = positionals[0];
      if (!target) {
        console.error('Usage: julius link <name|url|path> [-y] [--version x.y.z]');
        return 1;
      }

      const { record } = await linkConnector(target, {
        yes,
        version,
        onConfirm: async (manifest, info) => {
          if (info) console.log(`  ${info}`);
          for (const line of formatTrustSummary(manifest)) console.log(line);
          if (yes) return true;
          return await promptInstallConfirmation(`Install ${manifest.id}?`);
        },
        onStage: (stage, detail) => {
          if (stage === 'downloading') {
            loader.start(`Downloading ${detail || target}`);
          } else if (stage === 'verifying') {
            loader.stop(true);
            console.log('  Verifying checksum...');
          } else if (stage === 'bootstrapping') {
            console.log('  Setting up isolated runtime...');
          }
        },
      });

      loader.stop(false);
      console.log(`  Done. Linked ${record.id}${formatCapabilitiesSummary(record.manifest)}.`);
      return 0;
    }

    if (subcmd === 'make') {
      const target = positionals[0];
      if (!target) {
        console.error('Usage: julius make <github-url|http-url|path|cli-bin> [--name <id>] [--out <dir>] [--no-link] [-y]');
        return 1;
      }
      loader.start(`Building connector for ${target}`);
      const built = await generateConnectorFromTarget(target, { name, outDir: out });
      loader.stop(true);
      console.log(`  Generated ${built.manifest.id} (${built.manifest.kind} · ${built.smokeStatus}) at ${built.pkgDir}`);
      if (noLink || out) {
        return 0;
      }
      try {
        const { record } = await linkConnector(built.pkgDir, {
          yes,
          onConfirm: async (manifest, info) => {
            if (info) console.log(`  ${info}`);
            for (const line of formatTrustSummary(manifest)) console.log(line);
            if (yes) return true;
            return await promptInstallConfirmation(`Install ${manifest.id}?`);
          },
        });
        console.log(`  Done. Linked ${record.id}${formatCapabilitiesSummary(record.manifest)}.`);
      } finally {
        if (!out && existsSync(built.pkgDir)) {
          rmSync(built.pkgDir, { recursive: true, force: true, maxRetries: 3, retryDelay: 50 });
        }
      }
      return 0;
    }

    if (subcmd === 'verify') {
      const target = positionals[0];
      if (!target) {
        console.error('Usage: julius link verify <connector-id|connector-dir>');
        return 1;
      }
      let targetDir = resolve(target);
      if (!existsSync(join(targetDir, 'connector.json'))) {
        const installedRec = getInstalledConnector(target);
        if (installedRec?.install_dir && existsSync(join(installedRec.install_dir, 'connector.json'))) {
          targetDir = installedRec.install_dir;
        }
      }
      const res = await verifyConnectorPackage(targetDir);
      console.log(JSON.stringify(res, null, 2));
      return res.passed ? 0 : 1;
    }

    if (subcmd === 'unlink') {
      const id = positionals[0];
      if (!id) {
        console.error('Usage: julius unlink <id>');
        return 1;
      }
      const removed = unlinkConnector(id);
      if (!removed) {
        console.error(`  Connector "${id}" is not installed.`);
        return 1;
      }
      console.log(`  Done. Unlinked ${id}.`);
      return 0;
    }

    if (subcmd === 'list' || subcmd === 'links') {
      const records = listInstalledConnectors();
      if (records.length === 0) {
        console.log('  No connectors linked yet. Run: julius link <name>');
        return 0;
      }
      for (const r of records) {
        const status = r.enabled ? 'ready' : 'disabled';
        console.log(`  • ${r.id} (v${r.version} · ${r.kind} · ${r.trust_tier} · ${status})`);
      }
      return 0;
    }

    if (subcmd === 'search') {
      const q = positionals.join(' ').toLowerCase();
      const { index } = await loadCatalog();
      const hits = index.connectors.filter((c) => {
        if (!q) return true;
        return (
          c.id.toLowerCase().includes(q) ||
          c.description.toLowerCase().includes(q) ||
          (c.tags || []).some((t) => t.toLowerCase().includes(q)) ||
          (c.aliases || []).some((a) => a.toLowerCase().includes(q))
        );
      });
      if (hits.length === 0) {
        console.log(`  No connectors matched "${q}".`);
        return 0;
      }
      for (const h of hits) {
        console.log(`  • ${h.id} (v${h.version} · ${h.kind} · ${h.trust_tier}) — ${h.description}`);
      }
      return 0;
    }

    if (subcmd === 'update') {
      const targetId = all ? undefined : positionals[0];
      const updated = await updateInstalledConnectors(targetId, yes);
      if (updated.length === 0) {
        console.log('  All linked connectors are up to date.');
      } else {
        console.log(`  Done. Updated: ${updated.join(', ')}.`);
      }
      return 0;
    }

    if (subcmd === 'enable' || subcmd === 'disable') {
      const id = positionals[0];
      if (!id) {
        console.error(`Usage: julius link ${subcmd} <id>`);
        return 1;
      }
      const rec = setConnectorEnabled(id, subcmd === 'enable');
      console.log(`  Done. Connector ${rec.id} is now ${rec.enabled ? 'enabled' : 'disabled'}.`);
      return 0;
    }

    console.error(`Unknown connector command: ${subcmd}`);
    return 1;
  } catch (err) {
    loader.stop(false);
    console.error(`  Error: ${err instanceof Error ? err.message : String(err)}`);
    return 1;
  } finally {
    process.off('SIGINT', onSigInt);
  }
}

const isMain = Boolean(process.argv[1] && (process.argv[1].endsWith('cli.js') || process.argv[1].endsWith('cli.ts')));
if (isMain && !process.env.JULIUS_CONNECTOR_CLI_NO_AUTO) {
  runConnectorCli(process.argv.slice(2)).then((code) => process.exit(code));
}
