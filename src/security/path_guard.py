"""
Centralized Path Containment & Outside-Workspace Guard (`PathGuard`).

Unifies path canonicalization, symlink-escape rejection, ancestor verification
for new writes, strict write allowlists, plan-directory containment, scoped
time-boxed outside-workspace grants, and shell command path extraction.
"""

from __future__ import annotations

import logging
import os
import re
import shlex
import sys
import time
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Iterable, Literal

logger = logging.getLogger(__name__)

# Files and directories completely forbidden to non-admin roles regardless of location
BLOCKED_PATTERNS: set[str] = {
    ".env",
    "julius.db",
    "audit.log",
    "secret.key",
    "credentials.enc",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    "authorized_keys",
    "known_hosts",
    "chrome_profile",
    "browser_profiles",
    "shadow",
    "passwd",
    ".ssh",
    ".bashrc",
    ".zshrc",
}
_BLOCKED_LOWER: set[str] = {p.lower() for p in BLOCKED_PATTERNS}

_HOST_PREFIXES: tuple[str, ...] = (
    "/users", "/home", "/etc", "/system", "/library", "/private/var", "/volumes",
    "/usr", "/bin", "/sbin", "/var", "/opt", "/root",
    "c:\\windows", "c:/windows", "c:\\program files", "c:/program files",
    "c:\\users", "c:/users", "c:\\programdata", "c:/programdata",
)

_SAFE_DEVICE_PATHS_POSIX: frozenset[str] = frozenset({
    "/dev/null", "/dev/zero", "/dev/urandom", "/dev/stdin", "/dev/stdout", "/dev/stderr",
})


def is_blocked_segment(segment: str) -> bool:
    """Return True if a path segment matches a hard-denied secret/system name."""
    if os.name == "nt" or sys.platform == "darwin":
        return segment.lower() in _BLOCKED_LOWER
    return segment in BLOCKED_PATTERNS


def is_subpath(target: str | Path, root: str | Path) -> bool:
    """Return True if canonical target resides inside or equals canonical root."""
    try:
        nt = os.path.normcase(os.path.normpath(str(target)))
        nr = os.path.normcase(os.path.normpath(str(root)))
        return os.path.commonpath([nt, nr]) == nr
    except ValueError:
        return False


def _safe_canonical(path: str | Path) -> str:
    """Resolve canonical absolute path without raising NotImplementedError under mocked os.name='nt'."""
    raw = str(path)
    try:
        return str(Path(os.path.abspath(raw)).resolve())
    except NotImplementedError:
        return os.path.realpath(os.path.abspath(raw))


def _safe_join(root: str | Path, *parts: str) -> str:
    return _safe_canonical(os.path.join(str(root), *parts))


def _split_parts(path: str) -> list[str]:
    p = PureWindowsPath(path) if (os.name == "nt" or "\\" in path) else PurePosixPath(path)
    return list(p.parts)


def _resolve_unicode_space_sibling(target: str | Path) -> str:
    """Fallback for macOS Screenshot filenames using narrow no-break spaces (\\u202f/\\u00a0)."""
    target_str = str(target)
    try:
        t_path = Path(target_str)
    except NotImplementedError:
        return target_str
    if t_path.exists():
        return str(t_path)
    parent = t_path.parent
    if not (parent.exists() and parent.is_dir()):
        return target_str
    norm_target = re.sub(r"[\s\u202f\u00a0]+", " ", t_path.name)
    try:
        for sibling in parent.iterdir():
            if re.sub(r"[\s\u202f\u00a0]+", " ", sibling.name) == norm_target:
                return str(sibling.resolve())
    except OSError:
        pass
    return target_str


