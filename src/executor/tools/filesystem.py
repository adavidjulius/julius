"""Filesystem, AST symbol, and workspace search tool implementations."""
from __future__ import annotations

import fnmatch
import logging
import os
import re as _re_module
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from src.action_executor import ActionExecutor, ActionResult

logger = logging.getLogger(__name__)


def _result(executor: "ActionExecutor", **kwargs: Any) -> "ActionResult":
    from src.action_executor import ActionResult

    return ActionResult(**kwargs)


def _audit(action: str, path: str, details: str = "") -> None:
    from src.action_executor import _write_audit

    _write_audit(action, path, details)


def read_file(
    executor: "ActionExecutor",
    path: str,
    start_line: int | None = None,
    end_line: int | None = None,
    pages: str | None = None,
) -> "ActionResult":
    """Read a file (optionally a line range or PDF page range)."""
    try:
        resolved = executor._resolve_path(path)
        file_path = Path(resolved)

        if not file_path.exists():
            return _result(executor, success=False, output=f"File not found: {path}", action="read_file", error="not_found")
        if not file_path.is_file():
            return _result(executor, success=False, output=f"Not a file: {path}", action="read_file", error="not_a_file")

        executor._read_files.add(str(file_path.resolve()))

        if file_path.suffix.lower() == ".pdf":
            try:
                import pypdf

                reader = pypdf.PdfReader(str(file_path))
                total_pages = len(reader.pages)
                page_start, page_end = 1, min(total_pages, 10)
                if pages:
                    parts = pages.split("-")
                    page_start = max(1, int(parts[0].strip()))
                    page_end = min(total_pages, int(parts[1].strip()) if len(parts) > 1 else page_start)
                extracted = []
                for p in range(page_start - 1, page_end):
                    p_text = reader.pages[p].extract_text() or "(no text)"
                    extracted.append(f"--- Page {p + 1} ---\n{p_text}")
                header = f"File: {path} (PDF pages {page_start}-{page_end} of {total_pages})"
                return _result(executor, success=True, output=f"{header}\n\n" + "\n\n".join(extracted), action="read_file")
            except Exception as pdf_err:
                logger.warning("PDF extraction error: %s", pdf_err)

        lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        total_lines = len(lines)

        s = max(1, start_line or 1)
        e = min(total_lines, end_line or total_lines)

        if s > total_lines:
            return _result(
                executor,
                success=False,
                output=f"Start line {s} exceeds total lines {total_lines} in {path}",
                action="read_file",
                error="range_error",
            )

        if (e - s + 1) > executor.max_file_read_lines:
            e = s + executor.max_file_read_lines - 1

        selected = lines[s - 1 : e]
        numbered_lines = [f"{i:>5}: {line.rstrip()}" for i, line in enumerate(selected, start=s)]
        header = f"File: {path} (lines {s}-{e} of {total_lines})"
        return _result(executor, success=True, output=f"{header}\n" + "\n".join(numbered_lines), action="read_file")
    except PermissionError as exc:
        return _result(executor, success=False, output=str(exc), action="read_file", error="permission")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error reading file: {exc}", action="read_file", error=str(exc))


def write_file(executor: "ActionExecutor", path: str, content: str) -> "ActionResult":
    """Create or overwrite a file cleanly inside policy and sandbox bounds."""
    plan_err = executor._check_plan_mode_restriction("write_file", path)
    if plan_err:
        return plan_err
    try:
        resolved = executor._resolve_path(path, mode="write")
        file_path = Path(resolved)

        if executor.strict_write_paths:
            resolved_p = Path(resolved).resolve()
            allowed = any(
                resolved_p == Path(sp).resolve() or Path(sp).resolve() in resolved_p.parents
                for sp in executor.strict_write_paths
            )
            if not allowed:
                return _result(
                    executor,
                    success=False,
                    output=f"Write blocked: {path} is outside the strict write paths.\nAllowed paths: {executor.strict_write_paths}",
                    action="write_file",
                    error="strict_path_violation",
                )

        file_path.parent.mkdir(parents=True, exist_ok=True)
        executor._last_working_dir = str(file_path.parent)
        executor._snapshot_file(resolved)

        existed = file_path.exists()
        if existed:
            backup_path = str(file_path) + ".bak"
            shutil.copy2(str(file_path), backup_path)
            logger.info("Backup created: %s", backup_path)

        existed_crlf = existed and (b"\r\n" in file_path.read_bytes())
        eol = "" if ("\r\n" in content) else ("\r\n" if existed_crlf else "\n")
        with file_path.open("w", encoding="utf-8", newline=eol) as handle:
            handle.write(content)

        action_word = "Updated" if existed else "Created"
        line_count = len(content.splitlines())
        _audit("write_file", path, f"{line_count} lines")
        sec_warnings = executor._policy.scan_code_security(path, content)
        warning_text = ("\n\n" + "\n".join(sec_warnings)) if sec_warnings else ""
        return _result(
            executor,
            success=True,
            output=f"{action_word} {path} ({line_count} lines, {len(content)} bytes){warning_text}",
            action="write_file",
        )
    except PermissionError as exc:
        return _result(executor, success=False, output=str(exc), action="write_file", error="permission")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error writing file: {exc}", action="write_file", error=str(exc))


