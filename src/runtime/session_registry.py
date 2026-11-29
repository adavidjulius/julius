"""Thread-safe, per-session state registry for multi-user HTTP/WebSocket transports.

Replaces module-level ``SESSIONS`` and ``ACTIVE_SETTINGS`` globals so multiple
concurrent users or workspaces never share mutable settings, camera frames,
voice buffers, or agent instances.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable

logger = logging.getLogger(__name__)


SENSITIVE_KEY_SUFFIXES = ("_api_key", "_access_token", "_refresh_token", "_secret")
SENSITIVE_EXACT_KEYS = frozenset(
    {
        "nvidia_api_key",
        "ollama_api_key",
        "anthropic_api_key",
        "openai_api_key",
        "gemini_api_key",
        "groq_api_key",
        "serper_api_key",
        "tavily_api_key",
    }
)
MASKED_SECRET_PLACEHOLDER = "********"
MASKED_SECRET_SENTINELS = frozenset({"********", "••••••••", "***", "••••"})


def is_sensitive_setting_key(key: str) -> bool:
    """Return True if *key* stores an API credential or OAuth token."""
    lowered = str(key or "").strip().lower()
    if not lowered:
        return False
    if lowered in SENSITIVE_EXACT_KEYS:
        return True
    return lowered.endswith(SENSITIVE_KEY_SUFFIXES)


def mask_settings_dict(settings: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy of *settings* with non-empty secrets masked."""
    masked: dict[str, Any] = {}
    for key, value in settings.items():
        if is_sensitive_setting_key(key) and value not in (None, ""):
            masked[key] = MASKED_SECRET_PLACEHOLDER
        else:
            masked[key] = value
    return masked


def is_masked_placeholder(value: Any) -> bool:
    """Return True if *value* is a redaction sentinel sent back by clients."""
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    if not stripped:
        return False
    if stripped in MASKED_SECRET_SENTINELS:
        return True
    return len(stripped) >= 3 and set(stripped) <= {"*", "•"}


@dataclass
class WebSessionRecord:
    """Isolated runtime state bound to a single authenticated session token."""

    session_token: str
    user_id: str
    username: str
    email: str = ""
    role: str = "operator"
    workspace: str = ""
    settings: dict[str, Any] = field(default_factory=dict)
    llm_clients: dict[str, Any] = field(default_factory=dict)
    active_task: asyncio.Task[Any] | None = None
    active_tts_task: asyncio.Task[Any] | None = None
    camera_frame: str | None = None
    voice_buffer: bytearray = field(default_factory=bytearray)
    agent: Any = None
    controller: Any = None
    permission_gate: Any = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_active_at: float = field(default_factory=time.monotonic)

    def touch(self) -> None:
        self.last_active_at = time.monotonic()

    def to_session_dict(self) -> dict[str, Any]:
        """Return the dict shape expected by existing handlers and tests."""
        return {
            "user_id": self.user_id,
            "username": self.username,
            "email": self.email,
            "role": self.role,
            "workspace": self.workspace,
            "session_token": self.session_token,
            "settings": self.settings,
        }


