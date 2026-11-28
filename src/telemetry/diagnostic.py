"""
Real-time diagnostic logger for the Julius agent loop.

Writes a per-session JSONL file to ~/.julius/logs/ incrementally so that
even if the agent hangs mid-LLM-call or mid-action, the log captures
everything up to the point of failure.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any


def _log_dir() -> str:
    lower = os.path.expanduser("~/.julius/logs")
    upper = os.path.expanduser("~/.Julius/logs")
    if os.path.exists(upper):
        return upper
    return lower


class DiagnosticLogger:
    """Append-only JSONL logger flushed after every write."""

    def __init__(self, session_id: str | None = None, task: str = "") -> None:
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self._task = task
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_dir = _log_dir()
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        self.path = os.path.join(log_dir, f"diag_{ts}_{self.session_id}.jsonl")
        self._fh = open(self.path, "a", encoding="utf-8")
        self._start = time.monotonic()

    def _write(self, entry: dict[str, Any]) -> None:
        entry["_ts"] = datetime.now().isoformat()
        entry["_elapsed_s"] = round(time.monotonic() - self._start, 3)
        entry["session_id"] = self.session_id
        try:
            self._fh.write(json.dumps(entry, default=str, ensure_ascii=False) + "\n")
            self._fh.flush()
        except Exception:
            pass

    # ── session lifecycle ──────────────────────────────────────────

    def session_start(self, provider: str, config: dict[str, Any] | None = None) -> None:
        self._write({
            "event": "session_start",
            "task": self._task,
            "provider": provider,
            "config": config or {},
        })

    def session_end(self, stop_reason: str, summary: str, total_steps: int, elapsed_s: float) -> None:
        self._write({
            "event": "session_end",
            "stop_reason": stop_reason,
            "summary": summary[:500],
            "total_steps": total_steps,
            "elapsed_s": round(elapsed_s, 2),
        })
        self.close()

    # ── step lifecycle ─────────────────────────────────────────────

    def step_start(self, step: int, max_steps: int | None = None) -> None:
        self._write({
            "event": "step_start",
            "step": step,
            "max_steps": max_steps,
        })

    def step_end(self, step: int, action: str, success: bool, duration_ms: int) -> None:
        self._write({
            "event": "step_end",
            "step": step,
            "action": action,
            "success": success,
            "duration_ms": duration_ms,
        })

    # ── LLM call ───────────────────────────────────────────────────

    def llm_request(self, step: int, prompt_len: int, has_image: bool = False) -> None:
        self._write({
            "event": "llm_request",
            "step": step,
            "prompt_chars": prompt_len,
            "has_image": has_image,
        })

    def llm_response(self, step: int, response_len: int, error: str | None = None, duration_ms: int = 0) -> None:
        self._write({
            "event": "llm_response",
            "step": step,
            "response_chars": response_len,
            "error": error,
            "duration_ms": duration_ms,
        })

    # ── action execution ───────────────────────────────────────────

    def action_exec(self, step: int, action: str, args_summary: str) -> None:
        self._write({
            "event": "action_exec",
            "step": step,
            "action": action,
            "args": args_summary[:300],
        })

    def action_result(self, step: int, action: str, success: bool, output_preview: str, duration_ms: int) -> None:
        self._write({
            "event": "action_result",
            "step": step,
            "action": action,
            "success": success,
            "output": output_preview[:300],
            "duration_ms": duration_ms,
        })

    # ── parse / validation failures ────────────────────────────────

    def parse_fail(self, step: int, reason: str, raw_preview: str) -> None:
        self._write({
            "event": "parse_fail",
            "step": step,
            "reason": reason,
            "raw_preview": raw_preview[:500],
        })

    # ── errors ─────────────────────────────────────────────────────

    def error(self, message: str, context: str = "") -> None:
        self._write({
            "event": "error",
            "message": str(message)[:500],
            "context": context[:300],
        })

    # ── cleanup ────────────────────────────────────────────────────

    def close(self) -> None:
        try:
            self._fh.close()
        except Exception:
            pass
