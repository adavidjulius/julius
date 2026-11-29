"""
Reactive state and session tracking store for Julius TUI.
"""

from __future__ import annotations

import time
from pathlib import Path
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional, Tuple

from src.constants.defaults import DEFAULT_MAX_CONTEXT_TOKENS, DEFAULT_SETTINGS_MAX_STEPS


@dataclass
class ToolExecutionRecord:
    """Record of a tool execution in the current turn."""
    tool_name: str
    summary: str
    duration_s: float = 0.0
    success: bool = True
    command: str = ""
    args: Dict[str, Any] = field(default_factory=dict)
    output: str = ""
    file_change: Optional[Dict[str, Any]] = None


@dataclass
class FileUndoRecord:
    """Snapshot of a file before it was modified in the session."""
    path: str
    pre_edit_content: Optional[str]  # None if file was newly created
    existed_before: bool


@dataclass
class SessionState:
    """Central store tracking session telemetry and UI states."""
    active_model: str = "deepseek"
    theme_name: str = "auto"
    token_count: int = 0
    context_tokens: int = 0
    max_context_tokens: int = DEFAULT_MAX_CONTEXT_TOKENS
    turn_output_tokens: int = 0
    usage_is_estimated: bool = False
    start_time: float = field(default_factory=time.time)
    current_step: int = 1
    max_steps: int = DEFAULT_SETTINGS_MAX_STEPS
    is_working: bool = False
    status_message: str = ""

    # Modified files tracking for ledger and undo
    modified_files: List[str] = field(default_factory=list)
    undo_stack: List[FileUndoRecord] = field(default_factory=list)
    session_manager: Optional[Any] = None
    session_id: str = ""

    # Tool activity for the active turn
    current_turn_tools: List[ToolExecutionRecord] = field(default_factory=list)

    # Full conversation history: list of (role, text)
    history: List[Tuple[str, str]] = field(default_factory=list)

    # Last assistant answer for quick clipboard copy
    last_assistant_answer: str = ""

    def reset_turn(self) -> None:
        """Reset state before a new assistant turn begins."""
        self.current_turn_tools.clear()
        self.is_working = True
        self.status_message = "Thinking"

    def record_tool(
        self,
        tool_name: str,
        summary: str,
        duration_s: float = 0.0,
        success: bool = True,
        command: str = "",
        args: Optional[Dict[str, Any]] = None,
        output: str = "",
        file_change: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Record an executed tool action."""
        self.current_turn_tools.append(ToolExecutionRecord(
            tool_name=tool_name,
            summary=summary,
            duration_s=duration_s,
            success=success,
            command=command,
            args=args or {},
            output=output,
            file_change=file_change,
        ))

    def record_file_modification(self, file_path: str) -> None:
        """Track modified file path and capture pre-edit snapshot for undo rollback."""
        if not file_path:
            return
        if file_path not in self.modified_files:
            self.modified_files.append(file_path)
            pre_content: Optional[str] = None
            existed = False
            try:
                p = Path(file_path)
                if p.exists() and p.is_file():
                    existed = True
                    raw_bytes = p.read_bytes()
                    if len(raw_bytes) <= 128 * 1024:
                        pre_content = raw_bytes.decode("utf-8", errors="replace")
                    if self.session_manager is not None and self.session_id:
                        self.session_manager.record_file_snapshot(
                            self.session_id,
                            file_path,
                            existed_before=True,
                            pre_edit_content=raw_bytes.decode("utf-8", errors="replace"),
                            operation="edit",
                        )
                    self.undo_stack.append(FileUndoRecord(path=file_path, pre_edit_content=pre_content, existed_before=True))
                else:
                    if self.session_manager is not None and self.session_id:
                        self.session_manager.record_file_snapshot(
                            self.session_id,
                            file_path,
                            existed_before=False,
                            pre_edit_content=None,
                            operation="create",
                        )
                    self.undo_stack.append(FileUndoRecord(path=file_path, pre_edit_content=None, existed_before=False))
            except Exception:
                self.undo_stack.append(FileUndoRecord(path=file_path, pre_edit_content=None, existed_before=existed))

    def rollback_last_modification(self) -> Optional[Tuple[str, str]]:
        """Rollback the last file mutation.
        
        Restores original pre-edit content (or delegated Ledger snapshot) or removes newly created files.
        Returns (file_path, description) or None if undo stack is empty.
        """
        if self.session_manager is not None and self.session_id:
            res = self.session_manager.rollback_last_snapshot(self.session_id)
            if res is not None:
                target_path, desc = res
                if target_path in self.modified_files:
                    self.modified_files.remove(target_path)
                for idx in range(len(self.undo_stack) - 1, -1, -1):
                    if self.undo_stack[idx].path == target_path:
                        self.undo_stack.pop(idx)
                        break
                return res

        if not self.undo_stack:
            return None
        rec = self.undo_stack.pop()
        if rec.path in self.modified_files:
            self.modified_files.remove(rec.path)

        p = Path(rec.path)
        if rec.existed_before:
            if rec.pre_edit_content is not None:
                try:
                    p.write_text(rec.pre_edit_content, encoding="utf-8")
                    return (rec.path, "restored original content")
                except Exception as e:
                    return (rec.path, f"error restoring: {e}")
            else:
                return (rec.path, "ledger entry removed")
        else:
            try:
                if p.exists():
                    p.unlink()
                return (rec.path, "removed newly created file")
            except Exception as e:
                return (rec.path, f"error deleting: {e}")

    def finish_turn(self, final_answer: str) -> None:
        """Finalize assistant turn."""
        self.is_working = False
        self.status_message = ""
        if final_answer:
            self.last_assistant_answer = final_answer
            self.history.append(("assistant", final_answer))
