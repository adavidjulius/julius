from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

from src.memory.session_manager import SessionManager


@dataclass(frozen=True)
class StoredSession:
    session_id: str
    messages: tuple[str, ...]
    input_tokens: int
    output_tokens: int


DEFAULT_SESSION_DIR = Path('.port_sessions')


def save_session(session: StoredSession, directory: Path | None = None) -> Path:
    target_dir = directory or DEFAULT_SESSION_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f'{session.session_id}.json'
    path.write_text(json.dumps(asdict(session), indent=2))

    # Mirror into unified SQLite SessionManager unless running in isolated scratch dir
    try:
        mgr = SessionManager(workspace=str(target_dir.parent if target_dir.name == ".port_sessions" else Path.cwd()))
        mgr.create_or_load_session(
            session.session_id,
            surface="port",
            metadata={"input_tokens": session.input_tokens, "output_tokens": session.output_tokens},
        )
        mgr.clear_session(session.session_id)
        for msg in session.messages:
            mgr.append_message(session.session_id, "assistant", str(msg))
    except Exception:
        pass
    return path


def load_session(session_id: str, directory: Path | None = None) -> StoredSession:
    target_dir = directory or DEFAULT_SESSION_DIR
    json_path = target_dir / f'{session_id}.json'
    if json_path.exists():
        data = json.loads(json_path.read_text())
        return StoredSession(
            session_id=data['session_id'],
            messages=tuple(data['messages']),
            input_tokens=data['input_tokens'],
            output_tokens=data['output_tokens'],
        )
    mgr = SessionManager(workspace=str(target_dir.parent if target_dir.name == ".port_sessions" else Path.cwd()))
    rec = mgr.get_session(session_id)
    if rec is None:
        raise FileNotFoundError(f"Session '{session_id}' not found in {json_path} or SQLite")
    msgs = tuple(m["content"] for m in mgr.get_messages(session_id))
    return StoredSession(
        session_id=session_id,
        messages=msgs,
        input_tokens=int(rec.metadata.get("input_tokens", 0)),
        output_tokens=int(rec.metadata.get("output_tokens", 0)),
    )
