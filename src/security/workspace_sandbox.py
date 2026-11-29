"""
Centralized Workspace Filesystem Sandbox.

Enforces strict path isolation per user and workspace:
- Resolves all paths relative to user's assigned workspace root.
- Rejects path traversal (../, ..\\).
- Canonicalizes paths using realpath and validates commonpath boundary.
- Resolves symlinks to verify target is strictly within the workspace.
- For non-existent target files (new writes), verifies all existing parent ancestors.
- Blocks access to server secrets, application code, databases, credentials,
  and other users' directories.
- Role-aware: admin has repository access; normal users are strictly contained.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any
import logging

logger = logging.getLogger(__name__)

from .path_guard import (
    BLOCKED_PATTERNS,
    PathGuard,
    is_blocked_segment as _is_blocked_segment,
    is_subpath as _pg_is_subpath,
)


class WorkspaceSandbox:
    """
    Validates and resolves filesystem paths for a specific workspace and role.
    Delegates path containment to unified PathGuard.
    """

    def __init__(self, workspace_root: str, role: str = "user") -> None:
        self._guard = PathGuard(workspace_root=workspace_root, role=role, host_access_allowed=False)
        self.workspace_root = self._guard.workspace_root
        self._host_access_allowed: bool = False
        self._scoped_grants: dict[str, dict[str, Any]] = self._guard._scoped_grants

    @property
    def role(self) -> str:
        return self._guard.role

    @role.setter
    def role(self, value: str) -> None:
        self._guard.role = (value or "user").lower().strip()

    def is_admin(self) -> bool:
        return self._guard.is_admin()

    def is_developer(self) -> bool:
        return self._guard.is_developer()

    def grant_path_access(
        self,
        path: str,
        mode: str = "read",
        ttl_seconds: float = 60.0,
        once: bool = False,
    ) -> None:
        """
        Grant scoped, time-boxed path access outside the workspace (T1.3).
        Enforces realpath canonicalization and hard-deny list validation.
        """
        resolved = self._guard.grant_path_access(path, mode=mode, ttl_seconds=ttl_seconds, once=once)
        logger.info(f"Granted scoped {mode} access to '{resolved}' for {ttl_seconds}s (once={once})")

    def grant_host_access(self, allowed: bool = True) -> None:
        """Global un-sandboxed access is deprecated in favor of scoped grants."""
        logger.debug("Global grant_host_access is deprecated under Phase 2 security policy.")
        self._host_access_allowed = False
        self._guard.grant_host_access(False)

    def resolve_safe_path(self, requested_path: str, allow_create_parent: bool = True) -> str:
        """
        Validate and resolve requested_path safely within self.workspace_root.

        Raises:
            PermissionError: If path attempts to escape the sandbox or access forbidden files.
            ValueError: If path is malformed or invalid.
        """
        return self._guard.resolve_safe_path(
            requested_path,
            mode="read",
            allow_create_parent=allow_create_parent,
            block_sensitive=True,
            normalize_unicode_spaces=False,
        )

    @staticmethod
    def _is_subpath(target: str, root: str) -> bool:
        """Return True if target is strictly within or equal to root."""
        return _pg_is_subpath(target, root)

    def is_path_safe(self, requested_path: str) -> bool:
        """Return True if requested_path is within sandbox, False otherwise."""
        try:
            self.resolve_safe_path(requested_path)
            return True
        except (PermissionError, ValueError):
            return False
