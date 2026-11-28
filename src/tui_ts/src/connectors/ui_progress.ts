import { createInterface } from 'node:readline';
import { isLoopbackUrl, type ConnectorManifest } from './schema.js';

export class DotLoader {
  private timer: NodeJS.Timeout | null = null;
  private dots = 0;
  private label = '';
  private readonly isTty: boolean;

  constructor() {
    this.isTty = Boolean(process.stdout.isTTY);
  }

  public start(label: string): void {
    this.stop(false);
    this.label = label;
    this.dots = 1;
    if (!this.isTty) {
      process.stdout.write(`  ${this.label}...\n`);
      return;
    }
    process.stdout.write('\x1b[2 q');
    this.renderFrame();
    this.timer = setInterval(() => {
      this.dots = (this.dots % 3) + 1;
      this.renderFrame();
    }, 250);
  }

  private renderFrame(): void {
    const suffix = '.'.repeat(this.dots);
    process.stdout.write(`\r\x1b[2K  ${this.label}${suffix}`);
  }

  public stop(finalNewline = true): void {
    if (this.timer) {
      clearInterval(this.timer);
      this.timer = null;
    }
    if (this.isTty && this.label) {
      if (finalNewline) {
        process.stdout.write(`\r\x1b[2K  ${this.label}...\n\x1b[?25h\x1b[2 q`);
      } else {
        process.stdout.write('\r\x1b[2K\x1b[?25h\x1b[2 q');
      }
      this.label = '';
    }
  }
}

export function formatTrustSummary(manifest: ConnectorManifest): string[] {
  const lines: string[] = [];
  const netScopes = manifest.permissions.network.length
    ? manifest.permissions.network.join(', ')
    : 'none';
  let locationHint = '';
  if (manifest.capabilities.provider?.endpoint) {
    const local = isLoopbackUrl(manifest.capabilities.provider.endpoint);
    locationHint = local ? ' (LOCALHOST)' : ' (REMOTE)';
  }
  lines.push(
    `  Permissions: network (${netScopes}${locationHint}), filesystem (${manifest.permissions.filesystem}), runtime (${manifest.install.runtime})`,
  );
  if (manifest.notice) {
    lines.push(`  Notice: ${manifest.notice}`);
  }
  return lines;
}

export async function promptInstallConfirmation(question: string): Promise<boolean> {
  if (!process.stdin.isTTY) {
    return false;
  }
  const rl = createInterface({ input: process.stdin, output: process.stdout });
  return await new Promise<boolean>((resolvePromise) => {
    rl.question(`  ${question} [Y/n] `, (answer) => {
      rl.close();
      const clean = answer.trim().toLowerCase();
      resolvePromise(clean === '' || clean === 'y' || clean === 'yes');
    });
  });
}