def edit_file(
    executor: "ActionExecutor",
    path: str,
    old_text: str,
    new_text: str,
    replace_all: bool = False,
) -> "ActionResult":
    """Replace an exact target string in a file with backup & rollback snapshot."""
    plan_err = executor._check_plan_mode_restriction("edit_file", path)
    if plan_err:
        return plan_err
    try:
        resolved = executor._resolve_path(path, mode="write")
        file_path = Path(resolved)
        if not file_path.exists():
            return _result(executor, success=False, output=f"File not found: {path}", action="edit_file", error="not_found")

        had_crlf = file_path.exists() and (b"\r\n" in file_path.read_bytes())
        original = file_path.read_text(encoding="utf-8", errors="replace")

        if old_text not in original:
            return _result(
                executor,
                success=False,
                output=f"Target text not found in {path}. Make sure the old_text matches exactly (including whitespace and indentation).",
                action="edit_file",
                error="text_not_found",
            )

        count = original.count(old_text)
        if not replace_all and count > 1:
            return _result(
                executor,
                success=False,
                output=f"Target text matched {count} times in {path} (must be unique). Include more surrounding context lines or set replace_all: true.",
                action="edit_file",
                error="ambiguous_match",
            )

        executor._snapshot_file(resolved)
        shutil.copy2(str(file_path), str(file_path) + ".bak")

        modified = original.replace(old_text, new_text) if replace_all else original.replace(old_text, new_text, 1)
        with file_path.open("w", encoding="utf-8", newline=("\r\n" if had_crlf else "\n")) as handle:
            handle.write(modified.replace("\r\n", "\n"))

        sec_warnings = executor._policy.scan_code_security(path, modified)
        warning_text = ("\n\n" + "\n".join(sec_warnings)) if sec_warnings else ""
        return _result(
            executor,
            success=True,
            output=f"Edited {path}: replaced {count} occurrence(s). Backup saved as {path}.bak{warning_text}",
            action="edit_file",
        )
    except PermissionError as exc:
        return _result(executor, success=False, output=str(exc), action="edit_file", error="permission")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error editing file: {exc}", action="edit_file", error=str(exc))


def multi_edit(executor: "ActionExecutor", path: str, edits: list[dict[str, Any]]) -> "ActionResult":
    """Apply multiple validated text replacements atomically."""
    plan_err = executor._check_plan_mode_restriction("multi_edit", path)
    if plan_err:
        return plan_err
    try:
        resolved = executor._resolve_path(path, mode="write")
        file_path = Path(resolved)
        if not file_path.exists():
            return _result(executor, success=False, output=f"File not found: {path}", action="multi_edit", error="not_found")
        if not isinstance(edits, list) or not edits:
            return _result(executor, success=False, output="No edits provided for multi_edit.", action="multi_edit", error="empty_edits")

        had_crlf = file_path.exists() and (b"\r\n" in file_path.read_bytes())
        original = file_path.read_text(encoding="utf-8", errors="replace")
        current = original

        for i, edit in enumerate(edits, start=1):
            old_text = edit.get("old_text")
            new_text = edit.get("new_text", "")
            if old_text is None:
                return _result(executor, success=False, output=f"Edit #{i} missing 'old_text'.", action="multi_edit", error="invalid_edit")
            count = current.count(old_text)
            if count == 0:
                return _result(
                    executor,
                    success=False,
                    output=f"Edit #{i} failed: target text not found in {path}. All changes aborted. Check whitespace and context.",
                    action="multi_edit",
                    error="text_not_found",
                )
            if count > 1:
                return _result(
                    executor,
                    success=False,
                    output=f"Edit #{i} failed: target text matched {count} times in {path} (must be unique). All changes aborted. Include more surrounding lines.",
                    action="multi_edit",
                    error="ambiguous_match",
                )
            current = current.replace(old_text, new_text, 1)

        executor._snapshot_file(resolved)
        shutil.copy2(str(file_path), str(file_path) + ".bak")
        with file_path.open("w", encoding="utf-8", newline=("\r\n" if had_crlf else "\n")) as handle:
            handle.write(current.replace("\r\n", "\n"))
        _audit("multi_edit", path, f"{len(edits)} edits applied")

        sec_warnings = executor._policy.scan_code_security(path, current)
        warning_text = ("\n\n" + "\n".join(sec_warnings)) if sec_warnings else ""
        return _result(
            executor,
            success=True,
            output=f"Applied {len(edits)} edit(s) atomically to {path}. Backup saved as {path}.bak{warning_text}",
            action="multi_edit",
        )
    except PermissionError as exc:
        return _result(executor, success=False, output=str(exc), action="multi_edit", error="permission")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error in multi_edit: {exc}", action="multi_edit", error=str(exc))


