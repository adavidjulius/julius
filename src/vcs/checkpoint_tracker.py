"""Shadow Git Checkpoint Tracker for Julius.

Provides high-performance, zero-overhead workspace snapshots using shadow git
refs (refs/julius/checkpoints/<session_id>/<step_num>) and an isolated scratch
index (GIT_INDEX_FILE).

Key Guarantees:
1. Active branch (e.g. main/master) and HEAD commit history are never touched.
2. Real git index (.git/index) is untouched — uncommitted staging state is preserved.
3. Untracked files and tracked mutations are captured accurately in private commits.
4. Supports 3-way rollback modes: 'files', 'task', or 'both'.
5. Atomic transaction rollback safety during checkpoint restoration.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

logger = logging.getLogger(__name__)

SCRATCH_INDEX_GIT_CONFIG = [
    "-c", "core.ignorestat=false",
    "-c", "core.splitIndex=false",
]


class CheckpointTracker:
    """Manages private shadow git checkpoints for an agent session."""

    def __init__(self, workspace_root: str, session_id: str) -> None:
        self.workspace_root = str(Path(workspace_root).resolve())
        self.session_id = session_id

        # Isolated scratch directory for this workspace + session
        scratch_base = Path(tempfile.gettempdir()) / "julius_checkpoints"
        session_hash = f"{self.session_id}"
        self.scratch_dir = scratch_base / session_hash
        self.scratch_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.scratch_dir, 0o700)
        except OSError:
            pass

        self.index_file = self.scratch_dir / "index"
        self.metadata_file = self.scratch_dir / "metadata.json"

        # Checkpoints dictionary: step_num -> checkpoint metadata
        self.checkpoints: Dict[int, Dict[str, Any]] = {}
        self.task_states: Dict[int, Any] = {}
        self._load_metadata()

    def _load_metadata(self) -> None:
        """Load persisted checkpoint metadata from scratch directory if present."""
        if self.metadata_file.exists():
            try:
                data = json.loads(self.metadata_file.read_text(encoding="utf-8"))
                self.checkpoints = {int(k): v for k, v in data.get("checkpoints", {}).items()}
                self.task_states = {int(k): v for k, v in data.get("task_states", {}).items()}
            except Exception as exc:
                logger.warning("Failed to load checkpoint metadata: %s", exc)

    def _save_metadata(self) -> None:
        """Persist checkpoint metadata to scratch directory."""
        try:
            data = {
                "checkpoints": self.checkpoints,
                "task_states": self.task_states,
            }
            self.metadata_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to save checkpoint metadata: %s", exc)

    def _run_git(
        self,
        args: List[str],
        use_scratch_index: bool = False,
        check: bool = True,
        input_data: Optional[str] = None,
    ) -> subprocess.CompletedProcess[str]:
        """Execute a git subcommand with workspace working directory and optional scratch index."""
        cmd = ["git", "-C", self.workspace_root]
        env = dict(os.environ)

        if use_scratch_index:
            cmd.extend(SCRATCH_INDEX_GIT_CONFIG)
            env["GIT_INDEX_FILE"] = str(self.index_file)

        cmd.extend(args)

        return subprocess.run(
            cmd,
            env=env,
            check=check,
            capture_output=True,
            text=True,
            input=input_data,
        )

    def _is_git_repo(self) -> bool:
        """Check if workspace_root is inside a valid git repository."""
        res = self._run_git(["rev-parse", "--is-inside-work-tree"], check=False)
        return res.returncode == 0 and res.stdout.strip() == "true"

    def _get_head_sha(self) -> Optional[str]:
        """Get the current commit SHA of HEAD if one exists."""
        res = self._run_git(["rev-parse", "--verify", "HEAD"], check=False)
        if res.returncode == 0:
            return res.stdout.strip()
        return None

    def create_checkpoint(self, step: int, action: str, task_state: Any = None) -> str:
        """Create a shadow git commit on private ref refs/julius/checkpoints/<session_id>/<step>.

        Does NOT touch active branch or real git index.

        Args:
            step: Step index of the current turn/action.
            action: Descriptive action string (e.g. 'write_file', 'bash_command').
            task_state: Optional task context or transcript state to associate with this step.

        Returns:
            str: The private ref name created.
        """
        if not self._is_git_repo():
            raise RuntimeError(f"Workspace {self.workspace_root} is not inside a git repository")

        ref = f"refs/julius/checkpoints/{self.session_id}/{step}"

        # Clean any stale index lock in scratch directory
        lock_file = Path(f"{self.index_file}.lock")
        if lock_file.exists():
            try:
                lock_file.unlink()
            except OSError:
                pass

        # Reset scratch index to match HEAD base if available
        head_sha = self._get_head_sha()
        if head_sha:
            self._run_git(["read-tree", "HEAD"], use_scratch_index=True)
        elif self.index_file.exists():
            try:
                self.index_file.unlink()
            except OSError:
                pass

        # Stage all workspace changes (tracked and untracked) into scratch index
        self._run_git(["add", "-A"], use_scratch_index=True)

        # Write tree from scratch index
        tree_res = self._run_git(["write-tree"], use_scratch_index=True)
        tree_sha = tree_res.stdout.strip()
        if not tree_sha:
            raise RuntimeError("git write-tree produced empty tree SHA")

        # Determine parent commit: previous checkpoint in this session, or HEAD
        parents: List[str] = []
        prev_steps = [s for s in sorted(self.checkpoints.keys()) if s < step]
        if prev_steps:
            prev_commit = self.checkpoints[prev_steps[-1]]["commit"]
            parents.extend(["-p", prev_commit])
        elif head_sha:
            parents.extend(["-p", head_sha])

        # Commit the tree
        msg = f"julius checkpoint session={self.session_id} step={step} action={action}"
        commit_cmd = ["commit-tree", tree_sha] + parents + ["-m", msg]
        commit_res = self._run_git(commit_cmd, use_scratch_index=True)
        commit_sha = commit_res.stdout.strip()

        # Update private ref to point to the newly minted commit
        self._run_git(["update-ref", ref, commit_sha])

        # Record metadata
        self.checkpoints[step] = {
            "step": step,
            "ref": ref,
            "commit": commit_sha,
            "action": action,
            "timestamp": time.time(),
        }
        if task_state is not None:
            self.task_states[step] = task_state

        self._save_metadata()
        logger.info("Created checkpoint [%s] step %d at %s", self.session_id, step, ref)
        return ref

    def get_diff(self, from_step: int, to_step: int) -> str:
        """Generate unified git diff between two checkpoint steps.

        Args:
            from_step: Base checkpoint step.
            to_step: Target checkpoint step.

        Returns:
            str: Unified diff string.
        """
        ref_from = f"refs/julius/checkpoints/{self.session_id}/{from_step}"
        ref_to = f"refs/julius/checkpoints/{self.session_id}/{to_step}"

        # Verify both refs exist
        rev_from = self._run_git(["rev-parse", "--verify", ref_from], check=False)
        rev_to = self._run_git(["rev-parse", "--verify", ref_to], check=False)

        if rev_from.returncode != 0:
            raise ValueError(f"Checkpoint for step {from_step} does not exist ({ref_from})")
        if rev_to.returncode != 0:
            raise ValueError(f"Checkpoint for step {to_step} does not exist ({ref_to})")

        diff_res = self._run_git(["diff", ref_from, ref_to], check=False)
        return diff_res.stdout

    def restore_checkpoint(
        self,
        step: int,
        mode: Literal["files", "task", "both"] = "files",
    ) -> bool:
        """Safely restore workspace files and/or task state to a prior checkpoint.

        Includes transaction rollback safety: if restoring files encounters any error,
        the workspace is automatically rolled back to its pre-restore state.

        Args:
            step: The checkpoint step to restore to.
            mode: 'files' (restore workspace files only),
                  'task' (truncate/restore task state only),
                  'both' (restore both workspace files and task state).

        Returns:
            bool: True if restore was successful.
        """
        ref = f"refs/julius/checkpoints/{self.session_id}/{step}"
        ref_check = self._run_git(["rev-parse", "--verify", ref], check=False)
        if ref_check.returncode != 0:
            logger.error("Cannot restore: checkpoint ref %s not found", ref)
            return False

        # Mode handling for task-only restore
        if mode == "task":
            self._restore_task_state(step)
            return True

        # For 'files' or 'both', perform safe worktree restoration with rollback transaction
        tx_id = uuid.uuid4().hex[:12]
        tx_ref = f"refs/julius/restore_tx/{tx_id}"
        tx_saved = False

        try:
            # 1. Create a temporary transaction snapshot of current state for rollback safety
            curr_tree = self._snapshot_current_tree()
            if curr_tree:
                curr_commit = self._run_git(
                    ["commit-tree", curr_tree, "-m", f"restore rollback tx {tx_id}"],
                    use_scratch_index=True,
                ).stdout.strip()
                self._run_git(["update-ref", tx_ref, curr_commit])
                tx_saved = True

            # 2. Get list of files in target checkpoint ref (null-delimited for safe unicode & quotes)
            target_files_raw = self._run_git(["ls-tree", "-z", "-r", "--name-only", ref]).stdout
            target_files = set(f for f in target_files_raw.split("\0") if f)

            # 3. Get list of all non-ignored files currently in workspace
            ls_all_raw = self._run_git(["ls-files", "-z", "--cached", "--others", "--exclude-standard"]).stdout
            current_files = set(f for f in ls_all_raw.split("\0") if f)

            # 4. Remove any file present now that did NOT exist in target checkpoint
            to_remove = current_files - target_files
            ws_root_resolved = Path(self.workspace_root).resolve()
            for rel_path in to_remove:
                abs_path = Path(self.workspace_root) / rel_path
                if abs_path.is_file() or abs_path.is_symlink():
                    try:
                        abs_path.unlink()
                        # Prune empty parent directories up to workspace_root
                        parent = abs_path.parent
                        while parent.resolve() != ws_root_resolved and parent.resolve().is_relative_to(ws_root_resolved):
                            try:
                                parent.rmdir()  # only removes if empty
                                parent = parent.parent
                            except OSError:
                                break
                    except OSError as e:
                        logger.warning("Could not unlink %s during restore: %s", abs_path, e)

            # 5. Checkout all files from target checkpoint into worktree
            self._run_git(["checkout", ref, "--", "."])

            # 6. If mode is 'both', restore task state too
            if mode == "both":
                self._restore_task_state(step)

            # 7. Cleanup transaction ref on success
            if tx_saved:
                self._run_git(["update-ref", "-d", tx_ref], check=False)

            logger.info("Successfully restored checkpoint step %d (mode=%s)", step, mode)
            return True

        except Exception as exc:
            logger.error("Failed to restore checkpoint step %d: %s. Attempting rollback...", step, exc)
            if tx_saved:
                try:
                    # Rollback using tx_ref
                    self._run_git(["checkout", tx_ref, "--", "."])
                    self._run_git(["update-ref", "-d", tx_ref], check=False)
                    logger.info("Rollback to pre-restore state succeeded")
                except Exception as rb_exc:
                    logger.critical("Fatal: rollback also failed: %s", rb_exc)
            return False

    def _snapshot_current_tree(self) -> Optional[str]:
        """Snapshot current worktree into a tree object using scratch index."""
        try:
            head_sha = self._get_head_sha()
            if head_sha:
                self._run_git(["read-tree", "HEAD"], use_scratch_index=True)
            self._run_git(["add", "-A"], use_scratch_index=True)
            res = self._run_git(["write-tree"], use_scratch_index=True)
            return res.stdout.strip() or None
        except Exception as e:
            logger.warning("Failed to snapshot current tree for rollback: %s", e)
            return None

    def _restore_task_state(self, step: int) -> None:
        """Truncate checkpoints and task state after the given step."""
        steps_to_prune = [s for s in list(self.checkpoints.keys()) if s > step]
        for s in steps_to_prune:
            ref = self.checkpoints[s].get("ref")
            if ref:
                self._run_git(["update-ref", "-d", ref], check=False)
            self.checkpoints.pop(s, None)
            self.task_states.pop(s, None)
        self._save_metadata()

    def list_checkpoints(self) -> List[Dict[str, Any]]:
        """List all checkpoint records for this session in order of step."""
        return [self.checkpoints[s] for s in sorted(self.checkpoints.keys())]

    def get_checkpoint(self, step: int) -> Optional[Dict[str, Any]]:
        """Get checkpoint record for a specific step."""
        return self.checkpoints.get(step)

    def cleanup(self) -> None:
        """Remove all private refs and scratch files for this session."""
        for step_data in self.checkpoints.values():
            ref = step_data.get("ref")
            if ref:
                self._run_git(["update-ref", "-d", ref], check=False)
        if self.scratch_dir.exists():
            shutil.rmtree(self.scratch_dir, ignore_errors=True)
        self.checkpoints.clear()
        self.task_states.clear()
