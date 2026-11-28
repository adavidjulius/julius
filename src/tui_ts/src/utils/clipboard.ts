import { spawn, spawnSync } from 'node:child_process';

/**
 * Cross-platform clipboard helper.
 * On macOS, directly pipes to pbcopy / pbpaste.
 * On Linux, uses xclip or wl-copy / wl-paste.
 * On Windows, uses clip.exe / PowerShell Get-Clipboard.
 */
export function copyToClipboard(text: string): boolean {
  if (!text) return false;

  try {
    const isMac = process.platform === 'darwin';
    const isWindows = process.platform === 'win32';

    const spawnWriter = (bin: string, binArgs: string[], fallback?: () => void) => {
      const child = spawn(bin, binArgs, { stdio: ['pipe', 'ignore', 'ignore'], windowsHide: true });
      child.on('error', () => {
        if (fallback) fallback();
      });
      child.stdin?.on('error', () => {});
      child.stdin?.write(text, 'utf-8');
      child.stdin?.end();
    };

    if (isMac) {
      spawnWriter('pbcopy', [], () => {
        writeOsc52Clipboard(text);
      });
    } else if (isWindows) {
      const psScript =
        '$text = [System.IO.StreamReader]::new([Console]::OpenStandardInput(), [System.Text.UTF8Encoding]::new($false)).ReadToEnd(); Set-Clipboard -Value $text';
      spawnWriter('powershell', ['-NoProfile', '-Command', psScript], () => {
        spawnWriter('clip', [], () => {
          writeOsc52Clipboard(text);
        });
      });
    } else if (process.env.WAYLAND_DISPLAY) {
      spawnWriter('wl-copy', [], () => {
        spawnWriter('xclip', ['-selection', 'clipboard'], () => {
          spawnWriter('xsel', ['--clipboard', '--input'], () => {
            writeOsc52Clipboard(text);
          });
        });
      });
    } else {
      spawnWriter('xclip', ['-selection', 'clipboard'], () => {
        spawnWriter('xsel', ['--clipboard', '--input'], () => {
          spawnWriter('wl-copy', [], () => {
            writeOsc52Clipboard(text);
          });
        });
      });
    }
    return true;
  } catch {
    return false;
  }
}

/**
 * Build an OSC 52 escape sequence for copying UTF-8 text over SSH / remote terminals.
 */
export function buildOsc52Sequence(text: string): string {
  const b64 = Buffer.from(text, 'utf-8').toString('base64');
  return `\x1b]52;c;${b64}\x07`;
}

/**
 * Emit an OSC 52 clipboard write to a TTY stream (no-op on non-TTY streams unless forced).
 */
export function writeOsc52Clipboard(
  text: string,
  stream?: { write: (chunk: string) => unknown; isTTY?: boolean },
): boolean {
  if (!text) return false;
  const target = stream || (typeof process !== 'undefined' ? process.stdout : undefined);
  if (!target) return false;
  if (!stream && !target.isTTY) return false;
  try {
    target.write(buildOsc52Sequence(text));
    return true;
  } catch {
    return false;
  }
}

export function readFromClipboard(): string {
  try {
    const isMac = process.platform === 'darwin';
    const isWindows = process.platform === 'win32';

    if (isMac) {
      const res = spawnSync('pbpaste', [], { encoding: 'utf-8', timeout: 1000 });
      const text = res.stdout ? res.stdout.trim() : '';
      if (text) return text;

      // If pbpaste is empty, check if Finder has a copied file (class furl)
      try {
        const script = 'try\nset f to POSIX path of (the clipboard as «class furl»)\nreturn f\nend try';
        const fileRes = spawnSync('osascript', ['-e', script], { encoding: 'utf-8', timeout: 1000 });
        const filePath = fileRes.stdout ? fileRes.stdout.trim() : '';
        if (filePath && filePath !== 'missing value') {
          return filePath;
        }
      } catch {}
      return '';
    } else if (isWindows) {
      const res = spawnSync('powershell', ['-NoProfile', '-Command', 'Get-Clipboard'], { encoding: 'utf-8', timeout: 1000 });
      return res.stdout ? res.stdout.replace(/\r\n/g, '\n').trim() : '';
    } else {
      // Linux: Try wl-paste, xclip, then xsel
      try {
        const res = spawnSync('wl-paste', [], { encoding: 'utf-8', timeout: 1000 });
        if (res.status === 0 && res.stdout) return res.stdout;
      } catch {
        // Fall back to xclip
      }
      try {
        const res = spawnSync('xclip', ['-selection', 'clipboard', '-o'], { encoding: 'utf-8', timeout: 1000 });
        if (res.status === 0 && res.stdout) return res.stdout;
      } catch {
        // Fall back to xsel
      }
      const xselRes = spawnSync('xsel', ['--clipboard', '--output'], { encoding: 'utf-8', timeout: 1000 });
      return xselRes.stdout || '';
    }
  } catch {
    return '';
  }
}
