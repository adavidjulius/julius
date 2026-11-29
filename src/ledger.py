"""
Workspace Ledger and Undo System.
Manages a SQLite database at `.julius/ledger.db` to record every file mutation,
enabling reverting files to their prior states via `julius undo`.
"""

from __future__ import annotations

import contextlib
import gzip
import logging
import os
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

from src.db.pragmas import apply_production_pragmas

logger = logging.getLogger(__name__)


class Ledger:
    """
    Manages local workspace snapshots and reverts.
    """

    def __init__(self, workspace_root: str) -> None:
        self.workspace_root = str(os.path.abspath(workspace_root))
        julius_dir = Path(self.workspace_root) / '.julius'
        legacy_dir = Path(self.workspace_root) / '.julius'
        self.julius_dir = julius_dir if julius_dir.exists() or not legacy_dir.exists() else legacy_dir
        self.julius_dir.mkdir(parents=True, exist_ok=True)
        self.julius_dir = self.julius_dir  # Backward compatibility alias
        self.db_path = self.julius_dir / 'ledger.db'
        
        self._init_db()

    @contextlib.contextmanager
    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        try:
            apply_production_pragmas(conn)
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        """Initialise database tables."""
        with self._connect() as conn:
            cursor = conn.cursor()
            
            # Table for recording actions (user prompts or agent steps)
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS actions (
                    id TEXT PRIMARY KEY,
                    timestamp TEXT NOT NULL,
                    command TEXT NOT NULL,
                    explanation TEXT
                )
            """)
            
            # Table for recording file snapshots before they are modified
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS file_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    action_id TEXT NOT NULL,
                    filepath TEXT NOT NULL,
                    original_content BLOB,
                    is_deleted INTEGER NOT NULL,
                    FOREIGN KEY(action_id) REFERENCES actions(id) ON DELETE CASCADE
                )
            """)
            conn.commit()

    def start_action(self, command: str, explanation: str = "") -> str:
        """
        Record the start of a new action/step. Returns a unique action_id.
        """
        action_id = str(uuid.uuid4())
        timestamp = datetime.now().isoformat()
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO actions (id, timestamp, command, explanation) VALUES (?, ?, ?, ?)",
                (action_id, timestamp, command, explanation)
            )
            conn.commit()
        return action_id

    def _relative_or_abs_path(self, filepath: str) -> str:
        abs_path = Path(os.path.abspath(filepath))
        try:
            return str(abs_path.relative_to(self.workspace_root))
        except ValueError:
            return str(abs_path)

    def snapshot_bytes(self, action_id: str, filepath: str, raw_bytes: bytes | None) -> None:
        """Store an explicit pre-edit byte snapshot (or deleted marker if None) for *action_id*."""
        rel_path = self._relative_or_abs_path(filepath)
        if raw_bytes is None:
            compressed = None
            is_deleted = 1
        else:
            compressed = gzip.compress(raw_bytes)
            is_deleted = 0

        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id FROM file_snapshots WHERE action_id = ? AND filepath = ?",
                (action_id, rel_path),
            )
            if cursor.fetchone():
                return
            cursor.execute(
                "INSERT INTO file_snapshots (action_id, filepath, original_content, is_deleted) VALUES (?, ?, ?, ?)",
                (action_id, rel_path, compressed, is_deleted),
            )
            conn.commit()

    def snapshot_file(self, action_id: str, filepath: str) -> None:
        """
        Create a snapshot of the file before it is written or edited.
        
        If the file exists, compress and store its content.
        If it does not exist, mark it as created (to be deleted on undo).
        """
        abs_path = Path(os.path.abspath(filepath))
        if abs_path.exists() and abs_path.is_file():
            try:
                content = abs_path.read_bytes()
            except Exception as e:
                logger.error(f"Ledger: Failed to read/compress file {filepath}: {e}")
                return
            self.snapshot_bytes(action_id, filepath, content)
        else:
            self.snapshot_bytes(action_id, filepath, None)

    def _revert_action_with_conn(self, conn: sqlite3.Connection, action_id: str, command: str = "") -> list[str]:
        reverted_files: list[str] = []
        cursor = conn.cursor()
        logger.info(f"Ledger: Reverting action {action_id} (command: '{command}')")

        cursor.execute(
            "SELECT filepath, original_content, is_deleted FROM file_snapshots WHERE action_id = ?",
            (action_id,),
        )
        snapshots = cursor.fetchall()

        for rel_path, compressed, is_deleted in snapshots:
            abs_path = Path(self.workspace_root) / rel_path
            if is_deleted:
                if abs_path.exists():
                    try:
                        abs_path.unlink()
                        reverted_files.append(f"Deleted: {rel_path}")
                    except Exception as e:
                        logger.error(f"Ledger Undo: Failed to delete {rel_path}: {e}")
            else:
                try:
                    content = gzip.decompress(compressed)
                    abs_path.parent.mkdir(parents=True, exist_ok=True)
                    with open(abs_path, 'wb') as f:
                        f.write(content)
                    reverted_files.append(f"Restored: {rel_path}")
                except Exception as e:
                    logger.error(f"Ledger Undo: Failed to restore {rel_path}: {e}")

        cursor.execute("DELETE FROM file_snapshots WHERE action_id = ?", (action_id,))
        cursor.execute("DELETE FROM actions WHERE id = ?", (action_id,))
        conn.commit()
        return reverted_files

    def restore_action(self, action_id: str) -> list[str]:
        """Revert and delete a specific recorded action snapshot by *action_id*."""
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, command FROM actions WHERE id = ?", (action_id,))
            row = cursor.fetchone()
            if not row:
                return []
            return self._revert_action_with_conn(conn, row[0], row[1])

    def undo_last_action(self) -> list[str]:
        """
        Revert the workspace to the state before the most recent action.
        
        Returns a list of file paths that were reverted.
        """
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT id, command FROM actions ORDER BY timestamp DESC LIMIT 1")
            row = cursor.fetchone()
            if not row:
                logger.info("Ledger: No actions found to undo.")
                return []
            return self._revert_action_with_conn(conn, row[0], row[1])