class PathGuard:
    """Single source of truth for workspace path containment and scoped outside grants."""

    def __init__(
        self,
        workspace_root: str | Path = ".",
        *,
        strict_write_paths: Iterable[str | Path] | None = None,
        plan_dir: str | Path | None = None,
        host_access_allowed: bool = False,
        role: str = "user",
    ) -> None:
        self.workspace_root: str = _safe_canonical(workspace_root)
        self.role: str = (role or "user").lower().strip()
        self.host_access_allowed: bool = bool(host_access_allowed)
        self.strict_write_paths: list[str] = [
            _safe_canonical(p)
            for p in (strict_write_paths or [])
        ]
        self.plan_dir: str = (
            _safe_canonical(plan_dir)
            if plan_dir is not None
            else _safe_join(self.workspace_root, ".julius", "plans")
        )
        self._scoped_grants: dict[str, dict[str, Any]] = {}

    def is_admin(self) -> bool:
        return self.role in ("admin", "super_admin", "owner")

    def is_developer(self) -> bool:
        return self.role in ("developer", "power_user")

    def update_workspace_root(self, new_root: str | Path) -> None:
        self.workspace_root = _safe_canonical(new_root)
        self.plan_dir = _safe_join(self.workspace_root, ".julius", "plans")

    def grant_host_access(self, allowed: bool = True) -> None:
        self.host_access_allowed = bool(allowed)

    def grant_path_access(
        self,
        path: str,
        mode: Literal["read", "write"] | str = "read",
        ttl_seconds: float = 60.0,
        once: bool = False,
    ) -> str:
        """Grant scoped, time-boxed access to an outside path after hard-deny validation."""
        if not path or not str(path).strip():
            raise ValueError("Empty path provided for scoped access grant")

        resolved = os.path.realpath(os.path.expanduser(str(path).strip()))
        parts = _split_parts(resolved)
        base_name = os.path.basename(resolved)
        if is_blocked_segment(base_name) or any(is_blocked_segment(part) for part in parts):
            raise PermissionError(f"Access Denied: Cannot grant access to hard-denied sensitive path '{path}'")

        grant_key = os.path.normcase(resolved)
        self._scoped_grants[grant_key] = {
            "path": resolved,
            "mode": str(mode).lower().strip() or "read",
            "expires_at": time.monotonic() + float(ttl_seconds),
            "once": bool(once),
            "used": False,
        }
        return resolved

    def _matches_scoped_grant(self, canonical_target: str, mode: str = "read", *, consume_once: bool = True) -> bool:
        now = time.monotonic()
        for grant_key, grant in list(self._scoped_grants.items()):
            if now > grant["expires_at"] or (grant["once"] and grant["used"]):
                del self._scoped_grants[grant_key]
                continue
            if is_subpath(canonical_target, grant["path"]):
                if mode == "write" and grant.get("mode") == "read":
                    continue
                parts = _split_parts(canonical_target)
                base_name = os.path.basename(canonical_target)
                if is_blocked_segment(base_name) or any(is_blocked_segment(part) for part in parts):
                    return False
                if consume_once and grant["once"]:
                    grant["used"] = True
                return True
        return False

    def _matches_strict_write_path(self, canonical_target: str) -> bool:
        return any(is_subpath(canonical_target, extra) for extra in self.strict_write_paths)

    def resolve_safe_path(
        self,
        requested_path: str,
        *,
        mode: Literal["read", "write"] | str = "read",
        allow_create_parent: bool = True,
        block_sensitive: bool = True,
        normalize_unicode_spaces: bool = False,
    ) -> str:
        """
        Resolve and validate requested_path against workspace boundaries, symlinks,
        existing ancestors, strict write paths, and active scoped grants.
        """
        if not requested_path or not str(requested_path).strip():
            raise ValueError("Empty path provided")

        cleaned = str(requested_path).strip()

        if self.is_admin() or self.host_access_allowed:
            expanded = os.path.expanduser(cleaned)
            target = _safe_canonical(expanded) if os.path.isabs(expanded) else _safe_join(self.workspace_root, expanded)
            if normalize_unicode_spaces and mode in ("read", "write"):
                target = _resolve_unicode_space_sibling(target)
            return target

        if "\0" in cleaned or re.search(r"\.{3,}", cleaned):
            raise PermissionError(f"Access Denied: Path '{requested_path}' escapes the workspace blast radius.")

        if os.name == "nt":
            drive, _ = os.path.splitdrive(cleaned)
            if drive and not os.path.isabs(cleaned):
                raise PermissionError(f"Access Denied: Drive-relative path '{requested_path}' is not permitted.")

        if cleaned.startswith("~"):
            cleaned = os.path.expanduser(cleaned)

        basename = os.path.basename(cleaned)
        seg_parts = [p for p in re.split(r"[\\/]+", cleaned) if p]
        if block_sensitive and (is_blocked_segment(basename) or any(is_blocked_segment(part) for part in seg_parts)):
            raise PermissionError(f"Access Denied: Path '{requested_path}' escapes the workspace blast radius.")

        if os.path.isabs(cleaned):
            try:
                candidate = _safe_canonical(cleaned)
            except Exception as exc:
                raise PermissionError("Access denied: Invalid path format.") from exc
        else:
            candidate = os.path.normpath(os.path.join(self.workspace_root, cleaned))

        canonical_workspace = os.path.realpath(self.workspace_root)
        canonical_target = os.path.realpath(candidate)

        inside_workspace = is_subpath(canonical_target, canonical_workspace)
        in_strict_write = (mode == "write") and self._matches_strict_write_path(canonical_target)
        granted = False if (inside_workspace or in_strict_write) else self._matches_scoped_grant(
            canonical_target, mode=mode, consume_once=True
        )

        # For non-existent files, verify the closest existing ancestor cannot escape via symlink
        if not os.path.exists(candidate):
            curr = candidate
            while curr and not os.path.exists(curr) and curr != os.path.dirname(curr):
                curr = os.path.dirname(curr)
            if curr and os.path.exists(curr):
                canonical_parent = os.path.realpath(curr)
                parent_ok = (
                    is_subpath(canonical_parent, canonical_workspace)
                    or (mode == "write" and self._matches_strict_write_path(canonical_parent))
                    or self._matches_scoped_grant(canonical_parent, mode=mode, consume_once=False)
                )
                if not parent_ok:
                    raise PermissionError("Access denied: Target parent escapes the workspace blast radius.")

        if not (inside_workspace or in_strict_write or granted):
            raise PermissionError("Access denied: Path escapes the workspace blast radius.")

        target_parts = _split_parts(canonical_target)
        target_name = os.path.basename(canonical_target)
        if block_sensitive and (
            is_blocked_segment(target_name)
            or any(is_blocked_segment(part) for part in target_parts)
        ):
            raise PermissionError("Access denied: Restricted path segment.")

        if normalize_unicode_spaces and mode in ("read", "write"):
            return _resolve_unicode_space_sibling(canonical_target)

        return canonical_target

    def is_path_allowed(
        self,
        target_path: str,
        *,
        mode: Literal["read", "write"] | str = "read",
        block_sensitive: bool = False,
    ) -> bool:
        """Return True if target_path resides safely within workspace, strict paths, or active grants."""
        try:
            self.resolve_safe_path(
                target_path,
                mode=mode,
                block_sensitive=block_sensitive,
                normalize_unicode_spaces=False,
            )
            return True
        except (PermissionError, ValueError, OSError):
            return False

    def is_outside_workspace(self, raw_path: str) -> bool:
        """Return True when raw_path points outside workspace_root."""
        try:
            cand = str(raw_path or "").strip()
            if not cand:
                return False
            if os.name != "nt" and cand in _SAFE_DEVICE_PATHS_POSIX:
                return False
            if os.name == "nt" and cand.upper() == "NUL":
                return False
            expanded = os.path.expanduser(cand)
            target = os.path.realpath(expanded if os.path.isabs(expanded) else os.path.join(self.workspace_root, expanded))
            ws_real = os.path.realpath(self.workspace_root)
            return not is_subpath(target, ws_real)
        except Exception:
            return True

    def is_safe_plan_path(self, target_path: str | Path) -> bool:
        """Verify that target_path strictly resolves inside <workspace_root>/.julius/plans/."""
        if not target_path or not str(target_path).strip():
            return False
        try:
            ws_str = _safe_canonical(self.workspace_root)
            plan_real = os.path.realpath(_safe_canonical(self.plan_dir))
            raw_str = str(target_path).strip()
            clean_path = raw_str if raw_str.startswith("\\\\") else raw_str.replace("\\", "/")
            expanded = os.path.expanduser(clean_path)
            candidate = expanded if os.path.isabs(expanded) else os.path.join(ws_str, expanded)
            resolved = os.path.realpath(os.path.normpath(candidate))
            return is_subpath(resolved, plan_real)
        except Exception:
            return False

    def extract_bash_outside_targets(self, command: str) -> list[tuple[str, str]]:
        """Extract canonical outside-workspace path targets referenced by a bash command."""
        cmd = str(command or "").strip()
        if not cmd:
            return []
        try:
            parts = shlex.split(cmd, posix=(os.name != "nt"))
        except ValueError:
            parts = cmd.split()

        ws_real = os.path.realpath(self.workspace_root)
        targets: list[tuple[str, str]] = []
        for p in parts:
            clean_p = p.strip(';,"\'&|()<>')
            if not clean_p or not clean_p.startswith(("~", "/")):
                continue
            if os.name != "nt" and clean_p in _SAFE_DEVICE_PATHS_POSIX:
                continue
            try:
                expanded = os.path.expanduser(clean_p)
                resolved = os.path.realpath(expanded if os.path.isabs(expanded) else os.path.join(ws_real, expanded))
                if not is_subpath(resolved, ws_real):
                    targets.append((resolved, "write"))
            except Exception:
                pass
        return targets

    def is_command_outside_workspace(self, command: str) -> bool:
        """Return True if a shell command targets paths or host prefixes outside workspace."""
        cmd = str(command or "").strip()
        if not cmd:
            return False
        cmd_lower = cmd.lower()
        if (
            any(marker in cmd for marker in ("$HOME", "${HOME}", "$(", "`"))
            or any(marker in cmd_lower for marker in ("%userprofile%", "%appdata%", "%localappdata%", "%systemroot%", "$env:"))
        ):
            return True

        try:
            parts = shlex.split(cmd, posix=(os.name != "nt"))
        except ValueError:
            return True

        win_drive_re = re.compile(r"^[A-Za-z]:[/\\]")
        tokens_to_check: list[str] = []
        for p in parts:
            clean_p = p.strip(';,"\'&|()')
            if not clean_p:
                continue
            redir_m = re.match(r"^(?:[0-9]*>>?|<)(.+)$", clean_p)
            if redir_m:
                tokens_to_check.append(redir_m.group(1))
                continue
            if "=" in clean_p and not clean_p.startswith("-"):
                _, rhs = clean_p.split("=", 1)
                if rhs:
                    tokens_to_check.append(rhs.strip("\"'"))
            tokens_to_check.append(clean_p)

        for cand in tokens_to_check:
            if cand in (">", ">>", "<", "2>", "2>>", "|", "&&", "||", ";"):
                continue
            if (
                cand.startswith(("~", "/", ".."))
                or cand.startswith("\\\\")
                or bool(win_drive_re.match(cand))
            ):
                if self.is_outside_workspace(cand):
                    return True

        ws_lower = os.path.realpath(self.workspace_root).lower()
        for prefix in _HOST_PREFIXES:
            if prefix in cmd_lower and not ws_lower.startswith(prefix):
                return True
        return False
