"""Instant Linter Error Feedback for Julius.

Validates syntax and types immediately post-edit for Python, TypeScript/TSX,
and related languages. Surfaces concrete problem lines with line numbers and
error descriptions to enable instant LLM self-correction before test execution.
"""

from __future__ import annotations

import ast
import json
import logging
import os
import py_compile
import re
import shutil
import subprocess
from pathlib import Path
from typing import List, Optional

logger = logging.getLogger(__name__)


class LinterFeedback:
    """Validates syntax and type diagnostics on edited workspace files."""

    def __init__(self, workspace_root: str) -> None:
        self.workspace_root = str(Path(workspace_root).resolve())
        self._tsc_path = self._find_tsc_binary()

    def _find_tsc_binary(self) -> Optional[str]:
        """Discover the TypeScript compiler binary if available in the workspace or PATH."""
        # 1. System PATH
        which_tsc = shutil.which("tsc")
        if which_tsc and os.access(which_tsc, os.X_OK):
            return which_tsc

        # 2. Local tui_ts node_modules
        candidate_tui = Path(self.workspace_root) / "src" / "tui_ts" / "node_modules" / ".bin" / "tsc"
        if candidate_tui.exists() and os.access(str(candidate_tui), os.X_OK):
            return str(candidate_tui)

        # 3. Workspace root node_modules
        candidate_root = Path(self.workspace_root) / "node_modules" / ".bin" / "tsc"
        if candidate_root.exists() and os.access(str(candidate_root), os.X_OK):
            return str(candidate_root)

        return None

    def check_file_syntax(self, file_path: str) -> List[str]:
        """Check syntax of a file and return formatted error messages.

        Args:
            file_path: Relative or absolute path to the file.

        Returns:
            list[str]: Formatted error messages:
            '⚠️ Linter Error introduced in <file> on line <line>: <msg>'
            Returns empty list [] if syntax is valid or file type unsupported.
        """
        p = Path(file_path)
        if not p.is_absolute():
            p = Path(self.workspace_root) / p

        if not p.exists() or not p.is_file():
            return []

        resolved_p = p.resolve()
        resolved_ws = Path(self.workspace_root).resolve()
        try:
            rel_path = str(resolved_p.relative_to(resolved_ws))
        except ValueError:
            rel_path = str(p)

        ext = p.suffix.lower()

        if ext == ".py":
            return self._check_python_syntax(p, rel_path)
        elif ext in (".ts", ".tsx", ".js", ".jsx", ".mts", ".cts"):
            return self._check_ts_js_syntax(p, rel_path)
        elif ext == ".json":
            return self._check_json_syntax(p, rel_path)

        return []

    def _check_python_syntax(self, path: Path, rel_path: str) -> List[str]:
        """Validate Python syntax via ast.parse and py_compile."""
        try:
            content = path.read_text(encoding="utf-8")
        except Exception as e:
            return [f"⚠️ Linter Error introduced in {rel_path} on line 1: Unable to read file ({e})"]

        # 1. AST parser validation
        try:
            ast.parse(content, filename=str(path))
        except SyntaxError as exc:
            lineno = exc.lineno or 1
            msg = exc.msg or str(exc)
            return [f"⚠️ Linter Error introduced in {rel_path} on line {lineno}: {msg}"]

        # 2. Byte-compilation verification
        try:
            py_compile.compile(str(path), doraise=True)
        except py_compile.PyCompileError as exc:
            msg = str(exc)
            match = re.search(r", line (\d+)", msg)
            lineno = int(match.group(1)) if match else 1
            return [f"⚠️ Linter Error introduced in {rel_path} on line {lineno}: {msg.strip()}"]

        return []

    def _check_ts_js_syntax(self, path: Path, rel_path: str) -> List[str]:
        """Validate TypeScript/JavaScript syntax via tsc or fallback checks."""
        # If tsc is present, use it for authoritative compiler errors
        if self._tsc_path:
            try:
                cmd = [
                    self._tsc_path,
                    "--noEmit",
                    "--skipLibCheck",
                    "--target", "esnext",
                    str(path),
                ]
                proc = subprocess.run(
                    cmd,
                    cwd=self.workspace_root,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                if proc.returncode != 0:
                    errors = self._parse_tsc_errors(proc.stdout + "\n" + proc.stderr, rel_path)
                    if errors:
                        return errors
            except (subprocess.TimeoutExpired, Exception) as exc:
                logger.debug("tsc execution failed or timed out: %s", exc)

        # Fallback quick syntax heuristic validation
        return self._quick_ts_syntax_check(path, rel_path)

    def _parse_tsc_errors(self, output: str, target_rel_path: str) -> List[str]:
        """Parse tsc diagnostic output lines into structured problem messages."""
        results: List[str] = []
        pattern = re.compile(r"(?:^|\n)(.*?)\((\d+),(\d+)\):\s*error\s*(TS\d+:\s*.*)")

        for match in pattern.finditer(output):
            err_file = match.group(1).strip()
            line = match.group(2).strip()
            msg = match.group(4).strip()

            # Ensure error pertains to the tested file
            if target_rel_path.endswith(Path(err_file).name) or Path(err_file).name in target_rel_path:
                results.append(f"⚠️ Linter Error introduced in {target_rel_path} on line {line}: {msg}")

        return results

    def _quick_ts_syntax_check(self, path: Path, rel_path: str) -> List[str]:
        """Heuristic bracket and template literal balance check when tsc is unavailable."""
        try:
            content = path.read_text(encoding="utf-8")
        except Exception:
            return []

        lines = content.split("\n")
        stack: List[tuple[str, int]] = []
        pairs = {")": "(", "}": "{", "]": "["}

        in_multiline_comment = False
        for line_idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if in_multiline_comment:
                if "*/" in stripped:
                    in_multiline_comment = False
                    stripped = stripped.split("*/", 1)[1]
                else:
                    continue

            if "/*" in stripped:
                if "*/" in stripped:
                    stripped = re.sub(r"/\*.*?\*/", "", stripped)
                else:
                    in_multiline_comment = True
                    stripped = stripped.split("/*", 1)[0]

            # Strip single-line comments and simple strings (handling escaped quotes)
            stripped = re.sub(r"//.*$", "", stripped)
            stripped = re.sub(r"'(?:\\.|[^'\\])*'", "''", stripped)
            stripped = re.sub(r'"(?:\\.|[^"\\])*"', '""', stripped)

            for char in stripped:
                if char in "({[":
                    stack.append((char, line_idx))
                elif char in ")}]":
                    expected = pairs[char]
                    if not stack:
                        return [f"⚠️ Linter Error introduced in {rel_path} on line {line_idx}: Unexpected closing '{char}'"]
                    top_char, _ = stack.pop()
                    if top_char != expected:
                        return [f"⚠️ Linter Error introduced in {rel_path} on line {line_idx}: Mismatched closing '{char}', expected '{expected}'"]

        if stack:
            unclosed_char, unclosed_line = stack[-1]
            return [f"⚠️ Linter Error introduced in {rel_path} on line {unclosed_line}: Unclosed '{unclosed_char}'"]

        return []

    def _check_json_syntax(self, path: Path, rel_path: str) -> List[str]:
        """Validate JSON format."""
        try:
            content = path.read_text(encoding="utf-8")
            json.loads(content)
            return []
        except json.JSONDecodeError as exc:
            return [f"⚠️ Linter Error introduced in {rel_path} on line {exc.lineno}: JSONDecodeError: {exc.msg}"]
        except Exception as exc:
            return [f"⚠️ Linter Error introduced in {rel_path} on line 1: {exc}"]

    def get_diagnostics_delta(
        self,
        file_path: str,
        pre_content: Optional[str] = None,
        post_content: Optional[str] = None,
    ) -> List[str]:
        """Compute newly introduced syntax errors between pre-edit and post-edit states.

        If pre_content is given, checks if errors are newly introduced.
        """
        post_errors = self.check_file_syntax(file_path)
        if not post_errors:
            return []

        # If no baseline provided, return all current errors
        if pre_content is None:
            return post_errors

        # Temporary check of pre-content
        p = Path(file_path)
        if not p.is_absolute():
            p = Path(self.workspace_root) / p

        # Check syntax of pre_content if Python
        if p.suffix.lower() == ".py":
            try:
                ast.parse(pre_content)
                pre_valid = True
            except SyntaxError:
                pre_valid = False
            # If pre was valid, and post is invalid, the error was definitely introduced
            if pre_valid:
                return post_errors
            # If pre was already invalid, the error was pre-existing, not newly introduced
            return []

        if p.suffix.lower() == ".json":
            try:
                json.loads(pre_content)
                pre_valid = True
            except Exception:
                pre_valid = False
            if pre_valid:
                return post_errors
            return []

        return post_errors

    def format_feedback(self, problems: List[str]) -> str:
        """Format problem list into an immediate prompt guidance block."""
        if not problems:
            return ""
        lines = [
            "Diagnostics detected syntax/type issues in your edited file:",
            *problems,
            "Please fix these syntax/type errors in your next action.",
        ]
        return "\n".join(lines)
