"""
Sandbox Tiers & Scoped Path Grants (WS2.2).

Implements Tier 0 (Read-only), Tier 1 (Workspace - Default),
Tier 2 (Container), and Tier 3 (Host with per-action TTL grants).
"""

from __future__ import annotations

import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Literal, Optional, Set

from src.errors import JUL_POL_PATH_DENIED, PolicyViolationError
from src.security.workspace_sandbox import BLOCKED_PATTERNS

_BLOCKED_LOWER = {p.lower() for p in BLOCKED_PATTERNS}


def _is_blocked_name(segment: str) -> bool:
    if os.name == "nt" or sys.platform == "darwin":
        return segment.lower() in _BLOCKED_LOWER
    return segment in BLOCKED_PATTERNS


def _is_subpath(target: str, root: str) -> bool:
    try:
        nt = os.path.normcase(os.path.normpath(target))
        nr = os.path.normcase(os.path.normpath(root))
        return os.path.commonpath([nt, nr]) == nr
    except ValueError:
        return False

logger = logging.getLogger(__name__)


@dataclass
class ScopedPathGrant:
    """Time-boxed, single-use or TTL-bounded scoped path permission."""
    path: str
    mode: Literal["read", "write"]
    expires_at: float
    once: bool = True
    used: bool = False


class SandboxTierManager:
    """Manages execution isolation tiers and ephemeral path grants."""

    def __init__(self, workspace: str, tier: Literal[0, 1, 2, 3] = 1) -> None:
        self.workspace = str(Path(workspace).resolve())
        self.tier = tier
        self._path_grants: Dict[str, ScopedPathGrant] = {}

    def set_tier(self, tier: Literal[0, 1, 2, 3]) -> None:
        self.tier = tier

    def grant_path_access(
        self,
        path: str,
        mode: Literal["read", "write"] = "read",
        ttl_seconds: float = 60.0,
        once: bool = True,
    ) -> None:
        """
        Grant time-boxed access to a path outside the workspace.
        Canonicalizes realpath and checks for symlink escapes and hard-denied files.
        """
        if not path or not str(path).strip():
            raise PolicyViolationError("Empty path provided for scoped access grant.")

        resolved = os.path.realpath(os.path.expanduser(str(path).strip()))
        resolved_p = Path(resolved)

        if _is_blocked_name(resolved_p.name) or any(_is_blocked_name(part) for part in resolved_p.parts):
            raise PolicyViolationError(f"Cannot grant scoped access to hard-denied sensitive path '{path}'")

        grant = ScopedPathGrant(
            path=resolved,
            mode=mode,
            expires_at=time.monotonic() + ttl_seconds,
            once=once,
        )
        self._path_grants[os.path.normcase(resolved)] = grant
        logger.info(f"Granted scoped {mode} access to '{resolved}' for {ttl_seconds}s (once={once})")

    def check_path_access(self, target_path: str, mode: Literal["read", "write"] = "read") -> bool:
        """
        Validate path access against tier restrictions, TOCTOU, and ephemeral grants.
        """
        if self.tier == 0:
            # Tier 0 is strictly read-only
            if mode == "write":
                return False

        # Canonicalize realpath
        try:
            expanded = os.path.expanduser(str(target_path).strip())
            if not os.path.isabs(expanded):
                target = str((Path(self.workspace) / expanded).resolve())
            else:
                target = str(Path(expanded).resolve())
            real_target = os.path.realpath(target)
            real_ws = os.path.realpath(self.workspace)
        except Exception:
            return False  # Fail-closed

        # If inside workspace, allowed in Tier 1, 2, 3
        if _is_subpath(real_target, real_ws):
            # Check for git hooks write block (normalizes \ on Windows and casing)
            if mode == "write" and ".git/hooks" in real_target.replace("\\", "/").lower():
                return False
            return True

        # If outside workspace:
        # Check active ephemeral grants
        now = time.monotonic()
        for grant_key, grant in list(self._path_grants.items()):
            if now > grant.expires_at or (grant.once and grant.used):
                del self._path_grants[grant_key]
                continue

            if _is_subpath(real_target, grant.path):
                if mode == "write" and grant.mode == "read":
                    continue
                target_p = Path(real_target)
                if _is_blocked_name(target_p.name) or any(_is_blocked_name(part) for part in target_p.parts):
                    return False
                if grant.once:
                    grant.used = True
                return True

        # Tier 3 (Host) allows reads outside workspace, but writes outside require explicit grant
        if self.tier == 3 and mode == "read":
            return True

        return False

    def has_active_grant(self, target_path: str, mode: Literal["read", "write"] = "read") -> bool:
        """Check whether target_path currently has a valid non-expired grant without consuming once-flags."""
        try:
            expanded = os.path.expanduser(str(target_path).strip())
            if not os.path.isabs(expanded):
                target = str((Path(self.workspace) / expanded).resolve())
            else:
                target = str(Path(expanded).resolve())
            real_target = os.path.realpath(target)
        except Exception:
            return False

        now = time.monotonic()
        for grant_key, grant in list(self._path_grants.items()):
            if now > grant.expires_at or (grant.once and grant.used):
                del self._path_grants[grant_key]
                continue
            if _is_subpath(real_target, grant.path):
                if mode == "write" and grant.mode == "read":
                    continue
                target_p = Path(real_target)
                if _is_blocked_name(target_p.name) or any(_is_blocked_name(part) for part in target_p.parts):
                    return False
                return True
        return False

