"""
Real action execution engine for the autonomous agent.

Replaces the stub "mirrored tool" execution with actual file I/O,
shell commands, and git operations. All operations respect workspace
path sandboxing.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import re as _re_module
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

try:
    from .ast_parser import extract_symbol, list_symbols
    _AST_AVAILABLE = True
except ImportError:
    _AST_AVAILABLE = False

try:
    from .sandbox import DockerSandbox, NativeSandbox, get_sandbox
    _SANDBOX_AVAILABLE = True
except ImportError:
    DockerSandbox = None
    NativeSandbox = None
    _SANDBOX_AVAILABLE = False

from .shell_manager import StatefulShell
from .ledger import Ledger
from .security_policy import SecurityPolicy
from .rag_engine import RagEngine
from .security import WorkspaceSandbox, CommandPolicy, PathGuard, SecurityContext
from src.policy import PolicyEngine
from src.sandbox.tiers import SandboxTierManager
from src.security.taint import TaintTracker, OutputExfiltrationGuard
from src.security.audit import CryptographicAuditLedger
from src.plugins.isolation import IsolatedPluginRunner

try:
    from .permission_gate import PermissionGate, ActionType, PermissionResponse
    _PERMISSION_GATE_AVAILABLE = True
except ImportError:
    _PERMISSION_GATE_AVAILABLE = False

try:
    from .remote.cluster_executor import ClusterExecutor, RemoteResult
    _CLUSTER_AVAILABLE = True
except ImportError:
    _CLUSTER_AVAILABLE = False

# Audit log path
_AUDIT_LOG = Path.home() / '.julius' / 'audit.log'


# ── Finding #8: credential redaction for audit logs ───────────────────────────
_SENSITIVE_PATTERNS = [
    (r'(?:api[_-]?key|secret|token|password|auth)\s*[=:]\s*\S+', '[REDACTED_CREDENTIAL]'),
    (r'sk-[a-zA-Z0-9]{20,}', '[REDACTED_API_KEY]'),
    (r'ghp_[a-zA-Z0-9]{36}', '[REDACTED_GITHUB_TOKEN]'),
    (r'Bearer\s+[a-zA-Z0-9._\-]+', 'Bearer [REDACTED]'),
]


def _redact(text: str) -> str:
    """Redact known credential patterns from log text."""
    for pattern, replacement in _SENSITIVE_PATTERNS:
        text = _re_module.sub(pattern, replacement, text, flags=_re_module.IGNORECASE)
    return text


def _write_audit(action: str, path: str, details: str = '') -> None:
    """Append a write operation to the audit log with credential redaction."""
    from datetime import datetime
    try:
        _AUDIT_LOG.parent.mkdir(parents=True, exist_ok=True)
        with _AUDIT_LOG.open('a', encoding='utf-8', errors='replace') as f:
            ts = datetime.now().isoformat(timespec='seconds')
            safe_path = _redact(path)
            safe_details = _redact(details)
            f.write(f'[{ts}] {action:12s} {safe_path}  {safe_details}\n')
    except Exception:
        pass



@dataclass(frozen=True)
class ActionResult:
    """Result of executing an agent action."""
    success: bool
    output: str
    action: str
    error: str | None = None
    data: Any = None
    error_code: str | None = None


from src.errors import (
    JUL_CFG_INVALID_SETTING,
    JUL_POL_APPROVAL_REQUIRED,
    JUL_POL_COMMAND_FORBIDDEN,
    JUL_POL_HARD_DENY_PATH,
    JUL_POL_PATH_DENIED,
)
from src.connectors.manager import ConnectorManager
from src.executor import tools as _tools


class ActionExecutor:
    """
    Executes real operations on the local filesystem and shell.

    All paths are resolved relative to the workspace root and validated
    against sandbox boundaries.
    """

    def __init__(
        self,
        workspace_root: str = ".",
        max_file_read_lines: int = 500,
        max_bash_output_chars: int = 8000,
        bash_timeout: int = 60,
        use_docker_sandbox: bool = False,
        docker_memory_limit: str = '512m',
        strict_write_paths: list | None = None,
        user_role: str = 'user',
        user_id: int | str | None = None,
        permission_gate: Any | None = None,
        cluster_executor: Any | None = None,
        security_context: SecurityContext | None = None,
        connector_manager: Any | None = None,
    ) -> None:
        self.security_context = security_context
        if security_context is not None:
            workspace_root = str(security_context.workspace_root)
            user_role = security_context.role
            self._host_access_allowed = bool(security_context.host_access_allowed)
            self.mode = security_context.mode
        else:
            self._host_access_allowed = False
            self.mode = "auto"

        self.workspace_root = str(Path(workspace_root).resolve())
        self.user_role = user_role
        self._base_user_role = user_role
        self.user_id = user_id
        self.permission_gate = permission_gate
        self.cluster_executor = cluster_executor
        self.strict_write_paths: list[str] = [str(Path(p).resolve()) for p in (strict_write_paths or [])]
        self._path_guard = PathGuard(
            workspace_root=self.workspace_root,
            strict_write_paths=self.strict_write_paths,
            host_access_allowed=self._host_access_allowed,
            role=self.user_role,
        )
        self._sandbox_guard = WorkspaceSandbox(self.workspace_root, role=self.user_role)
        self._command_policy = CommandPolicy(self.workspace_root, role=self.user_role)
        if self._host_access_allowed:
            self._command_policy.grant_host_access(True)
        self.max_file_read_lines = max_file_read_lines
        self.max_bash_output_chars = max_bash_output_chars
        self.bash_timeout = bash_timeout
        # Track the most recently accessed directory for workspace continuity
        self._last_working_dir = None
        self._shell = StatefulShell(self.workspace_root, env=self._command_policy.get_sanitized_env())
        self._ledger = Ledger(self.workspace_root)
        self._policy = SecurityPolicy(self.workspace_root)
        if self._host_access_allowed:
            self._policy.grant_host_access(True)
        self._policy_engine = PolicyEngine(workspace=self.workspace_root)
        self._tier_manager = SandboxTierManager(workspace=self.workspace_root, tier=1)
        self.taint_tracker = TaintTracker()
        self.exfiltration_guard = OutputExfiltrationGuard()
        self._cryptographic_audit = CryptographicAuditLedger(
            ledger_path=Path(self.workspace_root) / ".julius" / "audit_chain.jsonl"
        )
        self._rag = RagEngine(self.workspace_root)
        self._current_action_id = None
        self._todo_list: list[dict] = []
        self._read_files: set[str] = set()
        self._tasks_board: dict[str, dict] = {}
        self._current_worktree_txn = None
        self._background_tasks: dict[str, dict] = {}
        self._active_action_name: str | None = None
        self._active_action_args: dict = {}
        self._active_action_start: float = 0.0
        self.connector_manager = connector_manager or ConnectorManager(workspace=self.workspace_root)

        if _SANDBOX_AVAILABLE:
            self._sandbox = get_sandbox(
                workspace=self.workspace_root,
                memory_limit=docker_memory_limit,
                use_docker=use_docker_sandbox,
            )
            sandbox_type = type(self._sandbox).__name__
            logger.info(f'ActionExecutor: using {sandbox_type} for bash commands')
        else:
            self._sandbox = None

    def grant_path_access(self, path: str, mode: str = "read", ttl_seconds: float = 60.0, once: bool = True) -> None:
        """Grant scoped, time-boxed path access outside the workspace (T1.3)."""
        self._tier_manager.grant_path_access(path, mode=mode, ttl_seconds=ttl_seconds, once=once)
        if hasattr(self, "_path_guard") and self._path_guard:
            self._path_guard.grant_path_access(path, mode=mode, ttl_seconds=ttl_seconds, once=once)
        if hasattr(self, "_sandbox_guard") and self._sandbox_guard:
            self._sandbox_guard.grant_path_access(path, mode=mode, ttl_seconds=ttl_seconds, once=once)
        if hasattr(self, "_policy") and self._policy:
            self._policy.grant_path_access(path, mode=mode, ttl_seconds=ttl_seconds, once=once)

    def grant_host_access(self, allowed: bool = True) -> None:
        """Grant full host access across device and synchronize all security guards."""
        allowed_b = bool(allowed)
        if self.security_context is not None and allowed_b and not self.security_context.accept_mode_allowed:
            allowed_b = False
        self._host_access_allowed = allowed_b
        if hasattr(self, "_path_guard") and self._path_guard:
            self._path_guard.grant_host_access(allowed_b)
        if hasattr(self, "_policy") and self._policy:
            self._policy.grant_host_access(allowed_b)
        if hasattr(self, "_sandbox_guard") and self._sandbox_guard:
            self._sandbox_guard.grant_host_access(allowed_b)
        if hasattr(self, "_command_policy") and self._command_policy:
            self._command_policy.grant_host_access(allowed_b)
        if hasattr(self, "_tier_manager") and self._tier_manager:
            if hasattr(self._tier_manager, "grant_host_access"):
                self._tier_manager.grant_host_access(allowed_b)
            elif hasattr(self._tier_manager, "_host_access_allowed"):
                self._tier_manager._host_access_allowed = allowed_b

    def start_new_action(self, command: str, explanation: str = "") -> None:
        """Start a new action/step boundary in the ledger."""
        self._current_action_id = self._ledger.start_action(command, explanation)

    def _snapshot_file(self, filepath: str) -> None:
        """Helper to snapshot a file before modification using the current action ID."""
        if self._current_action_id is None:
            self._current_action_id = self._ledger.start_action("Automatic Snapshot Action")
        self._ledger.snapshot_file(self._current_action_id, filepath)

    def undo_last_action(self) -> list[str]:
        """Undo the last workspace action using the ledger."""
        return self._ledger.undo_last_action()

    def close(self) -> None:
        """Close the underlying shell session, connector worker host, MCP bridges, and cancel background tasks."""
        # Phase 3: signal all in-flight background tasks to cancel on shutdown
        for task_id, task in list(self._background_tasks.items()):
            if task.get("status") == "running":
                task["status"] = "cancelled"
                cancel_ev = task.get("cancel_event")
                if cancel_ev is not None:
                    cancel_ev.set()
        self._close_connectors()
        self._shell.close()

    def _close_connectors(self) -> None:
        """Gracefully shut down persistent connector worker host and MCP bridges."""
        self.connector_manager.close_workers()

    def _resolve_connector_host_cmd(self) -> list[str]:
        """Resolve Node command for out-of-process NDJSON connector worker host."""
        return self.connector_manager._resolve_connector_host_cmd()

    def _call_connector_worker(
        self,
        connector_id: str,
        tool_name: str,
        args: dict,
        timeout_s: float = 35.0,
    ) -> dict:
        """Send a single NDJSON call_tool frame to the persistent Node worker host."""
        return self.connector_manager.call_worker(connector_id, tool_name, args, timeout_s=timeout_s)

    def _execute_connector_action(self, action: str, args: dict) -> ActionResult:
        """Execute a linked connector tool (link.<connector_id>.<tool>) through all security gates."""
        return _tools.connectors.execute_connector_action(self, action, args)

    def _is_mcp_tool_allowlisted(self, server_name: str, tool_name: str) -> bool:
        """Check mcp_allowlist.json glob patterns for non-interactive auto-approval."""
        return self.connector_manager.is_mcp_tool_allowlisted(server_name, tool_name)

    def _execute_mcp_action(self, action: str, args: dict) -> ActionResult:
        """Execute an MCP connector tool (mcp.<connector_id>.<tool>) via ConnectorManager."""
        return _tools.connectors.execute_mcp_action(self, action, args)

    def cancel_active_action(self) -> bool:
        """Cancel currently running action or bash command."""
        cancelled = False
        if hasattr(self, "_shell") and self._shell:
            cancelled = self._shell.cancel_current_command()
        self._active_action_name = None
        return cancelled

    def get_active_action_details(self) -> dict:
        """Get live status and details of active bash command if running."""
        if hasattr(self, "_shell") and self._shell and self._shell.current_command:
            elapsed = time.time() - self._shell.command_start_time
            return {
                "action": "run_bash",
                "command": self._shell.current_command,
                "elapsed": elapsed,
                "output": getattr(self._shell, "partial_output", ""),
                "is_running": True,
            }
        if getattr(self, "_active_action_name", None):
            elapsed = max(0.0, time.time() - getattr(self, "_active_action_start", 0.0))
            args = getattr(self, "_active_action_args", {})
            cmd = args.get("command", "") or args.get("path", "") or args.get("url", "") or str(args)
            return {
                "action": self._active_action_name,
                "command": cmd,
                "elapsed": elapsed,
                "output": "Executing action...",
                "is_running": True,
            }
        if hasattr(self, "_shell") and self._shell and getattr(self._shell, "last_command", None):
            return {
                "action": "run_bash",
                "command": self._shell.last_command,
                "elapsed": getattr(self._shell, "last_duration", 0.0),
                "output": getattr(self._shell, "last_output", ""),
                "is_running": False,
            }
        return {"is_running": False}

    def update_workspace_root(self, new_root: str) -> None:
        """Update the workspace root dynamically (for continuity across tasks)."""
        self.workspace_root = str(Path(new_root).resolve())
        self._path_guard = PathGuard(
            workspace_root=self.workspace_root,
            strict_write_paths=self.strict_write_paths,
            host_access_allowed=self._host_access_allowed,
            role=self.user_role,
        )
        self._sandbox_guard = WorkspaceSandbox(self.workspace_root, role=self.user_role)
        self._command_policy = CommandPolicy(self.workspace_root, role=self.user_role)
        self._tier_manager = SandboxTierManager(self.workspace_root, tier=1)

    @property
    def last_working_dir(self) -> str | None:
        """Return the most recently used working directory, if any."""
        return self._last_working_dir

    def set_mode(self, mode: str) -> None:
        """Switch operation mode (auto, normal, build, edit, plan, accept, bypass, manual)."""
        norm = mode.lower().strip()
        if norm in ("normal", "act"):
            norm = "auto"
        if norm in ("accept", "bypass") and self.security_context is not None and not self.security_context.can_set_mode(norm):
            norm = "auto"
        self.mode = norm
        if norm in ("accept", "bypass"):
            self.grant_host_access(True)
            if hasattr(self, "_policy"):
                self._policy.mode = "accept"
            effective_role = "admin"
        else:
            self.grant_host_access(False)
            if hasattr(self, "_policy"):
                self._policy.mode = norm
            effective_role = getattr(self, "_base_user_role", self.user_role)

        self.user_role = effective_role
        role_clean = str(effective_role).lower().strip()
        if hasattr(self, "_path_guard") and self._path_guard:
            self._path_guard.role = role_clean
        if hasattr(self, "_sandbox_guard") and self._sandbox_guard:
            self._sandbox_guard.role = role_clean
        if hasattr(self, "_command_policy") and self._command_policy:
            self._command_policy.role = role_clean
        if hasattr(self, "permission_gate") and self.permission_gate:
            self.permission_gate.set_mode(self.mode)

    def _is_safe_plan_path(self, target_path: str | Path) -> bool:
        """Verify that target_path strictly resolves to within <workspace_root>/.julius/plans/."""
        return self._path_guard.is_safe_plan_path(target_path)

    def _check_plan_mode_restriction(self, tool_name: str, path: str) -> ActionResult | None:
        """Enforce that in Plan mode, file mutations are strictly restricted to .julius/plans/."""
        if getattr(self, "mode", "auto") == "plan":
            if not self._is_safe_plan_path(path):
                return ActionResult(
                    success=False,
                    output=f"Plan mode active: Cannot use {tool_name} to modify files outside the Plan directory: .julius/plans/",
                    action=tool_name,
                    error="plan_mode_restricted",
                )
        return None

    # ── Path validation ───────────────────────────────────────────

    def _resolve_path(self, path: str, mode: str = "read") -> str:
        """Resolve a path relative to workspace root and validate sandbox via PathGuard."""
        if hasattr(self, "_tier_manager") and (
            self._tier_manager.has_active_grant(path, mode=mode)
            or (self._tier_manager.tier == 3 and mode == "read")
        ):
            if self._tier_manager.check_path_access(path, mode=mode):
                return self._path_guard.resolve_safe_path(
                    path,
                    mode=mode,
                    block_sensitive=True,
                    normalize_unicode_spaces=True,
                )

        # Sync role/host flag in case caller mutated _sandbox_guard or _host_access_allowed directly
        self._path_guard.role = (self.user_role or "user").lower().strip()
        self._path_guard.grant_host_access(bool(self._host_access_allowed))
        resolved = self._path_guard.resolve_safe_path(
            path,
            mode=mode,
            block_sensitive=True,
            normalize_unicode_spaces=True,
        )
        if not self._policy.is_path_allowed(resolved) and not self._path_guard.is_admin() and not self._path_guard.host_access_allowed:
            if not (mode == "write" and self._path_guard._matches_strict_write_path(resolved)):
                raise PermissionError("Access denied: path escapes the workspace blast radius.")
        return resolved

    def _normalize_command_unicode_filenames(self, command: str) -> str:
        return _tools.shell.normalize_command_unicode_filenames(self, command)

    def run_bash(self, command: str, timeout: int | None = None, run_in_background: bool = False) -> ActionResult:
        return _tools.shell.run_bash(self, command, timeout=timeout, run_in_background=run_in_background)

    def run_remote(self, command: str, timeout: int | None = None) -> ActionResult:
        return _tools.shell.run_remote(self, command, timeout=timeout)

    def read_file(self, path: str, start_line: int | None = None, end_line: int | None = None, pages: str | None = None) -> ActionResult:
        return _tools.filesystem.read_file(self, path, start_line=start_line, end_line=end_line, pages=pages)

    def write_file(self, path: str, content: str) -> ActionResult:
        return _tools.filesystem.write_file(self, path, content)

    def edit_file(self, path: str, old_text: str, new_text: str, replace_all: bool = False) -> ActionResult:
        return _tools.filesystem.edit_file(self, path, old_text, new_text, replace_all=replace_all)

    def delete_file(self, path: str) -> ActionResult:
        return _tools.filesystem.delete_file(self, path)

    def _load_ignore_patterns(self) -> set[str]:
        return _tools.filesystem.load_ignore_patterns(self.workspace_root)

    def _is_ignored(self, name: str, is_dir: bool = False, ignore_patterns: set[str] | None = None) -> bool:
        return _tools.filesystem.is_ignored_entry(name, is_dir=is_dir, ignore_patterns=ignore_patterns, workspace_root=self.workspace_root)

    def list_directory(self, path: str = '.') -> ActionResult:
        return _tools.filesystem.list_directory(self, path=path)

    def search_files(self, pattern: str, path: str = '.') -> ActionResult:
        return _tools.filesystem.search_files(self, pattern, path=path)

    def search_semantic(self, query: str) -> ActionResult:
        return _tools.intelligence.search_semantic(self, query)

    def git_operation(self, subcommand: str) -> ActionResult:
        return _tools.shell.git_operation(self, subcommand)

    def ask_human(self, question: str) -> ActionResult:
        return _tools.tasks.ask_human(self, question)

    @staticmethod
    def done(summary: str) -> ActionResult:
        return _tools.tasks.done(summary)

    @staticmethod
    def converse(message: str) -> ActionResult:
        return _tools.tasks.converse(message)

    def read_symbol(self, path: str, symbol_name: str) -> ActionResult:
        return _tools.intelligence.read_symbol(self, path, symbol_name)

    def list_symbols(self, path: str) -> ActionResult:
        return _tools.intelligence.list_symbols_tool(self, path)

    def sarvam_translate(self, text: str, target_language: str = 'ta-IN', source_language: str = 'en-IN') -> ActionResult:
        return _tools.system.sarvam_translate(self, text, target_language=target_language, source_language=source_language)

    def sarvam_tts(self, text: str, target_language: str = 'ta-IN', speaker: str = 'anushka', output_path: str = 'output_speech.wav') -> ActionResult:
        return _tools.system.sarvam_tts(self, text, target_language=target_language, speaker=speaker, output_path=output_path)

    def sarvam_stt(self, audio_path: str, language_code: str = 'ta-IN') -> ActionResult:
        return _tools.system.sarvam_stt(self, audio_path, language_code=language_code)

    def sarvam_ocr(self, document_path: str) -> ActionResult:
        return _tools.system.sarvam_ocr(self, document_path)

    def multi_edit(self, path: str, edits: list[dict]) -> ActionResult:
        return _tools.filesystem.multi_edit(self, path, edits)

    def glob(self, pattern: str, path: str = '.') -> ActionResult:
        return _tools.filesystem.glob_files(self, pattern, path=path)

    def run_tests(self, command: str | None = None, target: str | None = None) -> ActionResult:
        return _tools.shell.run_tests(self, command=command, target=target)

    def todo(self, items: list[dict]) -> ActionResult:
        return _tools.tasks.todo(self, items)

    def checkpoint(self, action: str = 'create', name: str = '') -> ActionResult:
        return _tools.shell.checkpoint_tool(self, action=action, name=name)

    @staticmethod
    def _validate_public_url(url: str) -> tuple[bool, str]:
        return _tools.web.validate_public_url(url)

    def _check_web_residency(self, action_name: str) -> ActionResult | None:
        return _tools.web.check_web_residency(self, action_name)

    def _wrap_untrusted_web_output(self, action_name: str, source_label: str, raw_output: str) -> str:
        return _tools.web.wrap_untrusted_web_output(self, action_name, source_label, raw_output)

    def web_search(self, query: str, max_results: int = 6, freshness: str | None = None, topic: str = 'auto', domains: list[str] | None = None) -> ActionResult:
        return _tools.web.web_search(self, query, max_results=max_results, freshness=freshness, topic=topic, domains=domains)

    def verify_link(self, url: str) -> ActionResult:
        return _tools.web.verify_link(self, url)

    def github_inspect(self, target: str, mode: str = 'overview', path: str = '', query: str = '') -> ActionResult:
        return _tools.web.github_inspect(self, target, mode=mode, path=path, query=query)

    def fetch_url(self, url: str, max_chars: int | None = 16000) -> ActionResult:
        return _tools.web.fetch_url(self, url, max_chars=max_chars)

    def run_python(self, code: str, timeout: int | None = 30) -> ActionResult:
        return _tools.shell.run_python(self, code, timeout=timeout)

    def canonical_tool_search(self, args: dict) -> ActionResult:
        return _tools.tasks.canonical_tool_search(self, args)

    def canonical_ask_user_question(self, args: dict) -> ActionResult:
        return _tools.tasks.canonical_ask_user_question(self, args)

    def canonical_task_create(self, args: dict) -> ActionResult:
        return _tools.tasks.canonical_task_create(self, args)

    def canonical_task_get(self, args: dict) -> ActionResult:
        return _tools.tasks.canonical_task_get(self, args)

    def canonical_task_wait(self, args: dict) -> ActionResult:
        return _tools.tasks.canonical_task_wait(self, args)

    def canonical_task_update(self, args: dict) -> ActionResult:
        return _tools.tasks.canonical_task_update(self, args)

    def canonical_task_list(self, args: dict) -> ActionResult:
        return _tools.tasks.canonical_task_list(self, args)

    def canonical_task_stop(self, args: dict) -> ActionResult:
        return _tools.tasks.canonical_task_stop(self, args)

    def canonical_enter_worktree(self, args: dict) -> ActionResult:
        return _tools.tasks.canonical_enter_worktree(self, args)

    def canonical_exit_worktree(self, args: dict) -> ActionResult:
        return _tools.tasks.canonical_exit_worktree(self, args)

    def canonical_schedule_wakeup(self, args: dict) -> ActionResult:
        return _tools.tasks.canonical_schedule_wakeup(self, args)

    def canonical_notebook_edit(self, args: dict) -> ActionResult:
        return _tools.tasks.canonical_notebook_edit(self, args)

    def canonical_report_findings(self, args: dict) -> ActionResult:
        return _tools.tasks.canonical_report_findings(self, args)

    def canonical_agent(self, args: dict) -> ActionResult:
        return _tools.intelligence.canonical_agent(self, args)

    def canonical_workflow(self, args: dict) -> ActionResult:
        return _tools.intelligence.canonical_workflow(self, args)

    def get_subagent_policy(self) -> dict[str, str]:
        """Anti-recursion and anti-stall policy for child subagents."""
        return {
            "subagent": "deny",
            "question": "deny",
            "ask_human": "deny",
        }

    def canonical_subagent(self, payload: Any) -> ActionResult:
        return _tools.intelligence.canonical_subagent(self, payload)

    def _execute_explore_subagent(self, prompt: str, description: str) -> ActionResult:
        return _tools.intelligence.execute_explore_subagent(self, prompt, description)

    def _execute_general_subagent(self, prompt: str, description: str, session_id: str) -> ActionResult:
        return _tools.intelligence.execute_general_subagent(self, prompt, description, session_id)

    def _exec_subagent_action(self, args: dict) -> ActionResult:
        """Internal bridge for execute('subagent', args) returning ActionResult."""
        res = self.canonical_subagent(args)
        if res.get("status") in ("error", "failed"):
            err_msg = res.get("error") or res.get("output") or "Subagent failed"
            return ActionResult(
                success=False,
                output=err_msg,
                action="subagent",
                error=res.get("error") or err_msg,
            )
        return ActionResult(
            success=True,
            output=res.get("output", ""),
            action="subagent",
            data=res,
        )

    def execute_action(self, action: str, payload: dict) -> Any:
        """Unified action dispatcher supporting both canonical subagent and general actions."""
        if action == "subagent":
            return self.canonical_subagent(payload)
        return self.execute(action, payload)

    # ── Multimodal & System Mastery Subsystems ────────────────────

    def capture_screen(self, save_to_disk: bool = True) -> ActionResult:
        return _tools.system.capture_screen(self, save_to_disk=save_to_disk)

    def get_active_window(self) -> ActionResult:
        return _tools.system.get_active_window(self)

    def get_system_vitals(self) -> ActionResult:
        return _tools.system.get_system_vitals(self)

    def send_system_notification(self, title: str, message: str, sound: bool = True) -> ActionResult:
        return _tools.system.send_system_notification(self, title, message, sound=sound)

    def manage_clipboard(self, action: str = 'read', text: str = '') -> ActionResult:
        return _tools.system.manage_clipboard(self, action=action, text=text)

    def app_control(self, action: str, app_name: str = '') -> ActionResult:
        return _tools.system.app_control(self, action, app_name=app_name)

    def run_teamwork(self, goal: str, personas: list[str] | None = None) -> ActionResult:
        return _tools.intelligence.run_teamwork(self, goal, personas=personas)

    def generate_image(self, prompt: str, output_path: str = "") -> ActionResult:
        """Generate an image (requires external image-generation provider integration)."""
        return _tools.intelligence.generate_image(self, prompt, output_path=output_path)

    def analyze_image(self, image_path: str, prompt: str = "Analyze this image") -> ActionResult:
        """Inspect image (requires multimodal vision model call via WebAgent/Router)."""
        return _tools.intelligence.analyze_image(self, image_path, prompt=prompt)

    # ── Dispatch ──────────────────────────────────────────────────

    _CANONICAL_POLICY_MAP: dict[str, str] = {
        'Write': 'write_file',
        'write': 'write_file',
        'Read': 'read_file',
        'read': 'read_file',
        'Edit': 'edit_file',
        'edit': 'edit_file',
        'Bash': 'run_bash',
        'bash': 'run_bash',
        'Glob': 'glob',
        'Grep': 'search_files',
        'grep': 'search_files',
        'ToolSearch': 'search_files',
        'tool_search': 'search_files',
        'AskUserQuestion': 'ask_human',
        'ask_user_question': 'ask_human',
        'Agent': 'agent',
        'Workflow': 'workflow',
        'TaskCreate': 'todo',
        'TaskGet': 'todo',
        'TaskUpdate': 'todo',
        'TaskList': 'todo',
        'TaskStop': 'todo',
        'ScheduleWakeup': 'converse',
        'schedule_wakeup': 'converse',
        'EnterWorktree': 'checkpoint',
        'enter_worktree': 'checkpoint',
        'ExitWorktree': 'checkpoint',
        'exit_worktree': 'checkpoint',
        'subagent': 'subagent',
        'Subagent': 'subagent',
        'agent': 'agent',
        'NotebookEdit': 'edit_file',
        'notebook_edit': 'edit_file',
        'ReportFindings': 'converse',
        'report_findings': 'converse',
        'CaptureScreen': 'capture_screen',
        'GetActiveWindow': 'get_active_window',
        'GetSystemVitals': 'get_system_vitals',
        'SendSystemNotification': 'send_system_notification',
        'ManageClipboard': 'manage_clipboard',
        'AppControl': 'app_control',
        'RunTeamwork': 'run_teamwork',
        'GenerateImage': 'generate_image',
        'AnalyzeImage': 'analyze_image',
        'WebSearch': 'web_search',
        'VerifyLink': 'verify_link',
        'GitHubInspect': 'github_inspect',
        'FetchUrl': 'fetch_url',
        'run_remote': 'run_bash',
    }

    def _evaluate_policy_gate(
        self,
        action: str,
        args: dict,
        approved_by_human: bool,
    ) -> tuple[ActionResult | None, Any]:
        """Stage 1: Evaluate central security policy and interactive approval gates."""
        if not (hasattr(self, '_policy_engine') and self._policy_engine):
            return None, None

        target_path = args.get('path') or args.get('file') or args.get('file_path')
        role_eval = self.user_role if self.user_role not in ('user', 'normal') else 'developer'
        if self._host_access_allowed:
            role_eval = 'admin'

        policy_action = self._CANONICAL_POLICY_MAP.get(action, action)
        decision = self._policy_engine.evaluate(
            action=policy_action,
            target_path=target_path,
            role=role_eval,
            actor=f"user_{self.user_id}" if self.user_id else "agent",
            details=args,
        )
        rule_name = str(getattr(decision, "rule", "") or "")
        if decision.status == "denied":
            if "hard_deny" in rule_name:
                code = JUL_POL_HARD_DENY_PATH
            elif "command" in rule_name:
                code = JUL_POL_COMMAND_FORBIDDEN
            else:
                code = JUL_POL_PATH_DENIED
            return ActionResult(
                success=False,
                output=f"Operation blocked by central security policy: {decision.reason}",
                action=action,
                error="policy_violation",
                error_code=code,
            ), decision

        if decision.status == "needs_approval":
            has_outside_grant = bool(
                rule_name == "fs.write_outside_workspace"
                and target_path
                and hasattr(self, "_tier_manager")
                and self._tier_manager.has_active_grant(str(target_path), mode="write")
            )
            if self._host_access_allowed or approved_by_human or has_outside_grant:
                logger.debug("Policy approval satisfied for %s (%s)", action, rule_name)
                return None, decision
            if self.permission_gate:
                approved = self.permission_gate.request_permission(
                    f"Policy approval required for {action}: {decision.reason}"
                )
                if not approved:
                    return ActionResult(
                        success=False,
                        output=f"Operation '{action}' cancelled: user approval denied.",
                        action=action,
                        error="approval_denied",
                        error_code=JUL_POL_APPROVAL_REQUIRED,
                    ), decision
                return None, decision
            return ActionResult(
                success=False,
                output=f"Operation '{action}' requires interactive human approval ({decision.rule}).",
                action=action,
                error="approval_required",
                error_code=JUL_POL_APPROVAL_REQUIRED,
            ), decision

        return None, decision

    def _enforce_plan_mode(self, action: str, args: dict) -> ActionResult | None:
        """Stage 2: Enforce plan-mode read-only restrictions before handler dispatch."""
        if getattr(self, "mode", "auto") != "plan":
            return None
        if action not in (
            'write_file', 'edit_file', 'multi_edit', 'delete_file', 'remove_file',
            'Write', 'Edit', 'write', 'edit', 'NotebookEdit', 'notebook_edit'
        ):
            return None
        target_path = (
            args.get('file_path') or args.get('path') or args.get('file') or args.get('notebook_path') or ''
        )
        return self._check_plan_mode_restriction(action, target_path)

    def _build_action_dispatch(self, args: dict) -> dict[str, Any]:
        """Build the canonical and subsystem action handler table for Stage 3."""
        def _line_range() -> tuple[int | None, int | None]:
            offset = args.get('offset') if args.get('offset') is not None else args.get('start_line')
            limit = args.get('limit')
            end_line = (
                int(args.get('offset') or args.get('start_line') or 1) + int(limit) - 1
                if limit is not None
                else args.get('end_line')
            )
            return offset, end_line

        dispatch: dict[str, Any] = {
            # Canonical Tool Mappings
            'Read': lambda: self.read_file(
                args.get('file_path') or args.get('path', ''),
                *_line_range(),
                pages=args.get('pages'),
            ),
            'read': lambda: dispatch['Read'](),
            'Edit': lambda: self.edit_file(
                args.get('file_path') or args.get('path', ''),
                args.get('old_string') or args.get('old_text', ''),
                args.get('new_string') or args.get('new_text', ''),
                replace_all=args.get('replace_all', False),
            ),
            'edit': lambda: dispatch['Edit'](),
            'Write': lambda: self.write_file(
                args.get('file_path') or args.get('path', ''),
                args.get('content', ''),
            ),
            'write': lambda: dispatch['Write'](),
            'Bash': lambda: self.run_bash(
                args.get('command', ''),
                timeout=args.get('timeout'),
                run_in_background=args.get('run_in_background', False),
            ),
            'bash': lambda: dispatch['Bash'](),
            'Glob': lambda: self.glob(
                args.get('pattern', '*'),
                args.get('path', '.'),
            ),
            'Grep': lambda: self.search_files(
                args.get('pattern', ''),
                args.get('path', '.'),
            ),
            'grep': lambda: dispatch['Grep'](),
            'ToolSearch': lambda: self.canonical_tool_search(args),
            'tool_search': lambda: self.canonical_tool_search(args),
            'AskUserQuestion': lambda: self.canonical_ask_user_question(args),
            'ask_user_question': lambda: self.canonical_ask_user_question(args),
            'TaskCreate': lambda: self.canonical_task_create(args),
            'task_create': lambda: self.canonical_task_create(args),
            'TaskGet': lambda: self.canonical_task_get(args),
            'task_get': lambda: self.canonical_task_get(args),
            'TaskUpdate': lambda: self.canonical_task_update(args),
            'task_update': lambda: self.canonical_task_update(args),
            'TaskList': lambda: self.canonical_task_list(args),
            'task_list': lambda: self.canonical_task_list(args),
            'TaskWait': lambda: self.canonical_task_wait(args),
            'task_wait': lambda: self.canonical_task_wait(args),
            'wait': lambda: self.canonical_task_wait(args),
            'Wait': lambda: self.canonical_task_wait(args),
            'TaskStop': lambda: self.canonical_task_stop(args),
            'task_stop': lambda: self.canonical_task_stop(args),
            'ScheduleWakeup': lambda: self.canonical_schedule_wakeup(args),
            'schedule_wakeup': lambda: self.canonical_schedule_wakeup(args),
            'EnterWorktree': lambda: self.canonical_enter_worktree(args),
            'enter_worktree': lambda: self.canonical_enter_worktree(args),
            'ExitWorktree': lambda: self.canonical_exit_worktree(args),
            'exit_worktree': lambda: self.canonical_exit_worktree(args),
            'NotebookEdit': lambda: self.canonical_notebook_edit(args),
            'notebook_edit': lambda: self.canonical_notebook_edit(args),
            'ReportFindings': lambda: self.canonical_report_findings(args),
            'report_findings': lambda: self.canonical_report_findings(args),
            'Agent': lambda: self.canonical_agent(args) if hasattr(self, 'canonical_agent') else self.converse(f"Subagent request: {args.get('description', '')}"),
            'agent': lambda: dispatch['Agent'](),
            'subagent': lambda: self._exec_subagent_action(args),
            'Subagent': lambda: self._exec_subagent_action(args),
            'Workflow': lambda: self.canonical_workflow(args) if hasattr(self, 'canonical_workflow') else self.converse(f"Workflow script: {args.get('name', 'inline')}"),
            'workflow': lambda: dispatch['Workflow'](),

            # Existing Subsystem Mappings
            'run_bash': lambda: self.run_bash(
                args.get('command') or args.get('cmd') or args.get('script', ''),
                timeout=args.get('timeout'),
                run_in_background=bool(args.get('run_in_background', False)),
            ),
            'read_file': lambda: self.read_file(
                args.get('path') or args.get('file_path') or args.get('file', ''),
                *_line_range(),
                pages=args.get('pages'),
            ),
            'read_symbol': lambda: self.read_symbol(
                args.get('path') or args.get('file_path') or args.get('file', ''),
                args.get('symbol', ''),
            ),
            'list_symbols': lambda: self.list_symbols(args.get('path') or args.get('file_path') or args.get('file', '')),
            'write_file': lambda: self.write_file(
                args.get('path') or args.get('file_path') or args.get('file', ''),
                args.get('content') or args.get('text', ''),
            ),
            'edit_file': lambda: self.edit_file(
                args.get('path') or args.get('file_path') or args.get('file', ''),
                args.get('old_text') or args.get('old_string', ''),
                args.get('new_text') or args.get('new_string', ''),
                replace_all=bool(args.get('replace_all', False)),
            ),
            'delete_file': lambda: self.delete_file(args.get('path') or args.get('file_path') or args.get('file', '')),
            'remove_file': lambda: self.delete_file(args.get('path') or args.get('file_path') or args.get('file', '')),
            'list_dir': lambda: self.list_directory(args.get('path') or args.get('directory') or args.get('dir', '.')),
            'search_files': lambda: self.search_files(
                args.get('pattern') or args.get('query') or '',
                args.get('path', '.'),
            ),
            'search_semantic': lambda: self.search_semantic(args.get('query', '')),
            'git': lambda: self.git_operation(args.get('subcommand', 'status')),
            'ask_human': lambda: self.ask_human(args.get('question', 'No question provided.')),
            'converse': lambda: self.converse(args.get('message', '')),
            'done': lambda: self.done(args.get('summary', 'Task marked as complete.')),
            'multi_edit': lambda: self.multi_edit(
                args.get('path', ''),
                args.get('edits', []),
            ),
            'glob': lambda: self.glob(
                args.get('pattern', ''),
                args.get('path', '.'),
            ),
            'run_tests': lambda: self.run_tests(
                args.get('command'),
                args.get('target'),
            ),
            'todo': lambda: self.todo(args.get('items', [])),
            'checkpoint': lambda: self.checkpoint(
                args.get('action', 'create'),
                args.get('name', ''),
            ),
            'fetch_url': lambda: self.fetch_url(
                args.get('url', ''),
                args.get('max_chars'),
            ),
            'FetchUrl': lambda: self.fetch_url(
                args.get('url', ''),
                args.get('max_chars'),
            ),
            'web_search': lambda: self.web_search(
                args.get('query', ''),
                max_results=args.get('max_results', 6),
                freshness=args.get('freshness'),
                topic=args.get('topic', 'auto'),
                domains=args.get('domains'),
            ),
            'WebSearch': lambda: dispatch['web_search'](),
            'verify_link': lambda: self.verify_link(
                args.get('url', ''),
            ),
            'VerifyLink': lambda: dispatch['verify_link'](),
            'github_inspect': lambda: self.github_inspect(
                args.get('target', ''),
                mode=args.get('mode', 'overview'),
                path=args.get('path', ''),
                query=args.get('query', ''),
            ),
            'GitHubInspect': lambda: dispatch['github_inspect'](),
            'run_python': lambda: self.run_python(
                args.get('code', ''),
                args.get('timeout', 30),
            ),
            'sarvam_translate': lambda: self.sarvam_translate(
                args.get('text', ''),
                args.get('target_language', 'ta-IN'),
                args.get('source_language', 'en-IN'),
            ),
            'sarvam_tts': lambda: self.sarvam_tts(
                args.get('text', ''),
                args.get('target_language', 'ta-IN'),
                args.get('speaker', 'anushka'),
                args.get('output_path', 'output_speech.wav'),
            ),
            'sarvam_stt': lambda: self.sarvam_stt(
                args.get('audio_path', ''),
                args.get('language_code', 'ta-IN'),
            ),
            'sarvam_ocr': lambda: self.sarvam_ocr(
                args.get('document_path', ''),
            ),
            'run_remote': lambda: self.run_remote(args.get('command', '')),
            # Multimodal, System Mastery & Teamwork Dispatches
            'capture_screen': lambda: self.capture_screen(args.get('save_to_disk', True)),
            'CaptureScreen': lambda: self.capture_screen(args.get('save_to_disk', True)),
            'get_active_window': lambda: self.get_active_window(),
            'GetActiveWindow': lambda: self.get_active_window(),
            'get_system_vitals': lambda: self.get_system_vitals(),
            'GetSystemVitals': lambda: self.get_system_vitals(),
            'send_system_notification': lambda: self.send_system_notification(
                args.get('title', 'Julius'),
                args.get('message', ''),
                args.get('sound', True),
            ),
            'SendSystemNotification': lambda: self.send_system_notification(
                args.get('title', 'Julius'),
                args.get('message', ''),
                args.get('sound', True),
            ),
            'manage_clipboard': lambda: self.manage_clipboard(
                args.get('action', 'read'),
                args.get('text', ''),
            ),
            'ManageClipboard': lambda: self.manage_clipboard(
                args.get('action', 'read'),
                args.get('text', ''),
            ),
            'app_control': lambda: self.app_control(
                args.get('action', 'list'),
                args.get('app_name', ''),
            ),
            'AppControl': lambda: self.app_control(
                args.get('action', 'list'),
                args.get('app_name', ''),
            ),
            'run_teamwork': lambda: self.run_teamwork(
                args.get('goal', ''),
                args.get('personas'),
            ),
            'RunTeamwork': lambda: self.run_teamwork(
                args.get('goal', ''),
                args.get('personas'),
            ),
            'generate_image': lambda: self.generate_image(
                args.get('prompt', ''),
                args.get('output_path', ''),
            ),
            'GenerateImage': lambda: self.generate_image(
                args.get('prompt', ''),
                args.get('output_path', ''),
            ),
            'analyze_image': lambda: self.analyze_image(
                args.get('image_path', ''),
                args.get('prompt', 'Analyze this image'),
            ),
            'AnalyzeImage': lambda: self.analyze_image(
                args.get('image_path', ''),
                args.get('prompt', 'Analyze this image'),
            ),
        }
        return dispatch

    def _run_action_handler(self, action: str, args: dict, handler: Any) -> ActionResult:
        """Stage 4: Execute resolved handler with timing tracking and exception logging."""
        self._active_action_name = action
        self._active_action_args = args
        self._active_action_start = time.time()
        try:
            return handler()
        except Exception as exc:
            logger.exception("Action %s raised unexpected exception", action)
            return ActionResult(
                success=False,
                output=f'Action {action} failed: {exc}',
                action=action,
                error=str(exc),
                error_code="action_execution_error",
            )
        finally:
            self._active_action_name = None
            self._active_action_args = {}
            self._active_action_start = 0.0

    def _record_audit_and_taint(
        self,
        action: str,
        args: dict,
        res: ActionResult,
        decision: Any,
    ) -> None:
        """Stage 5: Append cryptographic audit ledger entry after handler execution."""
        if not (hasattr(self, '_cryptographic_audit') and self._cryptographic_audit):
            return
        try:
            self._cryptographic_audit.append_entry(
                actor=f"user_{self.user_id}" if self.user_id else "agent",
                action=action,
                decision="allowed" if res.success else "failed",
                policy_rule=getattr(decision, "rule", "standard") if decision is not None else "standard",
                payload=args,
            )
        except Exception as exc:
            logger.warning("Failed to append to cryptographic audit ledger: %s", exc)

    def execute(self, action: str, args: dict | None = None, *, approved_by_human: bool = False) -> ActionResult:
        """Dispatch an action through Policy -> Plan/Path -> Handler -> Audit stages."""
        if args is None:
            args = {}

        blocked, decision = self._evaluate_policy_gate(action, args, approved_by_human)
        if blocked is not None:
            return blocked

        plan_err = self._enforce_plan_mode(action, args)
        if plan_err is not None:
            return plan_err

        dispatch = self._build_action_dispatch(args)
        handler = dispatch.get(action)
        if handler is None and action.startswith(("link.", "mcp.", "mcp:")):
            handler = lambda: _tools.connectors.dispatch_connector_or_mcp(self, action, args)

        if handler is None:
            return ActionResult(
                success=False,
                output=f"Unknown action '{action}'. Valid actions: {', '.join(sorted(dispatch.keys()))}",
                action=action,
                error='unknown_action',
                error_code=JUL_CFG_INVALID_SETTING,
            )

        res = self._run_action_handler(action, args, handler)
        self._record_audit_and_taint(action, args, res, decision)
        return res

    async def execute_async(self, action: str, args: dict) -> ActionResult:
        """Asynchronously dispatch an action with interactive permission gating."""
        if self.permission_gate and _PERMISSION_GATE_AVAILABLE:
            action_map = {
                'run_bash': ActionType.BASH_COMMAND,
                'run_remote': ActionType.BASH_COMMAND,
                'run_python': ActionType.BASH_COMMAND,
                'write_file': ActionType.FILE_WRITE,
                'edit_file': ActionType.FILE_WRITE,
                'multi_edit': ActionType.FILE_WRITE,
                'git': ActionType.GIT_OPERATION,
            }
            atype = action_map.get(action)
            if atype:
                payload = args.get('command') or args.get('path') or args.get('subcommand') or str(args)
                resp = await self.permission_gate.request_permission(
                    action_type=atype,
                    payload=str(payload),
                    description=f"Agent requested {action}: {str(payload)[:100]}",
                )
                if resp not in (PermissionResponse.APPROVE_ONCE, PermissionResponse.APPROVE_SESSION):
                    return ActionResult(
                        success=False,
                        output=f"Action '{action}' was rejected by user permission gate.",
                        action=action,
                        error="permission_denied",
                    )

        import asyncio
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, self.execute, action, args)


def _shell_quote(s: str) -> str:
    """Simple shell quoting to prevent injection."""
    if os.name == "nt":
        import subprocess
        return subprocess.list2cmdline([s])
    import shlex
    return shlex.quote(s)