class SessionRegistry:
    """App-scoped registry managing isolated per-session state, locks, and lifecycle cleanup."""

    def __init__(
        self,
        settings_loader: Callable[[str], dict[str, Any]] | None = None,
        idle_ttl_seconds: float | None = None,
    ) -> None:
        self._records: dict[str, WebSessionRecord] = {}
        self._settings_loader = settings_loader
        env_ttl = os.getenv("JULIUS_SESSION_IDLE_TTL_S", "").strip()
        default_ttl = float(env_ttl) if env_ttl else 1800.0
        self.idle_ttl_seconds: float = float(idle_ttl_seconds) if idle_ttl_seconds is not None else default_ttl

    def get(self, session_token: str) -> WebSessionRecord | None:
        if not session_token:
            return None
        record = self._records.get(session_token)
        if record is not None:
            record.touch()
        return record

    def touch(self, session_token: str) -> None:
        record = self._records.get(session_token)
        if record is not None:
            record.touch()

    def attach_controller(self, session_token: str, controller: Any) -> None:
        record = self._records.get(session_token)
        if record is not None:
            record.controller = controller
            record.touch()

    def create_or_update(
        self,
        *,
        session_token: str,
        user_id: str,
        username: str,
        email: str = "",
        role: str = "operator",
        workspace: str = "",
        settings: dict[str, Any] | None = None,
    ) -> WebSessionRecord:
        existing = self._records.get(session_token)
        if existing is not None:
            existing.user_id = user_id
            existing.username = username
            existing.email = email
            existing.role = role
            if workspace:
                existing.workspace = workspace
            if settings is not None:
                existing.settings = dict(settings)
            elif not existing.settings and self._settings_loader and existing.workspace:
                existing.settings = self._settings_loader(existing.workspace)
            existing.touch()
            return existing

        resolved_settings = (
            dict(settings)
            if settings is not None
            else (self._settings_loader(workspace) if (self._settings_loader and workspace) else {})
        )
        record = WebSessionRecord(
            session_token=session_token,
            user_id=user_id,
            username=username,
            email=email,
            role=role,
            workspace=workspace,
            settings=resolved_settings,
        )
        self._records[session_token] = record
        return record

    def remove(self, session_token: str) -> WebSessionRecord | None:
        return self._records.pop(session_token, None)

    def list_sessions(self) -> list[WebSessionRecord]:
        return list(self._records.values())

    def get_settings(self, session_token: str | None, fallback_workspace: str = "") -> dict[str, Any]:
        if session_token:
            record = self._records.get(session_token)
            if record is not None:
                record.touch()
                if not record.settings and self._settings_loader and record.workspace:
                    record.settings = self._settings_loader(record.workspace)
                return record.settings
        if self._settings_loader and fallback_workspace:
            return self._settings_loader(fallback_workspace)
        return {}

    async def close_record(self, record: WebSessionRecord) -> None:
        """Cancel active tasks and close controller, agent, and LLM clients for a session record."""
        for task in (record.active_task, record.active_tts_task):
            if task and not task.done():
                task.cancel()
        record.active_task = None
        record.active_tts_task = None

        ctrl = record.controller
        record.controller = None
        if ctrl is not None:
            close_fn = getattr(ctrl, "close", None) or getattr(ctrl, "shutdown", None)
            if callable(close_fn):
                try:
                    res = close_fn()
                    if inspect.isawaitable(res):
                        await res
                except Exception as exc:
                    logger.debug("Error closing controller for session %s: %s", record.session_token[:8], exc)

        agent = record.agent
        record.agent = None
        if agent is not None and ctrl is None:
            close_fn = getattr(agent, "close", None)
            if callable(close_fn):
                try:
                    res = close_fn()
                    if inspect.isawaitable(res):
                        await res
                except Exception as exc:
                    logger.debug("Error closing agent for session %s: %s", record.session_token[:8], exc)

        for prov, client in list(record.llm_clients.items()):
            close_fn = getattr(client, "close", None)
            if callable(close_fn):
                try:
                    res = close_fn()
                    if inspect.isawaitable(res):
                        await res
                except Exception as exc:
                    logger.debug("Error closing client %s: %s", prov, exc)
        record.llm_clients.clear()

    async def evict_idle_sessions(self, ttl_seconds: float | None = None) -> int:
        """Close and remove sessions idle longer than *ttl_seconds*."""
        ttl = self.idle_ttl_seconds if ttl_seconds is None else float(ttl_seconds)
        if ttl <= 0:
            return 0
        now = time.monotonic()
        stale_tokens: list[str] = []
        for token, record in list(self._records.items()):
            active = record.active_task
            if active is not None and not active.done():
                continue
            ctrl_task = getattr(record.controller, "_current_task", None) if record.controller else None
            if ctrl_task is not None and not ctrl_task.done():
                continue
            if (now - record.last_active_at) >= ttl:
                stale_tokens.append(token)

        evicted = 0
        for token in stale_tokens:
            record = self._records.pop(token, None)
            if record is not None:
                await self.close_record(record)
                evicted += 1
        return evicted

    async def close_all(self) -> None:
        """Close all tracked session records cleanly (called on server shutdown)."""
        records = list(self._records.values())
        self._records.clear()
        for record in records:
            await self.close_record(record)
