"""Unified SQLite session & conversation manager shared across CLI, TUI, and Web UI."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.memory.storage import MemoryStorage


@dataclass
class SessionRecord:
    session_id: str
    surface: str = "cli"
    workspace: str = ""
    active_model: str = ""
    mode: str = "auto"
    created_at: float = 0.0
    updated_at: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)


class SessionManager:
    """Single source of truth for conversation sessions, model choice, and undo snapshots."""

    def __init__(self, workspace: str | Path = ".", storage: Optional[MemoryStorage] = None) -> None:
        self.workspace = str(Path(workspace or ".").resolve())
        self.storage = storage or MemoryStorage(self.workspace)

    def create_or_load_session(
        self,
        session_id: Optional[str] = None,
        *,
        surface: str = "cli",
        active_model: str = "",
        mode: str = "auto",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> SessionRecord:
        sid = (session_id or "").strip() or f"sess_{uuid.uuid4().hex[:12]}"
        self.storage.upsert_session(
            sid,
            surface=surface,
            workspace=self.workspace,
            active_model=active_model,
            mode=mode,
            metadata=metadata,
        )
        row = self.storage.get_session_record(sid) or {}
        return SessionRecord(
            session_id=sid,
            surface=str(row.get("surface", surface)),
            workspace=str(row.get("workspace", self.workspace)),
            active_model=str(row.get("active_model", active_model)),
            mode=str(row.get("mode", mode)),
            created_at=float(row.get("created_at", 0.0) or 0.0),
            updated_at=float(row.get("updated_at", 0.0) or 0.0),
            metadata=dict(row.get("metadata") or {}),
        )

    def get_session(self, session_id: str) -> Optional[SessionRecord]:
        row = self.storage.get_session_record(session_id)
        if not row:
            return None
        return SessionRecord(**row)

    def get_latest_session(self, surface: Optional[str] = None) -> Optional[SessionRecord]:
        rows = self.storage.list_sessions_records(limit=1, surface=surface)
        if not rows:
            return None
        return SessionRecord(**rows[0])

    def list_sessions(self, limit: int = 20, surface: Optional[str] = None) -> List[SessionRecord]:
        return [SessionRecord(**r) for r in self.storage.list_sessions_records(limit=limit, surface=surface)]

    def update_session_model(self, session_id: str, model_id: str, *, surface: str = "") -> None:
        self.storage.upsert_session(
            session_id,
            surface=surface or "",
            workspace=self.workspace,
            active_model=model_id,
        )

    def get_session_model(self, session_id: str) -> str:
        row = self.storage.get_session_record(session_id)
        return str((row or {}).get("active_model", "") or "")

    def append_message(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        stop_reason: str = "",
        tools_summary: str = "",
        tokens: int = 0,
    ) -> int:
        return self.storage.append_session_message(
            session_id,
            role,
            content,
            stop_reason=stop_reason,
            tools_summary=tools_summary,
            tokens=tokens,
        )

    def append_turn_pair(
        self,
        session_id: str,
        *,
        user_prompt: str,
        assistant_response: str,
        tools_summary: str = "",
        stop_reason: str = "converse",
        tokens: int = 0,
    ) -> None:
        if user_prompt:
            self.append_message(session_id, "user", user_prompt)
        if assistant_response or tools_summary or stop_reason:
            self.append_message(
                session_id,
                "assistant",
                assistant_response,
                stop_reason=stop_reason,
                tools_summary=tools_summary,
                tokens=tokens,
            )

    def get_messages(self, session_id: str, limit: int = 100) -> List[Dict[str, Any]]:
        return self.storage.get_session_messages(session_id, limit=limit)

    def get_formatted_turns(self, session_id: str, limit: int = 20) -> List[Dict[str, Any]]:
        raw = self.storage.get_session_messages(session_id, limit=max(1, limit * 2))
        turns: List[Dict[str, Any]] = []
        pending_user = ""
        for item in raw:
            role = item.get("role", "")
            content = item.get("content", "")
            if role == "user":
                if pending_user:
                    turns.append(
                        {
                            "user_prompt": pending_user,
                            "assistant_response": "",
                            "tools_summary": "",
                            "stop_reason": "",
                        }
                    )
                pending_user = content
            elif role == "assistant":
                turns.append(
                    {
                        "user_prompt": pending_user,
                        "assistant_response": content,
                        "tools_summary": item.get("tools_summary", ""),
                        "stop_reason": item.get("stop_reason", "converse"),
                    }
                )
                pending_user = ""
        if pending_user:
            turns.append(
                {
                    "user_prompt": pending_user,
                    "assistant_response": "",
                    "tools_summary": "",
                    "stop_reason": "",
                }
            )
        return turns[-limit:]

    def clear_session(self, session_id: str) -> None:
        self.storage.clear_session_messages(session_id)

    def record_file_snapshot(
        self,
        session_id: str,
        file_path: str,
        *,
        existed_before: bool = True,
        pre_edit_content: Optional[str] = None,
        operation: str = "edit",
    ) -> int:
        return self.storage.record_session_file(
            session_id,
            file_path,
            existed_before=existed_before,
            pre_edit_content=pre_edit_content,
            operation=operation,
        )

    def pop_file_snapshot(self, session_id: str) -> Optional[Dict[str, Any]]:
        return self.storage.pop_session_file(session_id)

    def list_file_snapshots(self, session_id: str) -> List[Dict[str, Any]]:
        return self.storage.list_session_files(session_id)

    def rollback_last_snapshot(self, session_id: str) -> Optional[tuple[str, str]]:
        """Pop and restore the most recent file snapshot (inline <=128 KB or delegated Ledger action)."""
        snap = self.pop_file_snapshot(session_id)
        if not snap:
            return None
        file_path = str(snap.get("file_path") or "")
        existed_before = bool(snap.get("existed_before", True))
        pre_content = snap.get("pre_edit_content")
        ledger_action_id = str(snap.get("ledger_action_id") or "")

        p = Path(file_path)
        if not existed_before:
            try:
                if p.exists():
                    p.unlink()
                return (file_path, "removed newly created file")
            except OSError as exc:
                return (file_path, f"error deleting: {exc}")

        if pre_content is not None:
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(str(pre_content), encoding="utf-8")
                return (file_path, "restored original content")
            except OSError as exc:
                return (file_path, f"error restoring: {exc}")

        if ledger_action_id:
            try:
                from src.ledger import Ledger

                reverted = Ledger(self.workspace).restore_action(ledger_action_id)
                if reverted:
                    return (file_path, "restored original content from ledger")
            except Exception as exc:
                return (file_path, f"error restoring from ledger: {exc}")

        return (file_path, "ledger entry removed")