def delete_file(executor: "ActionExecutor", path: str) -> "ActionResult":
    """Delete a file or directory safely after snapshotting targets for /undo."""
    plan_err = executor._check_plan_mode_restriction("delete_file", path)
    if plan_err:
        return plan_err
    try:
        resolved = executor._resolve_path(path, mode="write")
        target = Path(resolved)
        if not target.exists():
            return _result(executor, success=True, output=f"File '{path}' does not exist (already deleted or removed).", action="delete_file")
        if target.is_dir():
            snap_count = 0
            for child in sorted(target.rglob("*")):
                if child.is_file():
                    executor._snapshot_file(str(child.resolve()))
                    snap_count += 1
                    if snap_count >= 200:
                        break
            shutil.rmtree(target)
        else:
            executor._snapshot_file(resolved)
            target.unlink()
        _audit("DELETE", str(target), "delete_file")
        return _result(executor, success=True, output=f"Successfully deleted {target}.", action="delete_file")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error deleting file {path}: {exc}", action="delete_file", error=str(exc))


def load_ignore_patterns(workspace_root: str) -> set[str]:
    defaults = {
        "node_modules", ".git", "__pycache__", ".pytest_cache",
        ".venv", "venv", ".turbo", ".next", ".cache", "dist", "build",
        "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb",
    }
    for ignore_file in (".juliusignore", ".gitignore"):
        fp = Path(workspace_root) / ignore_file
        if fp.exists():
            try:
                for line in fp.read_text(encoding="utf-8", errors="ignore").splitlines():
                    cleaned = line.strip()
                    if cleaned and not cleaned.startswith("#"):
                        clean_pat = cleaned.strip("/")
                        if clean_pat:
                            defaults.add(clean_pat)
            except OSError:
                pass
    return defaults


def is_ignored_entry(name: str, *, is_dir: bool = False, ignore_patterns: set[str] | None = None, workspace_root: str = ".") -> bool:
    patterns = ignore_patterns if ignore_patterns is not None else load_ignore_patterns(workspace_root)
    if name in patterns:
        return True
    suffix = "/" if is_dir else ""
    return any(fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(name + suffix, pat) for pat in patterns)


