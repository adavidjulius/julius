import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import type { AttachmentItem } from '../types.js';

/**
 * Unescapes shell-escaped paths pasted or dragged into terminal (e.g. "path\ with\ spaces.pdf" -> "path with spaces.pdf").
 * Also removes surrounding single or double quotes and resolves tilde (~).
 */
export function unescapeShellPath(cand: string): string {
  if (!cand) return '';
  let res = cand.trim();
  // Strip outer quotes
  if ((res.startsWith("'") && res.endsWith("'")) || (res.startsWith('"') && res.endsWith('"'))) {
    res = res.slice(1, -1);
  }
  // Unescape POSIX backslash-escaped spaces/metacharacters without corrupting Windows backslashes
  const isWinPathLike =
    /^[a-zA-Z]:[\\/]/.test(res) ||
    res.startsWith('\\\\') ||
    (process.platform === 'win32' && res.includes('\\') && !res.includes('/'));
  if (!isWinPathLike) {
    res = res.replace(/\\([ \t\(\)\[\]\{\}'"\\&$#!*?~@^+=;:,<>])/g, '$1');
  }
  // Expand tilde
  if (res.startsWith('~')) {
    res = res.replace(/^~/, os.homedir() || process.env.HOME || process.env.USERPROFILE || '');
  }
  return res.trim();
}

export function isValidDroppedPath(cand: string): boolean {
  if (!cand || cand.length < 3) return false;
  const unescaped = unescapeShellPath(cand);
  const normalized = /^[a-zA-Z]:[\\/]+$/.test(unescaped)
    ? unescaped.slice(0, 3)
    : unescaped.replace(/[\\/]+$/, '');
  if (
    !normalized ||
    ['/', '/bin', '/etc', '/dev', '/usr', '/tmp', '/var', '/private', '/System', '/Library'].includes(normalized) ||
    /^[a-zA-Z]:\\?$/.test(normalized)
  ) {
    return false;
  }
  if (!unescaped.includes('/') && !unescaped.includes('\\')) return false;
  try {
    return fs.existsSync(unescaped);
  } catch {
    return false;
  }
}

/**
 * Derives a clean, concise, short common display name for an attachment
 * (e.g. "Image (PNG)", "PDF Document", "Spreadsheet", "Folder")
 * so that long or messy raw filenames never clutter the TUI.
 */
export function getAttachmentCommonName(itemOrPath: AttachmentItem | string, isDir?: boolean): string {
  const p = typeof itemOrPath === 'string' ? itemOrPath : (itemOrPath.path || itemOrPath.name || '');
  const isDirectory = isDir ?? (typeof itemOrPath !== 'string' && itemOrPath.type === 'directory');
  if (isDirectory) {
    return 'Folder';
  }

  const ext = path.extname(p).toLowerCase().replace(/^\./, '');
  if (['png', 'jpg', 'jpeg', 'webp', 'gif', 'bmp', 'svg', 'ico'].includes(ext)) {
    return ext ? `Image (${ext.toUpperCase()})` : 'Image';
  }
  if (ext === 'pdf') {
    return 'PDF Document';
  }
  if (['doc', 'docx'].includes(ext)) {
    return 'Word Document';
  }
  if (['xls', 'xlsx', 'csv'].includes(ext)) {
    return 'Spreadsheet';
  }
  if (['zip', 'tar', 'gz', '7z', 'rar'].includes(ext)) {
    return 'Archive';
  }
  if (['mp3', 'wav', 'ogg', 'm4a', 'flac'].includes(ext)) {
    return 'Audio';
  }
  if (['mp4', 'mov', 'avi', 'mkv', 'webm'].includes(ext)) {
    return 'Video';
  }
  if (['ts', 'tsx', 'js', 'jsx', 'py', 'json', 'sh', 'bash', 'zsh', 'rs', 'go', 'c', 'cpp', 'html', 'css'].includes(ext)) {
    return `Code (${ext.toUpperCase()})`;
  }
  if (['md', 'txt', 'rtf', 'log'].includes(ext)) {
    return ext === 'md' ? 'Markdown' : 'Text Document';
  }
  if (ext) {
    return `File (${ext.toUpperCase()})`;
  }
  return 'Attached File';
}

/**
 * Extracts and resolves valid filesystem paths from dropped or pasted text.
 * Handles shell-escaped paths (\ ), quoted paths ('...'/\"...\"), file:// URLs,
 * tilde paths (~/...), and unquoted absolute paths.
 */
export function extractDroppedPaths(input: string): string[] {
  if (!input) return [];
  const results: string[] = [];
  const trimmed = input.trim();

  // 1. Whole string check: user dragged and dropped a single file or folder into the terminal window
  const wholeUnescaped = unescapeShellPath(trimmed);
  if (isValidDroppedPath(wholeUnescaped) && !results.includes(wholeUnescaped)) {
    results.push(wholeUnescaped);
    return results;
  }

  // 2. Quoted paths: '/path/to/file', "C:\path\to\file", etc.
  const quotedRegex = /['"]((?:\/|~|[a-zA-Z]:[\\/]|\\\\)[^'"]+?)['"]/g;
  let match: RegExpExecArray | null;
  while ((match = quotedRegex.exec(trimmed)) !== null) {
    const raw = match[1] ? match[1].trim() : '';
    const unescaped = unescapeShellPath(raw);
    if (isValidDroppedPath(unescaped) && !results.includes(unescaped)) {
      results.push(unescaped);
    }
  }

  // 3. File URLs: file:///path/to/file or file:///C:/path/to/file
  const fileUrlRegex = /file:\/\/(\/[^\s'"]+)/g;
  while ((match = fileUrlRegex.exec(trimmed)) !== null) {
    try {
      let decoded = decodeURIComponent(match[1] || '');
      if (/^\/[a-zA-Z]:[\\/]/.test(decoded)) {
        decoded = decoded.slice(1);
      }
      const unescaped = unescapeShellPath(decoded);
      if (isValidDroppedPath(unescaped) && !results.includes(unescaped)) {
        results.push(unescaped);
      }
    } catch {}
  }

  // 4. Shell-escaped or unquoted paths: /Users/..., ~/path..., C:\..., \\server\share...
  // Matches paths with shell-escaped spaces (\ ) or unquoted path characters
  const rawRegex = /(?:^|\s)((?:\/|~|[a-zA-Z]:[\\/]|\\\\)(?:\\ |[^\s'"])+)/g;
  while ((match = rawRegex.exec(trimmed)) !== null) {
    const raw = match[1] ? match[1].trim() : '';
    const cleaned = raw.replace(/[.,;:!?)]+$/, '');
    const unescaped = unescapeShellPath(cleaned);
    if (isValidDroppedPath(unescaped) && !results.includes(unescaped)) {
      results.push(unescaped);
    }
  }

  return results;
}

/**
 * Derives comprehensive metadata, media type, and iconic representation
 * for a dropped file or directory.
 */
export function getAttachmentDetails(filePath: string): AttachmentItem {
  const unescaped = unescapeShellPath(filePath);
  const normPath = path.resolve(unescaped);
  const name = path.basename(normPath);

  try {
    const stat = fs.statSync(normPath);
    const isDir = stat.isDirectory();
    const commonName = getAttachmentCommonName(normPath, isDir);

    if (isDir) {
      let count = 0;
      try {
        count = fs.readdirSync(normPath).length;
      } catch {}
      return {
        id: `att_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        name,
        commonName,
        path: normPath,
        type: 'directory',
        icon: '📁',
        sizeFormatted: `${count} item${count === 1 ? '' : 's'}`,
        itemCount: count,
      };
    }

    const ext = path.extname(normPath).toLowerCase();
    const isImage = ['.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.svg', '.ico'].includes(ext);
    const isCode = ['.ts', '.tsx', '.js', '.jsx', '.py', '.json', '.yaml', '.yml', '.sh', '.bash', '.zsh', '.css', '.html', '.rs', '.go', '.c', '.cpp', '.java'].includes(ext);
    const isDoc = ['.md', '.txt', '.pdf', '.csv', '.doc', '.docx', '.rtf', '.xml'].includes(ext);

    let type: AttachmentItem['type'] = 'file';
    let icon = '📦';
    if (isImage) {
      type = 'image';
      icon = '🖼️ ';
    } else if (isCode) {
      type = 'code';
      icon = '⚡';
    } else if (isDoc) {
      type = 'document';
      icon = '📄';
    }

    const sizeKb = stat.size < 1024
      ? `${stat.size} B`
      : stat.size < 1024 * 1024
        ? `${(stat.size / 1024).toFixed(1)} KB`
        : `${(stat.size / (1024 * 1024)).toFixed(1)} MB`;

    return {
      id: `att_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
      name,
      commonName,
      path: normPath,
      type,
      icon,
      sizeFormatted: sizeKb,
      bytes: stat.size,
    };
  } catch {
    return {
      id: `att_${Date.now()}`,
      name,
      commonName: getAttachmentCommonName(normPath, false),
      path: normPath,
      type: 'file',
      icon: '📎',
      sizeFormatted: 'Ready',
    };
  }
}
