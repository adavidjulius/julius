import { execFile } from 'node:child_process';

/**
 * Triggers attention notifications across terminal emulators and the host OS.
 * Useful when the agent requires human confirmation and the user may be in
 * another window, desktop, or application.
 */
export function notifyUserAttention(title: string, message: string, actionName?: string): void {
  try {
    // 1. Terminal Bell (\x07 / \a): Bounces Dock icon on macOS Terminal/iTerm2
    // and flashes/badges the terminal window/tab.
    if (typeof process !== 'undefined' && process.stdout?.write) {
      process.stdout.write('\x07');
      // 2. OSC 9 (iTerm2 / ConEmu / modern terminals notification escape)
      process.stdout.write(`\x1b]9;${title}: ${message}\x07`);
      // 3. OSC 777 (Ghostty / Kitty / rxvt desktop notification)
      process.stdout.write(`\x1b]777;notify;${title};${message}\x07`);
    }

    // 4. Host OS Native Notification Banner
    if (process.platform === 'darwin') {
      const safeTitle = title.replace(/"/g, '\\"');
      const safeMessage = message.replace(/"/g, '\\"');
      const script = `display notification "${safeMessage}" with title "${safeTitle}" sound name "Glass"`;
      const child = execFile('osascript', ['-e', script], () => {});
      child.unref();
    } else if (process.platform === 'linux') {
      const child = execFile('notify-send', ['-a', title, title, message], () => {});
      child.unref();
    }
  } catch {
    // Fail silently without disrupting TUI execution
  }
}