def list_directory(executor: "ActionExecutor", path: str = ".") -> "ActionResult":
    """List directory contents with file sizes, filtering out heavy ignore patterns."""
    try:
        resolved = executor._resolve_path(path)
        dir_path = Path(resolved)
        if not dir_path.exists():
            return _result(executor, success=False, output=f"Directory not found: {path}", action="list_dir", error="not_found")
        if not dir_path.is_dir():
            return _result(executor, success=False, output=f"Not a directory: {path}", action="list_dir", error="not_a_dir")

        ignore_patterns = executor._load_ignore_patterns()
        all_entries = sorted(dir_path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        entries = [e for e in all_entries if not executor._is_ignored(e.name, is_dir=e.is_dir(), ignore_patterns=ignore_patterns)]
        ignored_count = len(all_entries) - len(entries)

        status_note = f", {ignored_count} ignored by .juliusignore" if ignored_count else ""
        lines = [f"Directory: {path} ({len(entries)} entries{status_note})", ""]
        for entry in entries[:100]:
            if entry.is_dir():
                try:
                    child_count = sum(1 for _ in entry.iterdir()) if entry.exists() else 0
                except OSError:
                    child_count = 0
                lines.append(f"  📁 {entry.name}/ ({child_count} items)")
            else:
                try:
                    size = entry.stat().st_size
                except OSError:
                    size = 0
                if size < 1024:
                    size_str = f"{size}B"
                elif size < 1024 * 1024:
                    size_str = f"{size / 1024:.1f}KB"
                else:
                    size_str = f"{size / (1024 * 1024):.1f}MB"
                lines.append(f"  📄 {entry.name} ({size_str})")

        if len(entries) > 100:
            lines.append(f"  ... and {len(entries) - 100} more entries")
        return _result(executor, success=True, output="\n".join(lines), action="list_dir")
    except PermissionError as exc:
        return _result(executor, success=False, output=str(exc), action="list_dir", error="permission")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error listing directory: {exc}", action="list_dir", error=str(exc))


def search_files(executor: "ActionExecutor", pattern: str, path: str = ".") -> "ActionResult":
    """Search for a pattern in files using argument arrays (shell=False) with Python fallback."""
    try:
        resolved = executor._resolve_path(path)
        if len(pattern) > 500:
            return _result(executor, success=False, output="Search pattern too long (max 500 chars).", action="search_files", error="pattern_too_long")

        for cmd_name in ("rg", "grep"):
            cmd_path = shutil.which(cmd_name)
            if not cmd_path:
                continue
            if cmd_name == "rg":
                args = [
                    cmd_path, "--no-heading", "--line-number", "--max-count=15",
                    "--max-columns=300", "--max-columns-preview",
                ]
                julius_ignore_path = Path(executor.workspace_root) / ".juliusignore"
                if julius_ignore_path.exists():
                    args.extend(["--ignore-file", str(julius_ignore_path)])
                for def_ignore in (
                    "node_modules", ".git", "__pycache__", ".venv", "dist", "build",
                    ".pytest_cache", ".julius", "frontend/assets",
                    "*.min.js", "*.min.css", "*.bundle.js", "*.map",
                    "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
                ):
                    args.extend(["--glob", f"!{def_ignore}"])
                args.extend(["--", pattern, resolved])
            else:
                args = [
                    cmd_path, "-rnEI", "-m", "15",
                    "--exclude-dir=node_modules", "--exclude-dir=.git",
                    "--exclude-dir=__pycache__", "--exclude-dir=.venv",
                    "--exclude-dir=dist", "--exclude-dir=build",
                    "--exclude-dir=.pytest_cache", "--exclude-dir=.julius",
                    "--exclude-dir=Library", "--exclude-dir=Music",
                    "--exclude-dir=Movies", "--exclude-dir=Cache",
                    "--exclude-dir=assets",
                    "--exclude=*.min.js", "--exclude=*.min.css",
                    "--exclude=*.bundle.js", "--exclude=*.map",
                    "--exclude=package-lock.json", "--exclude=yarn.lock", "--exclude=pnpm-lock.yaml",
                    "--exclude=*.png", "--exclude=*.jpg", "--exclude=*.jpeg", "--exclude=*.gif",
                    "--exclude=*.ico", "--exclude=*.icns", "--exclude=*.woff", "--exclude=*.woff2",
                    "--exclude=*.ttf", "--exclude=*.otf", "--exclude=*.pdf", "--exclude=*.zip",
                    "--exclude=*.db", "--exclude=*.sqlite*", "--exclude=*.pyc",
                    "--exclude=*.exe", "--exclude=*.dll", "--exclude=*.so", "--exclude=*.dylib",
                    "--", pattern, resolved,
                ]
            try:
                result = subprocess.run(
                    args,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=8,
                    cwd=executor.workspace_root,
                )
                if result.returncode == 2 and not result.stdout:
                    retry_args = (args[:-3] + ["-F"] + args[-3:]) if cmd_name == "rg" else [("-rnFI" if a == "-rnEI" else a) for a in args]
                    result = subprocess.run(
                        retry_args,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=8,
                        cwd=executor.workspace_root,
                    )
                if result.stdout:
                    bounded = [(ln[:300] + " ... [line truncated]") if len(ln) > 300 else ln for ln in result.stdout.strip().splitlines()]
                    output = "\n".join(bounded)
                else:
                    output = "(no matches found)"
                if len(output) > executor.max_bash_output_chars:
                    output = output[: executor.max_bash_output_chars] + "\n... (results truncated)"
                return _result(executor, success=True, output=f'Search results for "{pattern}" in {path}:\n\n{output}', action="search_files")
            except subprocess.TimeoutExpired:
                return _result(
                    executor,
                    success=True,
                    output=f'Search timed out after 8s for pattern "{pattern}". Try narrowing the path or pattern.',
                    action="search_files",
                )
            except FileNotFoundError:
                continue

        try:
            rx = _re_module.compile(pattern, _re_module.IGNORECASE)
        except _re_module.error:
            rx = _re_module.compile(_re_module.escape(pattern), _re_module.IGNORECASE)

        skip_dirs = {".git", "node_modules", ".venv", "__pycache__", "dist", "build", ".pytest_cache", ".julius", "assets"}
        skip_exts = {
            ".png", ".jpg", ".jpeg", ".gif", ".ico", ".icns", ".woff", ".woff2",
            ".ttf", ".otf", ".pdf", ".zip", ".db", ".sqlite", ".sqlite3",
            ".pyc", ".exe", ".dll", ".so", ".dylib", ".map",
        }
        matches = []
        target_dir = Path(resolved)
        files_to_scan = (
            [target_dir]
            if target_dir.is_file()
            else [
                p
                for p in target_dir.rglob("*")
                if p.is_file()
                and not any(part in skip_dirs for part in p.parts)
                and p.suffix.lower() not in skip_exts
                and not p.name.endswith((".min.js", ".min.css", ".bundle.js"))
            ]
        )
        for file_path in files_to_scan:
            try:
                text = file_path.read_text(encoding="utf-8", errors="ignore")
                for line_num, line in enumerate(text.splitlines(), start=1):
                    if rx.search(line):
                        try:
                            rel = file_path.relative_to(executor.workspace_root)
                        except ValueError:
                            rel = file_path
                        entry = f"{rel}:{line_num}:{line.strip()}"
                        if len(entry) > 300:
                            entry = entry[:300] + " ... [line truncated]"
                        matches.append(entry)
                        if len(matches) >= 100:
                            break
                if len(matches) >= 100:
                    break
            except OSError:
                continue

        output = "\n".join(matches) if matches else "(no matches found)"
        if len(output) > executor.max_bash_output_chars:
            output = output[: executor.max_bash_output_chars] + "\n... (results truncated)"
        return _result(executor, success=True, output=f'Search results for "{pattern}" in {path}:\n\n{output}', action="search_files")
    except PermissionError as exc:
        return _result(executor, success=False, output=str(exc), action="search_files", error="permission")
    except Exception as exc:
        return _result(executor, success=False, output=f"Search error: {exc}", action="search_files", error=str(exc))


from .intelligence import list_symbols_tool, read_symbol, search_semantic


def glob_files(executor: "ActionExecutor", pattern: str, path: str = ".") -> "ActionResult":
    """Find files by glob pattern inside resolved path bounds."""
    try:
        resolved = executor._resolve_path(path)
        root = Path(resolved)
        if not root.exists():
            return _result(executor, success=False, output=f"Path not found: {path}", action="glob", error="not_found")

        ignore_dirs = {".git", "__pycache__", "node_modules", ".venv", "venv"}
        matches: list[str] = []
        for p in root.glob(pattern):
            if any(part in ignore_dirs for part in p.parts if part not in pattern):
                continue
            try:
                rel = p.relative_to(Path(executor.workspace_root))
                matches.append(rel.as_posix())
            except ValueError:
                matches.append(p.as_posix())

        matches.sort()
        if not matches:
            return _result(executor, success=True, output=f"No files matched pattern '{pattern}' under '{path}'.", action="glob", data=[])

        max_display = 100
        lines = [f"Found {len(matches)} match(es) for '{pattern}':"]
        lines.extend(f"  {m}" for m in matches[:max_display])
        if len(matches) > max_display:
            lines.append(f"  ... and {len(matches) - max_display} more.")
        return _result(executor, success=True, output="\n".join(lines), action="glob", data=matches)
    except Exception as exc:
        return _result(executor, success=False, output=f"Error running glob: {exc}", action="glob", error=str(exc))
