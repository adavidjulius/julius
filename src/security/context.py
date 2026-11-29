"""
Immutable/explicit per-session SecurityContext for Julius entry points.

Separates local CLI developer privileges from authenticated multi-user Web UI
sessions and enforces explicit capability rules (e.g. accept_mode_allowed).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

SecurityRole = Literal["viewer", "user", "developer", "admin", "super_admin", "owner"]


def _normalize_role(role: str | None) -> str:
    cleaned = str(role or "user").strip().lower()
    if cleaned in ("viewer", "user", "developer", "admin", "super_admin", "owner", "power_user"):
        return cleaned
    return "user"


def _normalize_mode(mode: str | None) -> str:
    cleaned = str(mode or "auto").strip().lower()
    if cleaned in ("normal", "act"):
        return "auto"
    if cleaned in ("build", "auto", "edit", "plan", "manual", "supervised", "accept", "bypass"):
        return cleaned
    return "auto"


@dataclass(frozen=True)
class SecurityContext:
    """Explicit per-session security and authorization context."""

    actor_id: str
    role: str
    mode: str
    workspace_root: Path
    accept_mode_allowed: bool = False
    host_access_allowed: bool = False
    data_residency: Literal["any", "local_only"] | str = "any"
    session_id: str | None = None

    @classmethod
    def for_local_cli(
        cls,
        workspace_root: str | Path,
        *,
        accept_mode_allowed: bool = False,
        mode: str = "auto",
        data_residency: str = "any",
        session_id: str | None = None,
    ) -> SecurityContext:
        """Build SecurityContext for local CLI / TUI execution."""
        ws = Path(os.path.abspath(str(workspace_root))).resolve()
        norm_mode = _normalize_mode(mode)
        if norm_mode in ("accept", "bypass") and not accept_mode_allowed:
            norm_mode = "auto"
        role = _normalize_role(os.getenv("JULIUS_ROLE", "developer"))
        host_allowed = bool(accept_mode_allowed and norm_mode in ("accept", "bypass"))
        return cls(
            actor_id="local",
            role=role,
            mode=norm_mode,
            workspace_root=ws,
            accept_mode_allowed=bool(accept_mode_allowed),
            host_access_allowed=host_allowed,
            data_residency=data_residency or "any",
            session_id=session_id,
        )

    @classmethod
    def for_web_session(
        cls,
        *,
        user_id: str | int,
        role: str,
        workspace_root: str | Path,
        session_id: str,
        mode: str = "supervised",
        accept_mode_allowed: bool = False,
        data_residency: str = "any",
    ) -> SecurityContext:
        """Build SecurityContext strictly from authenticated Web UI user/role records."""
        ws = Path(os.path.abspath(str(workspace_root))).resolve()
        norm_role = _normalize_role(role)
        # Non-admins can never hold accept_mode_allowed on web sessions
        allow_accept = bool(accept_mode_allowed and norm_role in ("admin", "super_admin", "owner"))
        norm_mode = _normalize_mode(mode)
        if norm_mode in ("accept", "bypass") and not allow_accept:
            norm_mode = "auto"
        return cls(
            actor_id=f"user_{user_id}",
            role=norm_role,
            mode=norm_mode,
            workspace_root=ws,
            accept_mode_allowed=allow_accept,
            host_access_allowed=bool(allow_accept and norm_mode in ("accept", "bypass")),
            data_residency=data_residency or "any",
            session_id=session_id,
        )

    def can_set_mode(self, target_mode: str) -> bool:
        """Return True if this session is authorized to enter target_mode."""
        norm = _normalize_mode(target_mode)
        if norm in ("accept", "bypass"):
            return self.accept_mode_allowed
        return True

    def with_mode(self, target_mode: str) -> SecurityContext:
        """Return a new SecurityContext transitioned to target_mode if authorized."""
        norm = _normalize_mode(target_mode)
        if norm in ("accept", "bypass") and not self.accept_mode_allowed:
            norm = "auto"
        return replace(
            self,
            mode=norm,
            host_access_allowed=bool(self.accept_mode_allowed and norm in ("accept", "bypass")),
        )
