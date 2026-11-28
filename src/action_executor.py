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
from .security import WorkspaceSandbox, CommandPolicy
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
        user_id: int | None = None,
        permission_gate: Any | None = None,
        cluster_executor: Any | None = None,
    ) -> None:
        self.workspace_root = str(Path(workspace_root).resolve())
        self.user_role = user_role
        self._base_user_role = user_role
        self.user_id = user_id
        self.permission_gate = permission_gate
        self.cluster_executor = cluster_executor
        self._sandbox_guard = WorkspaceSandbox(self.workspace_root, role=self.user_role)
        self._command_policy = CommandPolicy(self.workspace_root, role=self.user_role)
        self.max_file_read_lines = max_file_read_lines
        self.max_bash_output_chars = max_bash_output_chars
        self.bash_timeout = bash_timeout
        self.strict_write_paths: list[str] = [str(Path(p).resolve()) for p in (strict_write_paths or [])]
        # Track the most recently accessed directory for workspace continuity
        self._last_working_dir = None
        self._shell = StatefulShell(self.workspace_root, env=self._command_policy.get_sanitized_env())
        self._ledger = Ledger(self.workspace_root)
        self._policy = SecurityPolicy(self.workspace_root)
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
        self._host_access_allowed: bool = False
        self.mode: str = "auto"
        self._active_action_name: str | None = None
        self._active_action_args: dict = {}
        self._active_action_start: float = 0.0
        self._connector_host_proc: subprocess.Popen[str] | None = None
        self._connector_host_lock = threading.Lock()
        self._connector_host_env_dir: str = os.getenv("JULIUS_CONNECTORS_DIR", "")
        self._mcp_bridges: dict[str, Any] = {}
        self._mcp_lock = threading.Lock()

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

    def grant_host_access(self, allowed: bool = True) -> None:
        """Grant full host access across device and synchronize all security guards."""
        allowed_b = bool(allowed)
        self._host_access_allowed = allowed_b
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
        with self._connector_host_lock:
            proc = self._connector_host_proc
            self._connector_host_proc = None
        if proc is not None:
            try:
                if proc.poll() is None and proc.stdin:
                    proc.stdin.write(json.dumps({"id": "shutdown", "action": "shutdown"}) + "\n")
                    proc.stdin.flush()
                    proc.wait(timeout=1.5)
            except Exception:
                pass
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        with self._mcp_lock:
            bridges = list(self._mcp_bridges.values())
            self._mcp_bridges.clear()
        for bridge in bridges:
            try:
                import asyncio as _aio
                _aio.run(bridge.disconnect())
            except Exception:
                pass

    def _resolve_connector_host_cmd(self) -> list[str]:
        """Resolve Node command for out-of-process NDJSON connector worker host."""
        repo_root = Path(__file__).resolve().parent.parent
        dist_host = repo_root / "src" / "tui_ts" / "dist" / "connectors" / "host.js"
        if dist_host.is_file():
            return ["node", str(dist_host), "--serve"]
        src_host = repo_root / "src" / "tui_ts" / "src" / "connectors" / "host.ts"
        tsx_esm = repo_root / "src" / "tui_ts" / "node_modules" / "tsx" / "dist" / "esm" / "index.mjs"
        if src_host.is_file() and tsx_esm.is_file():
            return ["node", "--import", tsx_esm.as_uri(), str(src_host), "--serve"]
        if src_host.is_file():
            return ["node", str(src_host), "--serve"]
        raise RuntimeError("Connector worker host not found. Run 'npm run build' in src/tui_ts.")

    def _call_connector_worker(
        self,
        connector_id: str,
        tool_name: str,
        args: dict,
        timeout_s: float = 35.0,
    ) -> dict:
        """Send a single NDJSON call_tool frame to the persistent Node worker host."""
        req_id = uuid.uuid4().hex[:12]
        payload = json.dumps({
            "id": req_id,
            "action": "call_tool",
            "connector_id": connector_id,
            "tool": tool_name,
            "args": args,
        }) + "\n"
        current_env_dir = os.getenv("JULIUS_CONNECTORS_DIR", "")

        with self._connector_host_lock:
            if (
                self._connector_host_proc is not None
                and (self._connector_host_proc.poll() is not None or self._connector_host_env_dir != current_env_dir)
            ):
                old_proc = self._connector_host_proc
                self._connector_host_proc = None
                try:
                    old_proc.terminate()
                except Exception:
                    pass

            if self._connector_host_proc is None:
                cmd = self._resolve_connector_host_cmd()
                popen_kwargs: dict = {
                    "stdin": subprocess.PIPE,
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.PIPE,
                    "text": True,
                    "encoding": "utf-8",
                    "errors": "replace",
                    "bufsize": 1,
                    "env": os.environ.copy(),
                }
                if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
                    popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
                self._connector_host_proc = subprocess.Popen(cmd, **popen_kwargs)
                self._connector_host_env_dir = current_env_dir

            proc = self._connector_host_proc
            assert proc.stdin is not None and proc.stdout is not None
            try:
                proc.stdin.write(payload)
                proc.stdin.flush()
            except Exception as write_exc:
                try:
                    proc.kill()
                except Exception:
                    pass
                self._connector_host_proc = None
                raise RuntimeError(f"Failed writing to connector host: {write_exc}") from write_exc

            line_box: list[str] = []
            read_err: list[Exception] = []

            def _read_resp() -> None:
                try:
                    while True:
                        line = proc.stdout.readline()
                        if not line:
                            break
                        stripped = line.strip()
                        if not stripped:
                            continue
                        try:
                            parsed = json.loads(stripped)
                        except Exception:
                            continue
                        if isinstance(parsed, dict) and parsed.get("id") == req_id:
                            line_box.append(stripped)
                            return
                except Exception as exc:
                    read_err.append(exc)

            reader = threading.Thread(target=_read_resp, daemon=True)
            reader.start()
            reader.join(timeout=timeout_s)
            if reader.is_alive():
                try:
                    proc.kill()
                except Exception:
                    pass
                self._connector_host_proc = None
                raise TimeoutError(f"Connector tool '{connector_id}.{tool_name}' timed out after {timeout_s:.1f}s")
            if read_err:
                raise read_err[0]
            if not line_box:
                stderr_tail = ""
                try:
                    if proc.stderr and proc.poll() is not None:
                        stderr_tail = proc.stderr.read()[:400]
                except Exception:
                    pass
                try:
                    proc.kill()
                except Exception:
                    pass
                self._connector_host_proc = None
                raise RuntimeError(f"Connector host exited unexpectedly. {stderr_tail}".strip())
            return json.loads(line_box[0])

    def _execute_connector_action(self, action: str, args: dict) -> ActionResult:
        """Execute a linked connector tool (link.<connector_id>.<tool>) through all security gates."""
        parts = action.split(".", 2)
        if len(parts) != 3 or not parts[1] or not parts[2]:
            return ActionResult(
                success=False,
                output=f"Invalid connector action '{action}'. Expected format: link.<connector_id>.<tool>",
                action=action,
                error="invalid_action",
            )
        cid, tool_name = parts[1].strip().lower(), parts[2].strip()
        from src.agent_config import load_installed_connectors, verify_connector_lock

        installed = load_installed_connectors(enabled_only=True)
        rec = installed.get(cid)
        if not rec:
            return ActionResult(
                success=False,
                output=f"Connector '{cid}' is not installed or is disabled.",
                action=action,
                error="connector_unavailable",
            )

        ok, reason = verify_connector_lock(cid)
        if not ok:
            return ActionResult(
                success=False,
                output=f"Connector '{cid}' blocked by SHA-256 lock verification: {reason}",
                action=action,
                error="tamper_detected",
            )

        manifest = rec.get("manifest") or {}
        tools = ((manifest.get("capabilities") or {}).get("tools")) or []
        tool_spec = next((t for t in tools if isinstance(t, dict) and t.get("name") == tool_name), None)
        if tool_spec is None:
            return ActionResult(
                success=False,
                output=f"Unknown tool '{tool_name}' on connector '{cid}'.",
                action=action,
                error="unknown_action",
            )

        perms = manifest.get("permissions") or {}
        fs_mode = str(perms.get("filesystem") or "none").lower()
        target_path = args.get("path") or args.get("file_path") or args.get("file")
        if target_path and fs_mode == "none":
            return ActionResult(
                success=False,
                output=f"Connector '{cid}' does not declare filesystem permissions for path '{target_path}'.",
                action=action,
                error="policy_violation",
            )
        if fs_mode == "host" and not self._host_access_allowed and self.mode not in ("accept", "bypass"):
            return ActionResult(
                success=False,
                output=f"Connector '{cid}' requires host filesystem approval for '{action}'.",
                action=action,
                error="approval_required",
            )

        timeout_s = max(5.0, min(300.0, float(tool_spec.get("timeout_ms") or 30000) / 1000.0 + 5.0))
        resp = self._call_connector_worker(cid, tool_name, args or {}, timeout_s=timeout_s)
        if not resp.get("ok"):
            return ActionResult(
                success=False,
                output=str(resp.get("error") or resp.get("output") or f"Connector tool '{action}' failed."),
                action=action,
                error=str(resp.get("error") or "connector_error"),
            )

        raw_output = str(resp.get("output") or "")
        is_exfil, exfil_reason = self.exfiltration_guard.check_for_exfiltration(raw_output)
        if is_exfil:
            return ActionResult(
                success=False,
                output=f"Output from '{action}' blocked by exfiltration guard: {exfil_reason or 'sensitive content'}",
                action=action,
                error="exfiltration_blocked",
            )

        net_perms = [str(x).lower() for x in (perms.get("network") or [])]
        if "outbound-http" in net_perms:
            self.taint_tracker.mark_untrusted(action)
            final_output = self.taint_tracker.spotlight_untrusted_data(raw_output, source=action)
        else:
            final_output = raw_output

        return ActionResult(
            success=True,
            output=final_output,
            action=action,
            data=resp.get("data"),
        )

    def _is_mcp_tool_allowlisted(self, server_name: str, tool_name: str) -> bool:
        """Check mcp_allowlist.json glob patterns for non-interactive auto-approval."""
        import fnmatch as _fnmatch
        allowlist_path = Path(__file__).resolve().parent.parent / "mcp_allowlist.json"
        if not allowlist_path.is_file():
            return False
        try:
            entries = json.loads(allowlist_path.read_text(encoding="utf-8")).get("allowlist", [])
        except Exception:
            return False
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            pat = str(entry.get("pattern") or "")
            srv_pat = str(entry.get("server_pattern") or "*")
            if _fnmatch.fnmatch(tool_name, pat) and _fnmatch.fnmatch(server_name, srv_pat):
                return True
        return False

    def _execute_mcp_action(self, action: str, args: dict) -> ActionResult:
        """Execute an MCP connector tool (mcp.<connector_id>.<tool>) via MCPBridge."""
        import asyncio as _aio
        parts = action.split(".", 2)
        if len(parts) != 3 or not parts[1] or not parts[2]:
            return ActionResult(
                success=False,
                output=f"Invalid MCP action '{action}'. Expected format: mcp.<connector_id>.<tool>",
                action=action,
                error="invalid_action",
            )
        cid, tool_name = parts[1].strip().lower(), parts[2].strip()
        from src.agent_config import load_installed_connectors, verify_connector_lock

        rec = load_installed_connectors(enabled_only=True).get(cid)
        if not rec:
            return ActionResult(
                success=False,
                output=f"MCP connector '{cid}' is not installed or is disabled.",
                action=action,
                error="connector_unavailable",
            )

        ok, reason = verify_connector_lock(cid)
        if not ok:
            return ActionResult(
                success=False,
                output=f"MCP connector '{cid}' failed SHA-256 lock check: {reason}",
                action=action,
                error="tamper_detected",
            )

        manifest = rec.get("manifest") or {}
        mcp_spec = ((manifest.get("capabilities") or {}).get("mcp"))
        if not isinstance(mcp_spec, dict) or not mcp_spec.get("command"):
            return ActionResult(
                success=False,
                output=f"Connector '{cid}' has no valid MCP capability.",
                action=action,
                error="unknown_action",
            )

        server_name = str(mcp_spec.get("server_name") or cid)
        if (
            self.mode not in ("accept", "bypass")
            and not self._host_access_allowed
            and not self._is_mcp_tool_allowlisted(server_name, tool_name)
        ):
            return ActionResult(
                success=False,
                output=f"MCP tool '{action}' requires approval (not in mcp_allowlist.json).",
                action=action,
                error="approval_required",
            )

        install_dir = Path(str(rec.get("install_dir") or ""))
        cmd = [str(tok) for tok in mcp_spec["command"]]
        # Resolve relative script entrypoint inside verified install_dir
        resolved_cmd = []
        for idx, tok in enumerate(cmd):
            if idx > 0 and not tok.startswith("-") and (install_dir / tok).exists():
                resolved_cmd.append(str((install_dir / tok).resolve()))
            else:
                resolved_cmd.append(tok)

        from src.mcp.bridge import MCPBridge

        async def _run_call():
            bridge = MCPBridge(server_name=server_name, command=resolved_cmd)
            try:
                await bridge.connect()
                return await bridge.call_tool(tool_name, args or {})
            finally:
                await bridge.disconnect()

        res_box: list[Any] = []
        err_box: list[Exception] = []

        def _thread_runner() -> None:
            try:
                res_box.append(_aio.run(_run_call()))
            except Exception as exc:
                err_box.append(exc)

        t = threading.Thread(target=_thread_runner, daemon=True)
        t.start()
        t.join(timeout=45.0)
        if err_box:
            return ActionResult(success=False, output=f"MCP error: {err_box[0]}", action=action, error=str(err_box[0]))
        if not res_box:
            return ActionResult(success=False, output=f"MCP call '{action}' timed out.", action=action, error="timeout")

        mcp_res = res_box[0]
        raw_out = str(getattr(mcp_res, "output", "") or "")
        is_exfil, exfil_reason = self.exfiltration_guard.check_for_exfiltration(raw_out)
        if is_exfil:
            return ActionResult(
                success=False,
                output=f"MCP output blocked by exfiltration guard: {exfil_reason or 'sensitive content'}",
                action=action,
                error="exfiltration_blocked",
            )
        return ActionResult(
            success=bool(getattr(mcp_res, "success", False)),
            output=raw_out,
            action=action,
            error=getattr(mcp_res, "error", None),
        )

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
        if hasattr(self, "_sandbox_guard") and self._sandbox_guard:
            self._sandbox_guard.role = role_clean
        if hasattr(self, "_command_policy") and self._command_policy:
            self._command_policy.role = role_clean
        if hasattr(self, "permission_gate") and self.permission_gate:
            self.permission_gate.set_mode(self.mode)

    def _is_safe_plan_path(self, target_path: str | Path) -> bool:
        """Verify that target_path strictly resolves to within <workspace_root>/.julius/plans/."""
        if not target_path or not str(target_path).strip():
            return False
        try:
            ws_path = Path(self.workspace_root).resolve()
            plan_dir = (ws_path / ".julius" / "plans").resolve()
            clean_path = str(target_path).strip().replace("\\", "/")
            expanded = os.path.expanduser(clean_path)
            target = Path(expanded)
            resolved = (target if target.is_absolute() else (ws_path / target)).resolve()
            return resolved == plan_dir or plan_dir in resolved.parents
        except Exception:
            return False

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
        """Resolve a path relative to workspace root and validate sandbox."""
        if hasattr(self, "_tier_manager") and self._tier_manager.check_path_access(path, mode=mode):
            expanded = os.path.expanduser(str(path).strip())
            if os.path.isabs(expanded):
                target = Path(expanded).resolve()
            else:
                target = (Path(self.workspace_root) / expanded).resolve()
            if not target.exists() and mode in ("read", "write"):
                parent = target.parent
                if parent.exists() and parent.is_dir():
                    norm_target = _re_module.sub(r'[\s\u202f\u00a0]+', ' ', target.name)
                    try:
                        for sibling in parent.iterdir():
                            if _re_module.sub(r'[\s\u202f\u00a0]+', ' ', sibling.name) == norm_target:
                                return str(sibling.resolve())
                    except Exception:
                        pass
            return str(target)

        resolved = self._sandbox_guard.resolve_safe_path(path)
        if not self._policy.is_path_allowed(resolved):
            raise PermissionError("Access denied: path escapes the workspace blast radius.")
        target = Path(resolved)
        if not target.exists() and mode in ("read", "write"):
            parent = target.parent
            if parent.exists() and parent.is_dir():
                norm_target = _re_module.sub(r'[\s\u202f\u00a0]+', ' ', target.name)
                try:
                    for sibling in parent.iterdir():
                        if _re_module.sub(r'[\s\u202f\u00a0]+', ' ', sibling.name) == norm_target:
                            return str(sibling.resolve())
                except Exception:
                    pass
        return resolved

    def _normalize_command_unicode_filenames(self, command: str) -> str:
        """Resolve narrow no-break space (\\u202f) and non-breaking space (\\u00a0) in filenames within shell command."""
        if not command or ("Screenshot" not in command and "\u202f" not in command and "\u00a0" not in command):
            return command

        dirs_to_check = set()
        if self._last_working_dir and os.path.isdir(self._last_working_dir):
            dirs_to_check.add(self._last_working_dir)
        if self.workspace_root and os.path.isdir(self.workspace_root):
            dirs_to_check.add(self.workspace_root)

        for m in _re_module.finditer(
            r'(?:(?:[a-zA-Z]:[/\\][^\s"\';|><&]+)|(?:/[^\s"\';|><&]+)|(?:~[/\\][^\s"\';|><&]+))',
            command,
        ):
            p = os.path.expanduser(m.group(0))
            if os.path.isdir(p):
                dirs_to_check.add(p)
            elif os.path.isdir(os.path.dirname(p)):
                dirs_to_check.add(os.path.dirname(p))

        if "Desktop" in command:
            dt = os.path.expanduser("~/Desktop")
            if os.path.isdir(dt):
                dirs_to_check.add(dt)

        for d in dirs_to_check:
            try:
                for fname in os.listdir(d):
                    if '\u202f' in fname or '\u00a0' in fname:
                        norm_fname = fname.replace('\u202f', ' ').replace('\u00a0', ' ')
                        if norm_fname in command:
                            command = command.replace(norm_fname, fname)
            except Exception:
                pass
        return command

    # ── Actions ───────────────────────────────────────────────────

    def run_bash(self, command: str, timeout: int | None = None, run_in_background: bool = False) -> ActionResult:
        """Execute a shell command (via Docker sandbox if available, or background thread)."""
        # Check command safety via role-based CommandPolicy
        cmd_safe, cmd_reason = self._command_policy.validate_command(command)
        if not cmd_safe:
            logger.warning(f"Command blocked by command policy: {cmd_reason}")
            return ActionResult(
                success=False,
                output=cmd_reason,
                action='run_bash',
                error='security_violation'
            )

        # Check legacy security policy
        is_safe, reason = self._policy.is_command_safe(command)
        if not is_safe:
            logger.warning(f"Command blocked by security policy: {reason}")
            return ActionResult(
                success=False,
                output=reason,
                action='run_bash',
                error='security_violation'
            )

        if run_in_background:
            if hasattr(self._shell, "execute_detached"):
                try:
                    detached_res = self._shell.execute_detached(command)
                    task_id = detached_res["execution_id"]
                    bg_info = {
                        "task_id": task_id,
                        "execution_id": task_id,
                        "command": command,
                        "status": "running",
                        "start_time": time.time(),
                        "pid": detached_res.get("pid"),
                        "output": "",
                        "success": None,
                    }
                    self._background_tasks[task_id] = bg_info
                    lifecycle_cb = getattr(self, "_on_process_lifecycle", None)
                    if lifecycle_cb:
                        lifecycle_cb({"type": "process_detached", **detached_res})
                    return ActionResult(
                        success=True,
                        output=f"Command running detached in background with task_id '{task_id}': {command}",
                        action='run_bash',
                        data={"task_id": task_id, "execution_id": task_id, "is_background": True, "pid": detached_res.get("pid")},
                    )
                except Exception as det_err:
                    logger.warning(f"execute_detached failed, falling back to thread: {det_err}")

            import threading
            import uuid
            task_id = f"bg_{uuid.uuid4().hex[:8]}"
            # Phase 3: add cancellation event and timeout watch to bg task registry
            cancel_event = threading.Event()
            bg_timeout = timeout or 3600
            bg_info = {
                "task_id": task_id,
                "command": command,
                "status": "running",
                "start_time": time.time(),
                "output": "",
                "success": None,
                "thread": None,
                "cancel_event": cancel_event,
                "timeout": bg_timeout,
            }
            self._background_tasks[task_id] = bg_info

            def _bg_runner():
                import time as _time
                try:
                    s, o = self._shell.execute_command(command, timeout=bg_timeout)
                    if bg_info.get("status") != "timed_out":
                        bg_info["status"] = "completed" if s else "failed"
                        bg_info["success"] = s
                    else:
                        bg_info["success"] = False
                    bg_info["output"] = o
                except Exception as bg_err:
                    if bg_info.get("status") != "timed_out":
                        bg_info["status"] = "failed"
                    bg_info["error"] = str(bg_err)
                finally:
                    cancel_event.set()
                    bg_info["end_time"] = _time.time()

            t = threading.Thread(target=_bg_runner, daemon=True, name=f"julius-bg-{task_id}")
            bg_info["thread"] = t
            t.start()

            # Phase 3: timeout watchdog — marks task as timed_out and cancels execution if it overruns
            def _bg_watchdog():
                if not cancel_event.wait(bg_timeout + 5):
                    if bg_info.get("status") == "running":
                        bg_info["status"] = "timed_out"
                        cancel_event.set()
                        try:
                            self._shell.cancel_current_command()
                            exec_id = bg_info.get("execution_id")
                            if exec_id and hasattr(self._shell, "terminate_detached"):
                                self._shell.terminate_detached(exec_id)
                        except Exception:
                            pass
                        logger.warning(f"Background task '{task_id}' timed out and terminated after {bg_timeout}s")

            wd = threading.Thread(target=_bg_watchdog, daemon=True, name=f"julius-bg-wd-{task_id}")
            wd.start()
            return ActionResult(
                success=True,
                output=f"Command running detached in background with task_id '{task_id}': {command}",
                action='run_bash',
                data={"task_id": task_id, "is_background": True},
            )

        effective_timeout = timeout or self.bash_timeout
        # Cap unconstrained home directory scans that can hang on macOS/Linux
        if timeout is None and ("find ~" in command or "du -sh ~/*" in command or "find $HOME" in command):
            if "-prune" not in command and "-maxdepth" not in command:
                effective_timeout = min(effective_timeout, 15)
                logger.info(f"Capping unconstrained search command timeout to {effective_timeout}s")
        # Cap persistent foreground server launches so they do not block the agent for 60s
        if timeout is None and any(srv in command.lower() for srv in ("npm start", "npm run dev", "yarn start", "yarn dev", "node server", "python -m http.server", "uvicorn ", "flask run")):
            effective_timeout = min(effective_timeout, 15)
            logger.info(f"Capping foreground server command to {effective_timeout}s: {command[:60]}")
        command = self._normalize_command_unicode_filenames(command)
        logger.info(f'Executing bash: {command}')

        # Track mkdir commands for workspace continuity
        import re as _re
        mkdir_match = _re.search(r'mkdir\s+(?:-p\s+)?["\']?([^\s"\';|><&<]+)', command)
        if mkdir_match:
            new_dir = os.path.expanduser(mkdir_match.group(1))
            if os.path.isabs(new_dir):
                self._last_working_dir = str(Path(new_dir).resolve())
            else:
                self._last_working_dir = str((Path(self.workspace_root) / new_dir).resolve())

        # Track cd commands
        cd_match = _re.search(r'cd\s+(?:/[dD]\s+)?["\']?([^\s"\';|><&<]+)', command)
        if cd_match:
            cd_dir = os.path.expanduser(cd_match.group(1))
            if os.path.isabs(cd_dir):
                self._last_working_dir = str(Path(cd_dir).resolve())
            else:
                self._last_working_dir = str((Path(self.workspace_root) / cd_dir).resolve())

        # Check for remote cluster offloading for CPU-heavy commands
        if self.cluster_executor and getattr(self.cluster_executor, 'is_remote_available', False):
            patterns = getattr(self.cluster_executor.config, 'offload_patterns', [])
            if any(p in command for p in patterns):
                logger.info(f"Transparently offloading heavy command to cluster: {command[:60]}")
                return self.run_remote(command, timeout=effective_timeout)

        # Route through container/isolated sandbox when active and host access is not granted (SEC-03)
        use_isolated_sandbox = False
        if not self._host_access_allowed and self._sandbox is not None:
            is_docker_sandbox = (
                DockerSandbox is not None
                and isinstance(self._sandbox, DockerSandbox)
                and self._sandbox.is_available()
            )
            is_custom_sandbox = (
                NativeSandbox is not None
                and not isinstance(self._sandbox, NativeSandbox)
                and not (DockerSandbox is not None and isinstance(self._sandbox, DockerSandbox))
                and hasattr(self._sandbox, "run")
            )
            use_isolated_sandbox = bool(is_docker_sandbox or is_custom_sandbox)
            if not use_isolated_sandbox:
                logger.debug(
                    "Docker sandbox unavailable (%s active); running policy-checked command via sanitized StatefulShell.",
                    type(self._sandbox).__name__,
                )

        if use_isolated_sandbox:
            logger.info(f"Executing bash inside {type(self._sandbox).__name__}")
            success, output = self._sandbox.run(command, timeout=effective_timeout)
        else:
            # Use persistent stateful shell
            chunk_cb = getattr(self, "_on_terminal_chunk", None)
            if hasattr(self._shell, "execute_command_streaming") and chunk_cb:
                success, output = self._shell.execute_command_streaming(
                    command,
                    on_chunk=chunk_cb,
                    timeout=effective_timeout,
                    max_chars=self.max_bash_output_chars or 5000,
                )
            else:
                success, output = self._shell.execute_command(command, timeout=effective_timeout)

        # For file deletion / cleanup commands: if no files match the pattern or target does not exist,
        # that indicates the target is already absent/clean (a successful state), NOT a fatal error!
        cmd_stripped = command.strip()
        cmd_lower = cmd_stripped.lower()
        is_removal_cmd = bool(
            cmd_stripped.startswith(('rm ', 'rm\t', 'rm -', 'trash ', '/bin/rm ', '/usr/bin/rm '))
            or cmd_lower.startswith(('del ', 'del\t', 'erase ', 'rmdir ', 'rd ', 'remove-item '))
            or ' -delete' in cmd_stripped
        )
        if not success and is_removal_cmd:
            lower_out = output.lower()
            if any(term in lower_out for term in (
                "no such file or directory",
                "no matches found",
                "cannot remove",
                "not found",
                "does not exist",
                "could not find",
                "cannot find the path",
                "cannot find the file",
                "cannot find path",
            )):
                success = True
                output = f"No matching files found to remove (already absent / clean).\n{output.strip()}".strip()

        # Truncate if too long
        if len(output) > self.max_bash_output_chars:
            output = output[:self.max_bash_output_chars] + f'\n\n... (output truncated at {self.max_bash_output_chars} chars)'

        return ActionResult(
            success=success,
            output=output,
            action='run_bash',
            error=None if success else 'non-zero exit',
        )

    def run_remote(self, command: str, timeout: int | None = None) -> ActionResult:
        """Transparently execute CPU-heavy workload on the remote 32-core cluster."""
        effective_timeout = timeout or self.bash_timeout
        if not self.cluster_executor or not getattr(self.cluster_executor, 'is_remote_available', False):
            logger.info("Remote cluster unavailable, executing locally")
            return self.run_bash(command, timeout=effective_timeout)

        import asyncio
        import concurrent.futures
        try:
            def _runner():
                return asyncio.run(self.cluster_executor.run_remote(command, timeout=float(effective_timeout)))

            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                res = pool.submit(_runner).result(timeout=effective_timeout + 15)

            return ActionResult(
                success=res.success,
                output=res.output,
                action='run_remote',
                error=res.error if not res.success else None,
                data={'executed_remotely': res.executed_remotely, 'duration_ms': res.duration_ms}
            )
        except Exception as exc:
            logger.warning("Remote execution failed with exception: %s, falling back to local", exc)
            return self.run_bash(command, timeout=effective_timeout)

    def read_file(
        self,
        path: str,
        start_line: int | None = None,
        end_line: int | None = None,
        pages: str | None = None,
    ) -> ActionResult:
        """Read a file (optionally a line range or PDF page range)."""
        try:
            resolved = self._resolve_path(path)
            file_path = Path(resolved)

            if not file_path.exists():
                return ActionResult(
                    success=False,
                    output=f"File not found: {path}",
                    action='read_file',
                    error='not_found',
                )

            if not file_path.is_file():
                return ActionResult(
                    success=False,
                    output=f"Not a file: {path}",
                    action='read_file',
                    error='not_a_file',
                )

            self._read_files.add(str(file_path.resolve()))

            # PDF parsing support via pypdf if requested
            if file_path.suffix.lower() == '.pdf':
                try:
                    import pypdf
                    reader = pypdf.PdfReader(str(file_path))
                    total_pages = len(reader.pages)
                    page_start, page_end = 1, min(total_pages, 10)
                    if pages:
                        parts = pages.split('-')
                        page_start = max(1, int(parts[0].strip()))
                        page_end = min(total_pages, int(parts[1].strip()) if len(parts) > 1 else page_start)
                    extracted = []
                    for p in range(page_start - 1, page_end):
                        p_text = reader.pages[p].extract_text() or "(no text)"
                        extracted.append(f"--- Page {p + 1} ---\n{p_text}")
                    header = f"File: {path} (PDF pages {page_start}-{page_end} of {total_pages})"
                    return ActionResult(success=True, output=f"{header}\n\n" + "\n\n".join(extracted), action='read_file')
                except Exception as pdf_err:
                    logger.warning(f"PDF extraction error: {pdf_err}")

            lines = file_path.read_text(encoding='utf-8', errors='replace').splitlines(keepends=True)
            total_lines = len(lines)

            # Apply line range
            s = max(1, start_line or 1)
            e = min(total_lines, end_line or total_lines)

            if s > total_lines:
                return ActionResult(
                    success=False,
                    output=f"Start line {s} exceeds total lines {total_lines} in {path}",
                    action='read_file',
                    error='range_error',
                )

            # Enforce max read limit
            if (e - s + 1) > self.max_file_read_lines:
                e = s + self.max_file_read_lines - 1

            selected = lines[s - 1:e]

            # Format with line numbers
            numbered_lines = []
            for i, line in enumerate(selected, start=s):
                numbered_lines.append(f'{i:>5}: {line.rstrip()}')

            header = f'File: {path} (lines {s}-{e} of {total_lines})'
            content = '\n'.join(numbered_lines)

            return ActionResult(
                success=True,
                output=f'{header}\n{content}',
                action='read_file',
            )

        except PermissionError as exc:
            return ActionResult(success=False, output=str(exc), action='read_file', error='permission')
        except Exception as exc:
            return ActionResult(success=False, output=f'Error reading file: {exc}', action='read_file', error=str(exc))

    def write_file(self, path: str, content: str) -> ActionResult:
        """Create or overwrite a file."""
        plan_err = self._check_plan_mode_restriction('write_file', path)
        if plan_err:
            return plan_err
        try:
            resolved = self._resolve_path(path)
            file_path = Path(resolved)

            # Strict write-path enforcement (Path containment prevents sibling-prefix bypass)
            if self.strict_write_paths:
                resolved_p = Path(resolved).resolve()
                allowed = any(
                    resolved_p == Path(sp).resolve() or Path(sp).resolve() in resolved_p.parents
                    for sp in self.strict_write_paths
                )
                if not allowed:
                    return ActionResult(
                        success=False,
                        output=(
                            f'Write blocked: {path} is outside the strict write paths.\n'
                            f'Allowed paths: {self.strict_write_paths}'
                        ),
                        action='write_file',
                        error='strict_path_violation',
                    )

            # Create parent directories
            file_path.parent.mkdir(parents=True, exist_ok=True)

            # Track the directory for workspace continuity
            self._last_working_dir = str(file_path.parent)

            # Create snapshot in SQLite ledger
            self._snapshot_file(resolved)

            # Create backup if file exists
            existed = file_path.exists()
            if existed:
                backup_path = str(file_path) + '.bak'
                shutil.copy2(str(file_path), backup_path)
                logger.info(f'Backup created: {backup_path}')

            _existed_crlf = existed and (b"\r\n" in file_path.read_bytes())
            _eol = "" if ("\r\n" in content) else ("\r\n" if _existed_crlf else "\n")
            with file_path.open('w', encoding='utf-8', newline=_eol) as _f:
                _f.write(content)

            action_word = 'Updated' if existed else 'Created'
            line_count = len(content.splitlines())
            _write_audit('write_file', path, f'{line_count} lines')
            sec_warnings = self._policy.scan_code_security(path, content)
            warning_text = ("\n\n" + "\n".join(sec_warnings)) if sec_warnings else ""
            return ActionResult(
                success=True,
                output=f'{action_word} {path} ({line_count} lines, {len(content)} bytes){warning_text}',
                action='write_file',
            )

        except PermissionError as exc:
            return ActionResult(success=False, output=str(exc), action='write_file', error='permission')
        except Exception as exc:
            return ActionResult(success=False, output=f'Error writing file: {exc}', action='write_file', error=str(exc))

    def edit_file(self, path: str, old_text: str, new_text: str, replace_all: bool = False) -> ActionResult:
        """Replace a specific string in a file with exact match validation."""
        plan_err = self._check_plan_mode_restriction('edit_file', path)
        if plan_err:
            return plan_err
        try:
            resolved = self._resolve_path(path)
            file_path = Path(resolved)

            if not file_path.exists():
                return ActionResult(
                    success=False,
                    output=f"File not found: {path}",
                    action='edit_file',
                    error='not_found',
                )

            _had_crlf = file_path.exists() and (b"\r\n" in file_path.read_bytes())
            original = file_path.read_text(encoding='utf-8', errors='replace')

            if old_text not in original:
                return ActionResult(
                    success=False,
                    output=f"Target text not found in {path}. Make sure the old_text matches exactly (including whitespace and indentation).",
                    action='edit_file',
                    error='text_not_found',
                )

            count = original.count(old_text)
            if not replace_all and count > 1:
                return ActionResult(
                    success=False,
                    output=f"Target text matched {count} times in {path} (must be unique). Include more surrounding context lines or set replace_all: true.",
                    action='edit_file',
                    error='ambiguous_match',
                )

            # Create snapshot in SQLite ledger
            self._snapshot_file(resolved)

            # Create backup
            backup_path = str(file_path) + '.bak'
            shutil.copy2(str(file_path), backup_path)

            # Perform replacement
            modified = original.replace(old_text, new_text) if replace_all else original.replace(old_text, new_text, 1)
            with file_path.open('w', encoding='utf-8', newline=("\r\n" if _had_crlf else "\n")) as _f:
                _f.write(modified.replace('\r\n', '\n'))

            sec_warnings = self._policy.scan_code_security(path, modified)
            warning_text = ("\n\n" + "\n".join(sec_warnings)) if sec_warnings else ""
            return ActionResult(
                success=True,
                output=f'Edited {path}: replaced {count} occurrence(s). Backup saved as {path}.bak{warning_text}',
                action='edit_file',
            )

        except PermissionError as exc:
            return ActionResult(success=False, output=str(exc), action='edit_file', error='permission')
        except Exception as exc:
            return ActionResult(success=False, output=f'Error editing file: {exc}', action='edit_file', error=str(exc))

    def delete_file(self, path: str) -> ActionResult:
        """Delete a file or directory safely after snapshotting targets for /undo."""
        plan_err = self._check_plan_mode_restriction('delete_file', path)
        if plan_err:
            return plan_err
        try:
            resolved = self._resolve_path(path, mode="write")
            target = Path(resolved)
            if not target.exists():
                return ActionResult(success=True, output=f"File '{path}' does not exist (already deleted or removed).", action='delete_file')
            if target.is_dir():
                snap_count = 0
                for child in sorted(target.rglob("*")):
                    if child.is_file():
                        self._snapshot_file(str(child.resolve()))
                        snap_count += 1
                        if snap_count >= 200:
                            break
                shutil.rmtree(target)
            else:
                self._snapshot_file(resolved)
                target.unlink()
            _write_audit('DELETE', str(target), 'delete_file')
            return ActionResult(success=True, output=f"Successfully deleted {target}.", action='delete_file')
        except Exception as exc:
            return ActionResult(success=False, output=f"Error deleting file {path}: {exc}", action='delete_file', error=str(exc))

    def _load_ignore_patterns(self) -> set[str]:
        """Load ignore patterns from .juliusignore and .gitignore in workspace root with standard defaults."""
        defaults = {
            'node_modules', '.git', '__pycache__', '.pytest_cache',
            '.venv', 'venv', '.turbo', '.next', '.cache', 'dist', 'build',
            'package-lock.json', 'pnpm-lock.yaml', 'yarn.lock', 'bun.lockb',
        }
        for ignore_file in ['.juliusignore', '.gitignore']:
            fp = Path(self.workspace_root) / ignore_file
            if fp.exists():
                try:
                    for line in fp.read_text(encoding='utf-8', errors='ignore').splitlines():
                        line = line.strip()
                        if line and not line.startswith('#'):
                            clean_pat = line.strip('/')
                            if clean_pat:
                                defaults.add(clean_pat)
                except Exception:
                    pass
        return defaults

    def _is_ignored(self, name: str, is_dir: bool = False, ignore_patterns: set[str] | None = None) -> bool:
        """Check if an entry or directory name matches ignore patterns to prevent token flooding."""
        if ignore_patterns is None:
            ignore_patterns = self._load_ignore_patterns()
        if name in ignore_patterns:
            return True
        import fnmatch
        for pat in ignore_patterns:
            if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(name + ('/' if is_dir else ''), pat):
                return True
        return False

    def list_directory(self, path: str = '.') -> ActionResult:
        """List directory contents with file sizes, filtering out heavy ignore patterns."""
        try:
            resolved = self._resolve_path(path)
            dir_path = Path(resolved)

            if not dir_path.exists():
                return ActionResult(
                    success=False,
                    output=f"Directory not found: {path}",
                    action='list_dir',
                    error='not_found',
                )

            if not dir_path.is_dir():
                return ActionResult(
                    success=False,
                    output=f"Not a directory: {path}",
                    action='list_dir',
                    error='not_a_dir',
                )

            ignore_patterns = self._load_ignore_patterns()
            all_entries = sorted(dir_path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            entries = [e for e in all_entries if not self._is_ignored(e.name, is_dir=e.is_dir(), ignore_patterns=ignore_patterns)]
            ignored_count = len(all_entries) - len(entries)

            status_note = f", {ignored_count} ignored by .juliusignore" if ignored_count else ""
            lines = [f'Directory: {path} ({len(entries)} entries{status_note})', '']

            for entry in entries[:100]:  # limit to 100 entries
                if entry.is_dir():
                    try:
                        child_count = sum(1 for _ in entry.iterdir()) if entry.exists() else 0
                    except Exception:
                        child_count = 0
                    lines.append(f'  📁 {entry.name}/ ({child_count} items)')
                else:
                    try:
                        size = entry.stat().st_size
                    except Exception:
                        size = 0
                    if size < 1024:
                        size_str = f'{size}B'
                    elif size < 1024 * 1024:
                        size_str = f'{size / 1024:.1f}KB'
                    else:
                        size_str = f'{size / (1024 * 1024):.1f}MB'
                    lines.append(f'  📄 {entry.name} ({size_str})')

            if len(entries) > 100:
                lines.append(f'  ... and {len(entries) - 100} more entries')

            return ActionResult(success=True, output='\n'.join(lines), action='list_dir')

        except PermissionError as exc:
            return ActionResult(success=False, output=str(exc), action='list_dir', error='permission')
        except Exception as exc:
            return ActionResult(success=False, output=f'Error listing directory: {exc}', action='list_dir', error=str(exc))

    def search_files(self, pattern: str, path: str = '.') -> ActionResult:
        """Search for a pattern in files (no shell=True — Finding #5)."""
        try:
            resolved = self._resolve_path(path)

            # Validate pattern length to prevent ReDoS
            if len(pattern) > 500:
                return ActionResult(
                    success=False,
                    output='Search pattern too long (max 500 chars).',
                    action='search_files',
                    error='pattern_too_long',
                )

            # Use argument arrays — NEVER shell=True
            for cmd_name in ['rg', 'grep']:
                cmd_path = shutil.which(cmd_name)
                if not cmd_path:
                    continue

                if cmd_name == 'rg':
                    args = [
                        cmd_path, '--no-heading', '--line-number', '--max-count=15',
                        '--max-columns=300', '--max-columns-preview',
                    ]
                    julius_ignore_path = Path(self.workspace_root) / '.juliusignore'
                    if julius_ignore_path.exists():
                        args.extend(['--ignore-file', str(julius_ignore_path)])
                    for def_ignore in [
                        'node_modules', '.git', '__pycache__', '.venv', 'dist', 'build',
                        '.pytest_cache', '.julius', 'frontend/assets',
                        '*.min.js', '*.min.css', '*.bundle.js', '*.map',
                        'package-lock.json', 'yarn.lock', 'pnpm-lock.yaml',
                    ]:
                        args.extend(['--glob', f'!{def_ignore}'])
                    args.extend(['--', pattern, resolved])
                else:
                    args = [
                        cmd_path, '-rnEI', '-m', '15',
                        '--exclude-dir=node_modules', '--exclude-dir=.git',
                        '--exclude-dir=__pycache__', '--exclude-dir=.venv',
                        '--exclude-dir=dist', '--exclude-dir=build',
                        '--exclude-dir=.pytest_cache', '--exclude-dir=.julius',
                        '--exclude-dir=Library', '--exclude-dir=Music',
                        '--exclude-dir=Movies', '--exclude-dir=Cache',
                        '--exclude-dir=assets',
                        '--exclude=*.min.js', '--exclude=*.min.css',
                        '--exclude=*.bundle.js', '--exclude=*.map',
                        '--exclude=package-lock.json', '--exclude=yarn.lock', '--exclude=pnpm-lock.yaml',
                        '--exclude=*.png', '--exclude=*.jpg', '--exclude=*.jpeg', '--exclude=*.gif',
                        '--exclude=*.ico', '--exclude=*.icns', '--exclude=*.woff', '--exclude=*.woff2',
                        '--exclude=*.ttf', '--exclude=*.otf', '--exclude=*.pdf', '--exclude=*.zip',
                        '--exclude=*.db', '--exclude=*.sqlite*', '--exclude=*.pyc',
                        '--exclude=*.exe', '--exclude=*.dll', '--exclude=*.so', '--exclude=*.dylib',
                        '--', pattern, resolved,
                    ]

                try:
                    result = subprocess.run(
                        args,
                        capture_output=True,
                        text=True,
                        encoding='utf-8',
                        errors='replace',
                        timeout=8,
                        cwd=self.workspace_root,
                    )

                    # Retry once in fixed-string mode if regex syntax was rejected (exit code 2)
                    if result.returncode == 2 and not result.stdout:
                        if cmd_name == 'rg':
                            retry_args = args[:-3] + ['-F'] + args[-3:]
                        else:
                            retry_args = [('-rnFI' if a == '-rnEI' else a) for a in args]
                        result = subprocess.run(
                            retry_args,
                            capture_output=True,
                            text=True,
                            encoding='utf-8',
                            errors='replace',
                            timeout=8,
                            cwd=self.workspace_root,
                        )

                    if result.stdout:
                        bounded_lines = [
                            (ln[:300] + ' ... [line truncated]') if len(ln) > 300 else ln
                            for ln in result.stdout.strip().splitlines()
                        ]
                        output = '\n'.join(bounded_lines)
                    else:
                        output = '(no matches found)'

                    if len(output) > self.max_bash_output_chars:
                        output = output[:self.max_bash_output_chars] + '\n... (results truncated)'

                    return ActionResult(
                        success=True,
                        output=f'Search results for "{pattern}" in {path}:\n\n{output}',
                        action='search_files',
                    )

                except subprocess.TimeoutExpired:
                    return ActionResult(
                        success=True,
                        output=f'Search timed out after 8s for pattern "{pattern}". Try narrowing the path or pattern.',
                        action='search_files',
                    )
                except FileNotFoundError:
                    continue

            # Pure Python fallback when neither rg nor grep is found (e.g. pure Windows)
            try:
                rx = _re_module.compile(pattern, _re_module.IGNORECASE)
            except _re_module.error:
                rx = _re_module.compile(_re_module.escape(pattern), _re_module.IGNORECASE)

            _skip_dirs = {'.git', 'node_modules', '.venv', '__pycache__', 'dist', 'build', '.pytest_cache', '.julius', 'assets'}
            _skip_exts = {
                '.png', '.jpg', '.jpeg', '.gif', '.ico', '.icns', '.woff', '.woff2',
                '.ttf', '.otf', '.pdf', '.zip', '.db', '.sqlite', '.sqlite3',
                '.pyc', '.exe', '.dll', '.so', '.dylib', '.map',
            }
            matches = []
            target_dir = Path(resolved)
            if target_dir.is_file():
                files_to_scan = [target_dir]
            else:
                files_to_scan = [
                    p for p in target_dir.rglob("*")
                    if p.is_file()
                    and not any(part in _skip_dirs for part in p.parts)
                    and p.suffix.lower() not in _skip_exts
                    and not p.name.endswith(('.min.js', '.min.css', '.bundle.js'))
                ]
            for file_path in files_to_scan:
                try:
                    text = file_path.read_text(encoding="utf-8", errors="ignore")
                    for line_num, line in enumerate(text.splitlines(), start=1):
                        if rx.search(line):
                            try:
                                rel = file_path.relative_to(self.workspace_root)
                            except Exception:
                                rel = file_path
                            entry = f"{rel}:{line_num}:{line.strip()}"
                            if len(entry) > 300:
                                entry = entry[:300] + ' ... [line truncated]'
                            matches.append(entry)
                            if len(matches) >= 100:
                                break
                    if len(matches) >= 100:
                        break
                except Exception:
                    continue

            output = "\n".join(matches) if matches else "(no matches found)"
            if len(output) > self.max_bash_output_chars:
                output = output[:self.max_bash_output_chars] + '\n... (results truncated)'
            return ActionResult(
                success=True,
                output=f'Search results for "{pattern}" in {path}:\n\n{output}',
                action='search_files',
            )

        except PermissionError as exc:
            return ActionResult(success=False, output=str(exc), action='search_files', error='permission')
        except Exception as exc:
            return ActionResult(success=False, output=f'Search error: {exc}', action='search_files', error=str(exc))

    def search_semantic(self, query: str) -> ActionResult:
        """Search workspace files semantically using RAG."""
        try:
            # Re-index workspace incrementally to pick up any recent changes
            self._rag.index_workspace()
            results = self._rag.search_semantic(query, limit=5)
            
            if not results:
                return ActionResult(
                    success=True,
                    output="No semantically relevant chunks found in workspace.",
                    action='search_semantic'
                )
                
            output_parts = []
            for match in sorted(results, key=lambda x: x["score"], reverse=True):
                filepath = match["filepath"]
                score = match["score"]
                lines_str = f"Lines {match['start_line']}-{match['end_line']}"
                chunk_type = f" ({match['chunk_type']} symbol: {match['symbol_name']})" if match['symbol_name'] else ""
                
                output_parts.append(
                    f"--- File: {filepath} ({lines_str}){chunk_type} [Relevance: {score:.2f}] ---\n"
                    f"{match['text_content']}\n"
                )
            
            return ActionResult(
                success=True,
                output="\n".join(output_parts),
                action='search_semantic'
            )
        except Exception as exc:
            return ActionResult(
                success=False,
                output=f"Error in semantic search: {exc}",
                action='search_semantic',
                error=str(exc)
            )

    def git_operation(self, subcommand: str) -> ActionResult:
        """Execute a git operation safely with shell=False and token validation."""
        raw = str(subcommand or "").strip()
        if not raw:
            return ActionResult(
                success=False,
                output="Empty git subcommand.",
                action='git',
                error='invalid_args',
            )
        forbidden_meta = (';', '&&', '||', '|', '`', '$(', '>', '<', '\n', '\r')
        if any(tok in raw for tok in forbidden_meta):
            return ActionResult(
                success=False,
                output="Blocked potentially unsafe shell control characters in git subcommand.",
                action='git',
                error='security_violation',
            )
        try:
            argv = (
            [a.strip("\"'") for a in shlex.split(raw, posix=False)]
            if os.name == "nt"
            else shlex.split(raw)
        )
        except ValueError as exc:
            return ActionResult(
                success=False,
                output=f"Malformed git subcommand arguments: {exc}",
                action='git',
                error='security_violation',
            )
        if not argv:
            return ActionResult(success=False, output="Empty git subcommand.", action='git', error='invalid_args')

        full_cmd = f"git {raw}"
        cmd_safe, cmd_reason = self._command_policy.validate_command(full_cmd)
        if not cmd_safe:
            return ActionResult(success=False, output=cmd_reason, action='git', error='security_violation')
        is_safe, reason = self._policy.is_command_safe(full_cmd)
        if not is_safe:
            return ActionResult(success=False, output=reason, action='git', error='security_violation')

        try:
            proc = subprocess.run(
                ["git", *argv],
                cwd=self.workspace_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.bash_timeout,
                env=self._command_policy.get_sanitized_env(),
                shell=False,
            )
            parts = []
            if proc.stdout:
                parts.append(proc.stdout)
            if proc.stderr:
                parts.append(f"[STDERR]\n{proc.stderr}" if parts else proc.stderr)
            out = "\n".join(parts).strip() or "(no output)"
            if len(out) > self.max_bash_output_chars:
                out = out[:self.max_bash_output_chars] + f"\n\n... (output truncated at {self.max_bash_output_chars} chars)"
            return ActionResult(
                success=(proc.returncode == 0),
                output=out,
                action='git',
                error=None if proc.returncode == 0 else f"exit_code_{proc.returncode}",
            )
        except subprocess.TimeoutExpired:
            return ActionResult(
                success=False,
                output=f"git command timed out after {self.bash_timeout}s.",
                action='git',
                error='timeout',
            )
        except Exception as exc:
            return ActionResult(success=False, output=f"git error: {exc}", action='git', error=str(exc))

    def ask_human(self, question: str) -> ActionResult:
        """Pause and ask the human operator a question."""
        print(f'\n{"=" * 60}')
        try:
            print('🤖 AGENT QUESTION:')
            print(f'   {question}')
        except UnicodeEncodeError:
            enc = getattr(sys.stdout, 'encoding', None) or 'ascii'
            safe_q = question.encode(enc, errors='replace').decode(enc, errors='replace')
            print('AGENT QUESTION:')
            print(f'   {safe_q}')
        print(f'{"=" * 60}')

        if getattr(self, 'on_ask_human', None):
            answer = self.on_ask_human(question)
            return ActionResult(
                success=True,
                output=f'Human answered: {answer}',
                action='ask_human',
            )

        if sys.stdin and sys.stdin.isatty():
            try:
                print('Your answer: ', end='', flush=True)
                answer = sys.stdin.readline().strip()
                return ActionResult(
                    success=True,
                    output=f'Human answered: {answer}',
                    action='ask_human',
                )
            except (EOFError, KeyboardInterrupt):
                return ActionResult(
                    success=True,
                    output='Human declined to answer (input interrupted).',
                    action='ask_human',
                )

        return ActionResult(
            success=True,
            output='Human declined to answer (non-interactive session).',
            action='ask_human',
        )

    @staticmethod
    def done(summary: str) -> ActionResult:
        """Signal task completion."""
        return ActionResult(
            success=True,
            output=f'Task completed: {summary}',
            action='done',
        )

    @staticmethod
    def converse(message: str) -> ActionResult:
        """Respond to a conversational or analytical query without touching files."""
        return ActionResult(
            success=True,
            output=f'Response: {message}',
            action='converse',
        )

    def read_symbol(self, path: str, symbol_name: str) -> ActionResult:
        """
        Extract a single function or class by name using AST parsing.

        This is far more token-efficient than read_file for large files —
        it returns only the specific symbol's source code.
        """
        if not _AST_AVAILABLE:
            return ActionResult(
                success=False,
                output='AST parser unavailable. Install tree-sitter or use read_file instead.',
                action='read_symbol',
                error='ast_unavailable',
            )

        try:
            resolved = self._resolve_path(path)

            # First list all symbols so we can show options if the name is wrong
            symbols = list_symbols(resolved)
            if not symbols:
                return ActionResult(
                    success=False,
                    output=f'No parseable symbols found in {path}. Use read_file instead.',
                    action='read_symbol',
                    error='no_symbols',
                )

            symbol = extract_symbol(resolved, symbol_name)
            if symbol is None:
                names = ', '.join(s.name for s in symbols[:20])
                return ActionResult(
                    success=False,
                    output=(
                        f'Symbol "{symbol_name}" not found in {path}.\n'
                        f'Available symbols: {names}'
                    ),
                    action='read_symbol',
                    error='symbol_not_found',
                )

            header = (
                f'Symbol: {symbol.kind} {symbol.name}\n'
                f'File: {path} (lines {symbol.start_line}–{symbol.end_line})\n'
                f'---\n'
            )
            return ActionResult(
                success=True,
                output=header + symbol.source,
                action='read_symbol',
            )

        except Exception as exc:
            return ActionResult(
                success=False,
                output=f'Error extracting symbol: {exc}',
                action='read_symbol',
                error=str(exc),
            )

    def list_symbols(self, path: str) -> ActionResult:
        """List all functions and classes in a source file."""
        if not _AST_AVAILABLE:
            return ActionResult(
                success=False,
                output='AST parser unavailable. Install tree-sitter or use read_file instead.',
                action='list_symbols',
                error='ast_unavailable',
            )
        try:
            resolved = self._resolve_path(path)
            symbols = list_symbols(resolved)
            if not symbols:
                return ActionResult(
                    success=True,
                    output=f'No symbols found in {path} (unsupported file type or empty file).',
                    action='list_symbols',
                )
            lines = [f'Symbols in {path}:', '']
            for s in symbols:
                lines.append(f'  {s.kind:10s} {s.name}  (lines {s.start_line}–{s.end_line})')
            return ActionResult(success=True, output='\n'.join(lines), action='list_symbols')
        except Exception as exc:
            return ActionResult(
                success=False, output=f'Error listing symbols: {exc}', action='list_symbols', error=str(exc)
            )

    def sarvam_translate(self, text: str, target_language: str = 'ta-IN', source_language: str = 'en-IN') -> ActionResult:
        """Translate text using Sarvam AI Mayura API."""
        try:
            from .services.sarvam_service import get_sarvam_service
            service = get_sarvam_service()
            res = service.translate(text, target_language_code=target_language, source_language_code=source_language)
            translated = res.get('translated_text', '')
            return ActionResult(success=True, output=f"Translated text ({source_language} -> {target_language}):\n{translated}", action='sarvam_translate')
        except Exception as exc:
            return ActionResult(success=False, output=f"Sarvam translation failed: {exc}", action='sarvam_translate', error=str(exc))

    def sarvam_tts(self, text: str, target_language: str = 'ta-IN', speaker: str = 'anushka', output_path: str = 'output_speech.wav') -> ActionResult:
        """Synthesize text to speech audio WAV using Sarvam Bulbul API."""
        try:
            from .services.sarvam_service import get_sarvam_service
            service = get_sarvam_service()
            audio_bytes = service.text_to_speech(text, target_language_code=target_language, speaker=speaker)
            resolved = self._resolve_path(output_path)
            Path(resolved).write_bytes(audio_bytes)
            return ActionResult(success=True, output=f"Saved speech audio ({len(audio_bytes)} bytes) to {output_path}", action='sarvam_tts')
        except Exception as exc:
            return ActionResult(success=False, output=f"Sarvam TTS failed: {exc}", action='sarvam_tts', error=str(exc))

    def sarvam_stt(self, audio_path: str, language_code: str = 'ta-IN') -> ActionResult:
        """Transcribe audio file to text using Sarvam Saarika API."""
        try:
            from .services.sarvam_service import get_sarvam_service
            resolved = self._resolve_path(audio_path)
            audio_bytes = Path(resolved).read_bytes()
            service = get_sarvam_service()
            res = service.speech_to_text(audio_bytes, language_code=language_code, filename=Path(resolved).name)
            transcript = res.get('transcript', '')
            return ActionResult(success=True, output=f"Transcription ({language_code}):\n{transcript}", action='sarvam_stt')
        except Exception as exc:
            return ActionResult(success=False, output=f"Sarvam STT failed: {exc}", action='sarvam_stt', error=str(exc))

    def sarvam_ocr(self, document_path: str) -> ActionResult:
        """Parse document layout and text using Sarvam Document Parsing API."""
        try:
            from .services.sarvam_service import get_sarvam_service
            resolved = self._resolve_path(document_path)
            doc_bytes = Path(resolved).read_bytes()
            service = get_sarvam_service()
            res = service.parse_document(doc_bytes, filename=Path(resolved).name)
            return ActionResult(success=True, output=f"Sarvam document parsing result:\n{json.dumps(res, indent=2)}", action='sarvam_ocr')
        except Exception as exc:
            return ActionResult(success=False, output=f"Sarvam OCR failed: {exc}", action='sarvam_ocr', error=str(exc))


    # ── Extended Tools ────────────────────────────────────────────

    def multi_edit(self, path: str, edits: list[dict]) -> ActionResult:
        """Apply multiple edits to a single file atomically."""
        plan_err = self._check_plan_mode_restriction('multi_edit', path)
        if plan_err:
            return plan_err
        try:
            resolved = self._resolve_path(path)
            file_path = Path(resolved)

            if not file_path.exists():
                return ActionResult(
                    success=False,
                    output=f"File not found: {path}",
                    action='multi_edit',
                    error='not_found',
                )

            if not isinstance(edits, list) or not edits:
                return ActionResult(
                    success=False,
                    output="No edits provided for multi_edit.",
                    action='multi_edit',
                    error='empty_edits',
                )

            _had_crlf = file_path.exists() and (b"\r\n" in file_path.read_bytes())
            original = file_path.read_text(encoding='utf-8', errors='replace')
            current = original

            # Validate and apply all edits in sequence in memory
            for i, edit in enumerate(edits, start=1):
                old_text = edit.get('old_text')
                new_text = edit.get('new_text', '')
                if old_text is None:
                    return ActionResult(
                        success=False,
                        output=f"Edit #{i} missing 'old_text'.",
                        action='multi_edit',
                        error='invalid_edit',
                    )
                count = current.count(old_text)
                if count == 0:
                    return ActionResult(
                        success=False,
                        output=(
                            f"Edit #{i} failed: target text not found in {path}. "
                            f"All changes aborted. Check whitespace and context."
                        ),
                        action='multi_edit',
                        error='text_not_found',
                    )
                if count > 1:
                    return ActionResult(
                        success=False,
                        output=(
                            f"Edit #{i} failed: target text matched {count} times in {path} (must be unique). "
                            f"All changes aborted. Include more surrounding lines."
                        ),
                        action='multi_edit',
                        error='ambiguous_match',
                    )
                current = current.replace(old_text, new_text, 1)

            # All edits passed validation, apply atomically
            self._snapshot_file(resolved)
            backup_path = str(file_path) + '.bak'
            shutil.copy2(str(file_path), backup_path)
            with file_path.open('w', encoding='utf-8', newline=("\r\n" if _had_crlf else "\n")) as _f:
                _f.write(current.replace('\r\n', '\n'))
            _write_audit('multi_edit', path, f'{len(edits)} edits applied')

            sec_warnings = self._policy.scan_code_security(path, current)
            warning_text = ("\n\n" + "\n".join(sec_warnings)) if sec_warnings else ""
            return ActionResult(
                success=True,
                output=f"Applied {len(edits)} edit(s) atomically to {path}. Backup saved as {path}.bak{warning_text}",
                action='multi_edit',
            )
        except PermissionError as exc:
            return ActionResult(success=False, output=str(exc), action='multi_edit', error='permission')
        except Exception as exc:
            return ActionResult(success=False, output=f"Error in multi_edit: {exc}", action='multi_edit', error=str(exc))

    def glob(self, pattern: str, path: str = ".") -> ActionResult:
        """Find files by glob pattern."""
        try:
            resolved = self._resolve_path(path)
            root = Path(resolved)
            if not root.exists():
                return ActionResult(
                    success=False,
                    output=f"Path not found: {path}",
                    action='glob',
                    error='not_found',
                )

            ignore_dirs = {'.git', '__pycache__', 'node_modules', '.venv', 'venv'}
            matches: list[str] = []
            for p in root.glob(pattern):
                if any(part in ignore_dirs for part in p.parts if part not in pattern):
                    continue
                try:
                    rel = p.relative_to(Path(self.workspace_root))
                    matches.append(rel.as_posix())
                except ValueError:
                    matches.append(p.as_posix())

            matches.sort()
            if not matches:
                return ActionResult(
                    success=True,
                    output=f"No files matched pattern '{pattern}' under '{path}'.",
                    action='glob',
                    data=[],
                )

            max_display = 100
            lines = [f"Found {len(matches)} match(es) for '{pattern}':"]
            for m in matches[:max_display]:
                lines.append(f"  {m}")
            if len(matches) > max_display:
                lines.append(f"  ... and {len(matches) - max_display} more.")

            return ActionResult(
                success=True,
                output="\n".join(lines),
                action='glob',
                data=matches,
            )
        except Exception as exc:
            return ActionResult(success=False, output=f"Error running glob: {exc}", action='glob', error=str(exc))

    def run_tests(self, command: str | None = None, target: str | None = None) -> ActionResult:
        """Run project tests using custom or auto-detected test command."""
        try:
            safe_target = ""
            if target:
                target_str = str(target).strip()
                if any(ch in target_str for ch in (';', '&', '|', '`', '$', '>', '<', '\n', '\r')):
                    return ActionResult(
                        success=False,
                        output="Blocked shell metacharacters in test target.",
                        action='run_tests',
                        error='security_violation',
                    )
                _use_posix_quote = (os.name != "nt") or (getattr(self, "_sandbox", None).__class__.__name__ == "DockerSandbox")
                safe_target = shlex.quote(target_str) if _use_posix_quote else subprocess.list2cmdline([target_str])

            if command:
                test_cmd = command
                if safe_target:
                    test_cmd = f"{test_cmd} {safe_target}"
            else:
                ws = Path(self.workspace_root)
                if (ws / 'pytest.ini').exists() or (ws / 'tests').exists() or (ws / 'pyproject.toml').exists():
                    test_cmd = f"pytest -q {safe_target}" if safe_target else "pytest -q"
                elif (ws / 'package.json').exists():
                    test_cmd = f"npm test -- {safe_target}" if safe_target else "npm test"
                elif (ws / 'Cargo.toml').exists():
                    test_cmd = f"cargo test {safe_target}" if safe_target else "cargo test"
                elif (ws / 'go.mod').exists():
                    test_cmd = f"go test {safe_target}" if safe_target else "go test ./..."
                else:
                    test_cmd = f"pytest -q {safe_target}" if safe_target else "pytest -q"

            res = self.run_bash(test_cmd)
            return ActionResult(
                success=res.success,
                output=res.output,
                action='run_tests',
                error=res.error,
            )
        except Exception as exc:
            return ActionResult(success=False, output=f"Error running tests: {exc}", action='run_tests', error=str(exc))

    def todo(self, items: list[dict]) -> ActionResult:
        """Update and view the multi-step task checklist."""
        try:
            if not isinstance(items, list):
                return ActionResult(success=False, output="'items' must be a list", action='todo', error='invalid_args')

            self._todo_list = items
            lines = ["Task Checklist:"]
            for item in items:
                item_id = item.get('id', '?')
                text = item.get('text', '')
                status = item.get('status', 'pending')
                icon = {'done': '[x]', 'in_progress': '[>]', 'pending': '[ ]'}.get(status, '[?]')
                lines.append(f"  {icon} {item_id}: {text} ({status})")

            return ActionResult(
                success=True,
                output="\n".join(lines),
                action='todo',
                data=self._todo_list,
            )
        except Exception as exc:
            return ActionResult(success=False, output=f"Error in todo: {exc}", action='todo', error=str(exc))

    def checkpoint(self, action: str = "create", name: str = "") -> ActionResult:
        """Create, restore, or list restore points for workspace files."""
        try:
            chk_dir = Path(self.workspace_root) / '.julius' / 'checkpoints'
            chk_dir.mkdir(parents=True, exist_ok=True)

            if action == "create":
                chk_name = name or f"checkpoint_{int(time.time())}"
                target = chk_dir / chk_name
                if target.exists():
                    shutil.rmtree(target)
                target.mkdir(parents=True)

                git_res = self.git_operation("stash create")
                stash_sha = git_res.output.strip() if git_res.success else ""
                meta = {"name": chk_name, "timestamp": time.time(), "stash_sha": stash_sha}
                (target / "meta.json").write_text(json.dumps(meta, indent=2), encoding='utf-8')

                return ActionResult(
                    success=True,
                    output=f"Created checkpoint '{chk_name}' successfully.",
                    action='checkpoint',
                    data=meta,
                )

            elif action == "restore":
                if not name:
                    available = sorted([d.name for d in chk_dir.iterdir() if d.is_dir()])
                    if not available:
                        return ActionResult(success=False, output="No checkpoints available to restore.", action='checkpoint')
                    name = available[-1]

                target = chk_dir / name
                if not target.exists():
                    return ActionResult(success=False, output=f"Checkpoint '{name}' not found.", action='checkpoint', error='not_found')

                meta_file = target / "meta.json"
                if meta_file.exists():
                    meta = json.loads(meta_file.read_text(encoding='utf-8', errors='replace'))
                    stash_sha = meta.get("stash_sha")
                    if stash_sha:
                        self.git_operation(f"stash apply {stash_sha}")

                return ActionResult(
                    success=True,
                    output=f"Restored workspace state from checkpoint '{name}'.",
                    action='checkpoint',
                )

            elif action == "list":
                available = sorted([d.name for d in chk_dir.iterdir() if d.is_dir()])
                if not available:
                    return ActionResult(success=True, output="No checkpoints found.", action='checkpoint', data=[])
                lines = ["Available Checkpoints:"]
                for c in available:
                    lines.append(f"  • {c}")
                return ActionResult(success=True, output="\n".join(lines), action='checkpoint', data=available)

            else:
                return ActionResult(
                    success=False,
                    output=f"Unknown checkpoint action '{action}'. Valid actions: create, restore, list.",
                    action='checkpoint',
                    error='invalid_action',
                )
        except Exception as exc:
            return ActionResult(success=False, output=f"Error in checkpoint: {exc}", action='checkpoint', error=str(exc))

    @staticmethod
    def _validate_public_url(url: str) -> tuple[bool, str]:
        """Validate that URL targets a public network address (SSRF prevention)."""
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False, f"Invalid URL scheme '{parsed.scheme}'. Must start with http:// or https://"
        host = (parsed.hostname or "").strip().rstrip(".")
        if not host:
            return False, f"URL '{url}' is missing a valid hostname."
        if os.getenv("JULIUS_ALLOW_PRIVATE_FETCH") == "1":
            return True, ""
        if host.lower() in ("localhost", "ip6-localhost", "metadata.google.internal", "metadata"):
            return False, f"Blocked private/local metadata host '{host}' (SSRF policy)."

        def _is_disallowed_ip(ip_str: str) -> bool:
            ip_obj = ipaddress.ip_address(ip_str.split("%", 1)[0])
            return bool(
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
                or ip_obj.is_unspecified
            )

        try:
            if _is_disallowed_ip(host):
                return False, f"Blocked non-public IP address '{host}' (SSRF policy)."
            return True, ""
        except ValueError:
            pass

        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            return False, f"DNS resolution failed for '{host}': {exc}"
        if not infos:
            return False, f"No IP addresses resolved for '{host}'."
        for _, _, _, _, sockaddr in infos:
            addr = sockaddr[0]
            try:
                if _is_disallowed_ip(addr):
                    return False, f"Blocked DNS target '{host}' resolving to private/internal IP '{addr}' (SSRF policy)."
            except ValueError:
                return False, f"Unrecognized IP address '{addr}' resolved for '{host}'."
        return True, ""

    def _check_web_residency(self, action_name: str) -> ActionResult | None:
        """Enforce data_residency == 'local_only' before any outbound web request."""
        from src.services.live_search import is_local_only_residency
        if is_local_only_residency(self.workspace_root):
            return ActionResult(
                success=False,
                output=f"Outbound web action '{action_name}' blocked by data_residency='local_only' policy.",
                action=action_name,
                error='policy_violation',
            )
        return None

    def _wrap_untrusted_web_output(self, action_name: str, source_label: str, raw_output: str) -> tuple[bool, str, str | None]:
        """Scan web output for exfiltration patterns and wrap with TaintTracker spotlighting."""
        is_exfil, exfil_reason = self.exfiltration_guard.check_for_exfiltration(raw_output)
        if is_exfil:
            return False, f"Output from '{action_name}' blocked by exfiltration guard: {exfil_reason or 'sensitive content'}", 'exfiltration_blocked'
        self.taint_tracker.mark_untrusted(source_label)
        spotlighted = self.taint_tracker.spotlight_untrusted_data(raw_output, source=source_label)
        return True, spotlighted, None

    def web_search(
        self,
        query: str,
        max_results: int = 6,
        freshness: str | None = None,
        topic: str = "auto",
        domains: list[str] | None = None,
    ) -> ActionResult:
        """Run zero-API-key federated live web search across free engines and spotlight output."""
        blocked = self._check_web_residency('web_search')
        if blocked is not None:
            return blocked

        q = str(query or '').strip()
        if not q:
            return ActionResult(
                success=False,
                output="web_search requires a non-empty 'query' string.",
                action='web_search',
                error='invalid_arguments',
            )

        try:
            from src.services.live_search import invoke_ts_search_cli, perform_live_search

            limit = max(1, min(20, int(max_results or 6)))
            dom_list = [str(d).strip() for d in (domains or []) if str(d).strip()]
            ts_resp = invoke_ts_search_cli(
                "web_search",
                {
                    "query": q,
                    "max_results": limit,
                    "freshness": freshness,
                    "topic": topic or "auto",
                    "domains": dom_list,
                },
                timeout_s=12.0,
            )

            data_payload: dict | None = None
            lines: list[str] = []

            if ts_resp and ts_resp.get("ok") and isinstance(ts_resp.get("result"), dict):
                res_obj = ts_resp["result"]
                data_payload = res_obj
                items = res_obj.get("results") or []
                engines_used = ", ".join(res_obj.get("enginesUsed") or []) or "none"
                lines.append(
                    f"Web Search Results for {q!r} "
                    f"(topic={res_obj.get('topic', topic)}, engines={engines_used}, "
                    f"latency={res_obj.get('latencyMs', 0)}ms, cache_hit={bool(res_obj.get('cacheHit', False))}):"
                )
                for i, item in enumerate(items[:limit], 1):
                    engs = ", ".join(item.get("engines") or [item.get("engine") or "web"])
                    pub = f" · {item['publishedAt']}" if item.get("publishedAt") else ""
                    lines.append(f"[{i}] {item.get('title', '')}")
                    lines.append(f"    URL: {item.get('url', '')}")
                    lines.append(f"    Source: {engs}{pub}")
                    if item.get("snippet"):
                        lines.append(f"    Snippet: {item['snippet']}")
                if not items:
                    lines.append("No results returned from active search engines.")
            else:
                hits = perform_live_search(
                    q,
                    max_results=limit,
                    freshness=freshness,
                    topic=topic or "auto",
                    domains=dom_list,
                    workspace=self.workspace_root,
                )
                data_payload = {"query": q, "results": hits, "fallback": "python"}
                lines.append(f"Web Search Results for {q!r} (fallback):")
                for i, h in enumerate(hits, 1):
                    lines.append(f"[{i}] {h.get('title', '')}")
                    if h.get("url"):
                        lines.append(f"    URL: {h['url']}")
                    lines.append(f"    Source: {h.get('source', 'web')}")
                    if h.get("snippet"):
                        lines.append(f"    Snippet: {h['snippet']}")
                if not hits:
                    lines.append("No results returned.")

            raw_output = "\n".join(lines)
            ok, wrapped, err_code = self._wrap_untrusted_web_output('web_search', f"web_search:{q[:60]}", raw_output)
            if not ok:
                return ActionResult(success=False, output=wrapped, action='web_search', error=err_code)
            return ActionResult(success=True, output=wrapped, action='web_search', data=data_payload)
        except Exception as exc:
            return ActionResult(
                success=False,
                output=f"Error in web_search for '{q}': {exc}",
                action='web_search',
                error=str(exc),
            )

    def verify_link(self, url: str) -> ActionResult:
        """Verify whether an external HTTP(S) URL is reachable with SSRF & taint protection."""
        blocked = self._check_web_residency('verify_link')
        if blocked is not None:
            return blocked

        u = str(url or '').strip()
        if not (u.startswith("http://") or u.startswith("https://")):
            return ActionResult(
                success=False,
                output=f"Invalid URL '{u}'. Must start with http:// or https://",
                action='verify_link',
                error='invalid_url',
            )

        ok, ssrf_reason = self._validate_public_url(u)
        if not ok:
            return ActionResult(
                success=False,
                output=ssrf_reason,
                action='verify_link',
                error='security_violation',
            )

        try:
            from src.services.live_search import invoke_ts_search_cli

            ts_resp = invoke_ts_search_cli("verify_link", {"url": u}, timeout_s=12.0)
            if ts_resp and ts_resp.get("ok") and isinstance(ts_resp.get("result"), dict):
                res_obj = ts_resp["result"]
                if res_obj.get("error") and "SSRF policy" in str(res_obj["error"]):
                    return ActionResult(
                        success=False,
                        output=str(res_obj["error"]),
                        action='verify_link',
                        error='security_violation',
                    )
                raw_lines = [
                    f"Link Verification for {u}:",
                    f"  Reachable    : {bool(res_obj.get('reachable'))}",
                    f"  Status Code  : {res_obj.get('statusCode')}",
                    f"  Final URL    : {res_obj.get('finalUrl', u)}",
                    f"  Content-Type : {res_obj.get('contentType', '') or 'unknown'}",
                    f"  Title        : {res_obj.get('title', '') or '(none)'}",
                    f"  Last-Modified: {res_obj.get('lastModified') or 'unknown'}",
                    f"  Latency      : {res_obj.get('latencyMs', 0)}ms",
                ]
                if res_obj.get("error"):
                    raw_lines.append(f"  Error        : {res_obj['error']}")
                safe_ok, wrapped, err_code = self._wrap_untrusted_web_output('verify_link', f"verify:{u[:80]}", "\n".join(raw_lines))
                if not safe_ok:
                    return ActionResult(success=False, output=wrapped, action='verify_link', error=err_code)
                return ActionResult(success=True, output=wrapped, action='verify_link', data=res_obj)

            # Pure-Python fallback
            import urllib.request
            req = urllib.request.Request(u, method="HEAD", headers={'User-Agent': 'JuliusLinkVerifier/2.0'})
            with urllib.request.urlopen(req, timeout=8) as resp:
                raw_out = f"Link Verification for {u}:\n  Reachable: True\n  Status Code: {resp.status}\n  Final URL: {resp.geturl()}"
            safe_ok, wrapped, err_code = self._wrap_untrusted_web_output('verify_link', f"verify:{u[:80]}", raw_out)
            if not safe_ok:
                return ActionResult(success=False, output=wrapped, action='verify_link', error=err_code)
            return ActionResult(success=True, output=wrapped, action='verify_link')
        except Exception as exc:
            return ActionResult(
                success=False,
                output=f"Error verifying URL '{u}': {exc}",
                action='verify_link',
                error=str(exc),
            )

    def github_inspect(
        self,
        target: str,
        mode: str = "overview",
        path: str = "",
        query: str = "",
    ) -> ActionResult:
        """Inspect a GitHub repository, release feed, raw file, tree, or issues via zero-quota fast paths."""
        blocked = self._check_web_residency('github_inspect')
        if blocked is not None:
            return blocked

        tgt = str(target or '').strip()
        if not tgt:
            return ActionResult(
                success=False,
                output="github_inspect requires a 'target' ('owner/repo' or GitHub URL).",
                action='github_inspect',
                error='invalid_arguments',
            )

        try:
            from src.services.live_search import invoke_ts_search_cli

            payload: dict[str, object] = {"target": tgt}
            if mode:
                payload["mode"] = mode
            if path:
                payload["path"] = path
            if query:
                payload["query"] = query

            ts_resp = invoke_ts_search_cli("github_inspect", payload, timeout_s=15.0)
            if ts_resp and isinstance(ts_resp.get("result"), dict):
                res_obj = ts_resp["result"]
                if res_obj.get("error"):
                    return ActionResult(
                        success=False,
                        output=str(res_obj.get("markdown") or res_obj.get("error")),
                        action='github_inspect',
                        error=str(res_obj.get("error")),
                        data=res_obj,
                    )
                raw_md = str(res_obj.get("markdown") or "")
                safe_ok, wrapped, err_code = self._wrap_untrusted_web_output(
                    'github_inspect',
                    f"github:{res_obj.get('owner', '')}/{res_obj.get('repo', '')}",
                    raw_md,
                )
                if not safe_ok:
                    return ActionResult(success=False, output=wrapped, action='github_inspect', error=err_code)
                return ActionResult(success=True, output=wrapped, action='github_inspect', data=res_obj)

            return ActionResult(
                success=False,
                output=f"GitHub inspector unavailable for '{tgt}'.",
                action='github_inspect',
                error='ts_cli_unavailable',
            )
        except Exception as exc:
            return ActionResult(
                success=False,
                output=f"Error inspecting GitHub '{tgt}': {exc}",
                action='github_inspect',
                error=str(exc),
            )

    def fetch_url(self, url: str, max_chars: int | None = 16000) -> ActionResult:
        """Fetch content from a public web page or API as clean Markdown with SSRF, byte-cap, and taint protection."""
        MAX_RAW_BYTES = 2 * 1024 * 1024  # 2 MiB hard cap
        blocked = self._check_web_residency('fetch_url')
        if blocked is not None:
            return blocked

        try:
            import urllib.request
            import html

            if not (url.startswith("http://") or url.startswith("https://")):
                return ActionResult(
                    success=False,
                    output=f"Invalid URL '{url}'. Must start with http:// or https://",
                    action='fetch_url',
                    error='invalid_url',
                )

            ok, ssrf_reason = self._validate_public_url(url)
            if not ok:
                return ActionResult(
                    success=False,
                    output=ssrf_reason,
                    action='fetch_url',
                    error='security_violation',
                )

            limit = max_chars if max_chars and max_chars > 0 else 16000

            # Prefer TS clean Markdown reader pipeline (llms.txt + local HTML->MD + circuit-broken Jina fallback)
            from src.services.live_search import invoke_ts_search_cli
            ts_resp = invoke_ts_search_cli(
                "read_url",
                {"url": url, "max_chars": limit, "prefer_llms_txt": True},
                timeout_s=15.0,
            )
            if ts_resp and ts_resp.get("ok") and isinstance(ts_resp.get("result"), dict):
                res_obj = ts_resp["result"]
                if not res_obj.get("error"):
                    title = str(res_obj.get("title") or "").strip()
                    src_kind = str(res_obj.get("source") or "local_html")
                    md_body = str(res_obj.get("markdown") or "")
                    header = f"# {title}\nURL: {res_obj.get('finalUrl', url)}\nExtractor: {src_kind}\n\n" if title else f"URL: {res_obj.get('finalUrl', url)}\nExtractor: {src_kind}\n\n"
                    raw_out = f"{header}{md_body}".strip()
                    safe_ok, wrapped, err_code = self._wrap_untrusted_web_output('fetch_url', f"web:{url[:80]}", raw_out)
                    if not safe_ok:
                        return ActionResult(success=False, output=wrapped, action='fetch_url', error=err_code)
                    return ActionResult(success=True, output=wrapped, action='fetch_url', data=res_obj)

            # Pure-Python fallback
            validate_fn = self._validate_public_url

            class _SSRFSafeRedirectHandler(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, req_obj, fp, code, msg, headers, newurl):
                    red_ok, red_reason = validate_fn(newurl)
                    if not red_ok:
                        raise PermissionError(red_reason)
                    return super().redirect_request(req_obj, fp, code, msg, headers, newurl)

            opener = urllib.request.build_opener(_SSRFSafeRedirectHandler())
            req = urllib.request.Request(
                url,
                headers={'User-Agent': 'Julius/2.0 (Engineering Agent)'},
            )
            with opener.open(req, timeout=15) as resp:
                raw_bytes = resp.read(MAX_RAW_BYTES + 1)
                if len(raw_bytes) > MAX_RAW_BYTES:
                    return ActionResult(
                        success=False,
                        output=f"Response exceeded 2 MiB size limit for '{url}'.",
                        action='fetch_url',
                        error='response_too_large',
                    )
                charset = resp.headers.get_content_charset() or 'utf-8'
                text = raw_bytes.decode(charset, errors='replace')

            clean_text = _re_module.sub(r'<script.*?</script>', '', text, flags=_re_module.DOTALL | _re_module.IGNORECASE)
            clean_text = _re_module.sub(r'<style.*?</style>', '', clean_text, flags=_re_module.DOTALL | _re_module.IGNORECASE)
            clean_text = _re_module.sub(r'<[^>]+>', ' ', clean_text)
            clean_text = html.unescape(clean_text)
            clean_text = _re_module.sub(r'[ \t]+', ' ', clean_text)
            clean_text = _re_module.sub(r'\n\s*\n+', '\n\n', clean_text).strip()

            if len(clean_text) > limit:
                clean_text = clean_text[:limit] + f"\n\n[Truncated at {limit} characters]"

            safe_ok, wrapped, err_code = self._wrap_untrusted_web_output('fetch_url', f"web:{url[:80]}", clean_text)
            if not safe_ok:
                return ActionResult(success=False, output=wrapped, action='fetch_url', error=err_code)
            return ActionResult(
                success=True,
                output=wrapped,
                action='fetch_url',
            )
        except PermissionError as exc:
            return ActionResult(
                success=False,
                output=str(exc),
                action='fetch_url',
                error='security_violation',
            )
        except Exception as exc:
            return ActionResult(
                success=False,
                output=f"Error fetching URL '{url}': {exc}",
                action='fetch_url',
                error=str(exc),
            )

    def run_python(self, code: str, timeout: int | None = 30) -> ActionResult:
        """Execute a Python snippet with security policy and sandbox enforcement."""
        t = timeout or 30
        try:
            if not self._host_access_allowed:
                sec_warnings = self._policy.scan_code_security("run_python.py", code)
                if sec_warnings:
                    return ActionResult(
                        success=False,
                        output="\n".join(sec_warnings),
                        action='run_python',
                        error='security_violation',
                    )
                dangerous_py = _re_module.search(
                    r"\b(?:os\.system|os\.popen|ctypes)\b|open\s*\(\s*['\"](?:/etc/|~[/\\]\.ssh|~[/\\]\.aws|[a-zA-Z]:[/\\]Windows)",
                    code,
                )
                if dangerous_py:
                    return ActionResult(
                        success=False,
                        output=f"Blocked unsafe primitive '{dangerous_py.group(0)}' in run_python under sandboxed mode.",
                        action='run_python',
                        error='security_violation',
                    )

                if (
                    DockerSandbox is not None
                    and isinstance(self._sandbox, DockerSandbox)
                    and self._sandbox.is_available()
                ):
                    py_cmd = f"python3 -c {shlex.quote(code)}"
                    s_ok, s_out = self._sandbox.run(py_cmd, timeout=t)
                    return ActionResult(
                        success=s_ok,
                        output=s_out.strip(),
                        action='run_python',
                        error=None if s_ok else 'sandbox_execution_error',
                    )

            proc = subprocess.run(
                [sys.executable, "-c", code],
                cwd=self.workspace_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=t,
                env=self._command_policy.get_sanitized_env(),
            )
            output = proc.stdout
            if proc.stderr:
                output = f"{output}\n[stderr]\n{proc.stderr}" if output else proc.stderr
            if not output.strip():
                output = "(script completed with no output)"

            return ActionResult(
                success=(proc.returncode == 0),
                output=output.strip(),
                action='run_python',
                error=None if proc.returncode == 0 else f"exit_code_{proc.returncode}",
            )
        except subprocess.TimeoutExpired:
            return ActionResult(
                success=False,
                output=f"Python execution timed out after {t}s.",
                action='run_python',
                error='timeout',
            )
        except Exception as exc:
            return ActionResult(
                success=False,
                output=f"Error executing Python code: {exc}",
                action='run_python',
                error=str(exc),
            )

    # ── Canonical Tool Implementations (WS1.1 / WS1.2) ──

    def canonical_tool_search(self, args: dict) -> ActionResult:
        """Fetch deferred tool schemas using ToolSearch."""
        from src.tools import resolve_tool_search
        query = args.get('query', '')
        max_results = int(args.get('max_results', 5))
        xml_result = resolve_tool_search(query, max_results=max_results)
        return ActionResult(
            success=True,
            output=xml_result,
            action='ToolSearch',
            data={"query": query},
        )

    def canonical_ask_user_question(self, args: dict) -> ActionResult:
        """Interactive user prompt supporting options and preview layouts."""
        questions = args.get('questions', [])
        if not questions:
            return ActionResult(success=False, output="No questions provided to AskUserQuestion.", action='AskUserQuestion', error='missing_questions')

        # Format questions for display or bridge
        display_lines = ["Interactive User Questions:"]
        for i, q in enumerate(questions, start=1):
            q_text = q.get('question', '')
            hdr = q.get('header', 'Question')
            opts = [f"• {opt.get('label')}: {opt.get('description')}" for opt in q.get('options', [])]
            display_lines.append(f"\n[{hdr}] {q_text}\n" + "\n".join(opts))

        # Check if bridge hook exists
        if hasattr(self, 'on_ask_user_question') and callable(self.on_ask_user_question):
            answers = self.on_ask_user_question(questions)
            return ActionResult(success=True, output=f"User answered: {answers}", action='AskUserQuestion', data=answers)

        return ActionResult(
            success=True,
            output="\n".join(display_lines),
            action='AskUserQuestion',
            data={"questions": questions},
        )

    def canonical_task_create(self, args: dict) -> ActionResult:
        """Create a task on the planning board."""
        import uuid
        task_id = f"task_{uuid.uuid4().hex[:6]}"
        task_data = {
            "id": task_id,
            "title": args.get("title") or args.get("subject") or args.get("name") or "Untitled task",
            "description": args.get("description", ""),
            "status": "pending",
            "created_at": time.time(),
        }
        self._tasks_board[task_id] = task_data
        return ActionResult(
            success=True,
            output=f"Created task '{task_id}': {task_data['title']}",
            action='TaskCreate',
            data=task_data,
        )

    def canonical_task_get(self, args: dict) -> ActionResult:
        """Get status of a task by ID."""
        task_id = args.get("task_id", "")
        task = self._tasks_board.get(task_id)
        if not task:
            if task_id in self._background_tasks:
                bg = self._background_tasks[task_id]
                return ActionResult(
                    success=True,
                    output=json.dumps({k: v for k, v in bg.items() if k not in ("cancel_event", "thread")}, indent=2),
                    action='TaskGet',
                    data=bg,
                )
            if hasattr(self._shell, "get_detached_status"):
                det = self._shell.get_detached_status(task_id)
                if det.get("status") != "terminated" or det.get("pid"):
                    out = self._shell.read_detached_output(task_id, tail_lines=50) if hasattr(self._shell, "read_detached_output") else ""
                    return ActionResult(
                        success=True,
                        output=f"Detached job '{task_id}' ({det.get('status')}):\n{out}",
                        action='TaskGet',
                        data={**det, "output": out},
                    )
            return ActionResult(success=False, output=f"Task '{task_id}' not found.", action='TaskGet', error='not_found')
        return ActionResult(success=True, output=json.dumps(task, indent=2), action='TaskGet', data=task)

    def canonical_task_wait(self, args: dict) -> ActionResult:
        """Wait for a running background job, task, or detached process to complete."""
        task_id = str(args.get("task_id") or args.get("execution_id") or args.get("id") or "").strip()
        timeout = float(args.get("timeout") or 60.0)

        # If task_id not explicitly given, pick the most recent background task
        if not task_id:
            if self._background_tasks:
                task_id = list(self._background_tasks.keys())[-1]
            elif hasattr(self._shell, "_detached_processes") and self._shell._detached_processes:
                task_id = list(self._shell._detached_processes.keys())[-1]

        if not task_id:
            return ActionResult(
                success=False,
                output="No running background jobs or tasks found to wait for.",
                action='TaskWait',
                error='no_active_tasks'
            )

        # Validate that task_id exists in at least one registry
        task_exists = (
            task_id in self._background_tasks
            or task_id in self._tasks_board
            or (hasattr(self._shell, "_detached_processes") and task_id in self._shell._detached_processes)
        )
        if not task_exists and hasattr(self._shell, "workspace_root"):
            meta_path = os.path.join(self._shell.workspace_root, ".julius", "logs", f"detached_{task_id}.json")
            if os.path.exists(meta_path):
                task_exists = True

        if not task_exists:
            return ActionResult(
                success=False,
                output=f"Task or job '{task_id}' not found.",
                action='TaskWait',
                error='not_found'
            )

        start_time = time.time()
        poll_interval = 0.5

        while time.time() - start_time < timeout:
            # 1. Check self._background_tasks
            if task_id in self._background_tasks:
                task = self._background_tasks[task_id]
                status = task.get("status")
                if status in ("completed", "failed", "stopped", "timed_out"):
                    output = task.get("output", "")
                    succ = task.get("success", status == "completed")
                    dur = round(time.time() - task.get("start_time", start_time), 1)
                    return ActionResult(
                        success=bool(succ),
                        output=f"Background job '{task_id}' finished ({status}) in {dur}s:\n{output}",
                        action='TaskWait',
                        data={"task_id": task_id, "status": status, "output": output, "duration_s": dur}
                    )

            # 2. Check detached process via shell manager
            if hasattr(self._shell, "get_detached_status"):
                det_status = self._shell.get_detached_status(task_id)
                st = det_status.get("status")
                if (det_status.get("pid") is not None or task_id in getattr(self._shell, "_detached_processes", {})) and st in ("completed", "terminated"):
                    out = ""
                    if hasattr(self._shell, "read_detached_output"):
                        out = self._shell.read_detached_output(task_id, tail_lines=200)
                    exit_code = det_status.get("exit_code", 0)
                    dur = round(time.time() - start_time, 1)
                    if task_id in self._background_tasks:
                        self._background_tasks[task_id]["status"] = st
                        self._background_tasks[task_id]["output"] = out
                        self._background_tasks[task_id]["success"] = (exit_code == 0)
                    return ActionResult(
                        success=(exit_code == 0),
                        output=f"Detached process '{task_id}' exited with code {exit_code} ({st}) in {dur}s:\n{out}",
                        action='TaskWait',
                        data={"task_id": task_id, "status": st, "exit_code": exit_code, "output": out, "duration_s": dur}
                    )

            # 3. Check planning task board
            if task_id in self._tasks_board:
                tb_task = self._tasks_board[task_id]
                if tb_task.get("status") in ("completed", "failed"):
                    return ActionResult(
                        success=(tb_task.get("status") == "completed"),
                        output=f"Task '{task_id}' finished ({tb_task.get('status')}):\n{tb_task.get('result', '')}",
                        action='TaskWait',
                        data=tb_task
                    )

            time.sleep(poll_interval)

        # Timed out waiting
        elapsed = round(time.time() - start_time, 1)
        curr_out = ""
        if hasattr(self._shell, "read_detached_output"):
            curr_out = self._shell.read_detached_output(task_id, tail_lines=50)
        return ActionResult(
            success=True,
            output=f"Job '{task_id}' is still running after {elapsed}s (timeout reached). Latest output:\n{curr_out}",
            action='TaskWait',
            data={"task_id": task_id, "status": "running", "elapsed_s": elapsed, "partial_output": curr_out}
        )

    def canonical_task_update(self, args: dict) -> ActionResult:
        """Update a task's status on the planning board."""
        task_id = args.get("task_id", "")
        task = self._tasks_board.get(task_id)
        if not task:
            return ActionResult(success=False, output=f"Task '{task_id}' not found.", action='TaskUpdate', error='not_found')
        new_status = args.get("status", task["status"])
        task["status"] = new_status
        if "result" in args:
            task["result"] = args["result"]
        task["updated_at"] = time.time()
        return ActionResult(
            success=True,
            output=f"Updated task '{task_id}' status to '{new_status}'.",
            action='TaskUpdate',
            data=task,
        )

    def canonical_task_list(self, args: dict) -> ActionResult:
        """List tasks on the planning board."""
        status_filter = args.get("status")
        tasks = list(self._tasks_board.values())
        if status_filter:
            tasks = [t for t in tasks if t.get("status") == status_filter]
        if not tasks:
            return ActionResult(success=True, output="No tasks on the task board.", action='TaskList', data=[])
        lines = [f"Task Board ({len(tasks)} tasks):"]
        for t in tasks:
            icon = {'completed': '[x]', 'in_progress': '[>]', 'pending': '[ ]', 'failed': '[!]'}.get(t.get('status'), '[?]')
            lines.append(f"  {icon} {t['id']}: {t['title']} ({t.get('status')})")
        return ActionResult(success=True, output="\n".join(lines), action='TaskList', data=tasks)

    def canonical_task_stop(self, args: dict) -> ActionResult:
        """Stop an active task or background job."""
        task_id = args.get("task_id", "")
        if task_id in self._background_tasks:
            task = self._background_tasks[task_id]
            task["status"] = "stopped"
            # Phase 3: signal cancellation hook so the runner can exit early
            cancel_ev = task.get("cancel_event")
            if cancel_ev is not None:
                cancel_ev.set()
            return ActionResult(success=True, output=f"Stopped background process '{task_id}'.", action='TaskStop')
        if task_id in self._tasks_board:
            self._tasks_board[task_id]["status"] = "failed"
            self._tasks_board[task_id]["result"] = "Stopped by user/agent."
            return ActionResult(success=True, output=f"Marked task '{task_id}' as stopped.", action='TaskStop')
        return ActionResult(success=False, output=f"Task or background process '{task_id}' not found.", action='TaskStop', error='not_found')

    def canonical_enter_worktree(self, args: dict) -> ActionResult:
        """Create and enter an isolated git worktree branch."""
        try:
            from src.vcs.worktree_manager import VirtualWorktreeManager
            wt_manager = VirtualWorktreeManager(self.workspace_root)
            branch = args.get("branch_name", "main")
            txn = wt_manager.create_transaction(base_branch=branch)
            self._current_worktree_txn = txn
            return ActionResult(
                success=True,
                output=f"Created isolated worktree at '{txn.worktree_path}' on branch '{txn.target_branch}'.",
                action='EnterWorktree',
                data={"txn_id": txn.txn_id, "path": str(txn.worktree_path)},
            )
        except Exception as exc:
            return ActionResult(success=False, output=f"Failed to enter worktree: {exc}", action='EnterWorktree', error=str(exc))

    def canonical_exit_worktree(self, args: dict) -> ActionResult:
        """Exit and clean up or commit the current worktree."""
        if not self._current_worktree_txn:
            return ActionResult(success=True, output="No active worktree to exit.", action='ExitWorktree')
        try:
            from src.vcs.worktree_manager import VirtualWorktreeManager
            wt_manager = VirtualWorktreeManager(self.workspace_root)
            discard = args.get("discard_changes", False)
            if discard:
                wt_manager.rollback_transaction(self._current_worktree_txn)
                msg = f"Discarded and removed worktree '{self._current_worktree_txn.txn_id}'."
            else:
                wt_manager.commit_transaction(self._current_worktree_txn, commit_message="Worktree task changes")
                msg = f"Committed and merged worktree '{self._current_worktree_txn.txn_id}'."
            self._current_worktree_txn = None
            return ActionResult(success=True, output=msg, action='ExitWorktree')
        except Exception as exc:
            return ActionResult(success=False, output=f"Error exiting worktree: {exc}", action='ExitWorktree', error=str(exc))

    def canonical_schedule_wakeup(self, args: dict) -> ActionResult:
        """Enforce prompt-cache TTL alignment on dynamic loop wakeups."""
        from src.context import AgentContextManager
        delay = float(args.get("delaySeconds", 60.0))
        prompt = args.get("prompt", "")
        reason = args.get("reason", "Loop wakeup")
        stop = args.get("stop", False)

        if stop:
            return ActionResult(success=True, output="Dynamic loop stopped.", action='ScheduleWakeup', data={"stopped": True})

        ctx = AgentContextManager()
        rec_delay, rec_reason = ctx.recommend_pacing_delay(delay)
        return ActionResult(
            success=True,
            output=f"Scheduled wakeup in {rec_delay:.1f}s ({rec_reason}): {reason}",
            action='ScheduleWakeup',
            data={"delaySeconds": rec_delay, "reason": rec_reason, "prompt": prompt},
        )

    def canonical_notebook_edit(self, args: dict) -> ActionResult:
        """Edit or insert cells into a Jupyter Notebook."""
        try:
            nb_path = args.get("notebook_path", "")
            plan_err = self._check_plan_mode_restriction('notebook_edit', nb_path)
            if plan_err:
                return plan_err
            resolved = self._resolve_path(nb_path)
            cell_idx = int(args.get("cell_number", 0))
            new_source = args.get("new_source", "")
            cell_type = args.get("cell_type", "code")
            mode = args.get("edit_mode", "replace")

            nb_file = Path(resolved)
            if not nb_file.exists():
                return ActionResult(success=False, output=f"Notebook '{nb_path}' not found.", action='NotebookEdit', error='not_found')

            nb_data = json.loads(nb_file.read_text(encoding='utf-8'))
            cells = nb_data.get("cells", [])

            if mode == "replace":
                if 0 <= cell_idx < len(cells):
                    cells[cell_idx]["source"] = new_source
                    cells[cell_idx]["cell_type"] = cell_type
                else:
                    return ActionResult(success=False, output=f"Cell index {cell_idx} out of range (0..{len(cells)-1}).", action='NotebookEdit', error='index_error')
            elif mode == "insert_before":
                new_cell = {"cell_type": cell_type, "metadata": {}, "source": new_source, "outputs": [], "execution_count": None}
                cells.insert(max(0, cell_idx), new_cell)
            elif mode == "insert_after":
                new_cell = {"cell_type": cell_type, "metadata": {}, "source": new_source, "outputs": [], "execution_count": None}
                cells.insert(min(len(cells), cell_idx + 1), new_cell)
            elif mode == "delete":
                if 0 <= cell_idx < len(cells):
                    cells.pop(cell_idx)

            nb_data["cells"] = cells
            nb_file.write_text(json.dumps(nb_data, indent=1), encoding='utf-8')
            return ActionResult(success=True, output=f"Successfully edited cell {cell_idx} in notebook '{nb_path}' (mode: {mode}).", action='NotebookEdit')
        except Exception as exc:
            return ActionResult(success=False, output=f"Error in NotebookEdit: {exc}", action='NotebookEdit', error=str(exc))

    def canonical_report_findings(self, args: dict) -> ActionResult:
        """Format and validate structured code-review findings."""
        findings = args.get("findings", [])
        level = args.get("level", "medium")
        if not findings:
            return ActionResult(success=True, output=f"No findings reported (review level: {level}).", action='ReportFindings', data=[])
        lines = [f"Code Review Findings ({len(findings)} issues, level: {level}):"]
        for i, f in enumerate(findings, start=1):
            file_loc = f"{f.get('file')}:{f.get('line', '?')}"
            summary = f.get('summary', '')
            cat = f.get('category', 'general')
            lines.append(f"  {i}. [{cat}] {file_loc} — {summary}")
        return ActionResult(success=True, output="\n".join(lines), action='ReportFindings', data=findings)

    def canonical_agent(self, args: dict) -> ActionResult:
        """Launch an isolated subagent or in-process fork."""
        from src.coordinator.workflow_engine import WorkflowEngine
        engine = WorkflowEngine(workspace_root=self.workspace_root)
        res = engine.run_subagent(
            prompt=args.get("prompt", ""),
            description=args.get("description", "subagent task"),
            subagent_type=args.get("subagent_type", "general-purpose"),
            isolation=args.get("isolation"),
            model=args.get("model"),
            effort=args.get("effort"),
        )
        return ActionResult(
            success=res.success,
            output=res.conclusion,
            action="Agent",
            data={"subagent_id": res.subagent_id, "duration_s": res.duration_s, "worktree": res.worktree_path},
        )

    def canonical_workflow(self, args: dict) -> ActionResult:
        """Execute a deterministic workflow script."""
        from src.coordinator.workflow_engine import WorkflowEngine
        engine = WorkflowEngine(workspace_root=self.workspace_root)
        script = args.get("script", "")
        name = args.get("name")
        wf_args = args.get("args")
        res = engine.execute_workflow(script=script, name=name, args=wf_args)
        return ActionResult(
            success=res.success,
            output=f"Workflow '{res.name}': {res.output}" if res.success else f"Workflow error: {res.error}",
            action="Workflow",
            data={"phases": res.phases_completed, "agent_calls": res.agent_calls_count, "duration_s": res.duration_s},
        )

    def get_subagent_policy(self) -> dict[str, str]:
        """Anti-recursion and anti-stall policy for child subagents."""
        return {
            "subagent": "deny",
            "question": "deny",
            "ask_human": "deny",
        }

    def canonical_subagent(self, payload: Any) -> dict[str, Any]:
        """
        Execute an autonomous subagent for 'general' or 'explore' tasks.
        Enforces:
        - Defensive validation: payload must be dict; safely coerce strings.
        - Validation: 'agent' must be 'general' or 'explore'.
        - Validation: 'prompt' must not be empty or whitespace-only.
        - Child session recording in WorkingStateManager with parent_id.
        - Anti-recursion policy enforcement ({"subagent": "deny", "question": "deny"}).
        - Clean synthesized output without leaking raw step transcripts.
        """
        if not isinstance(payload, dict):
            return {
                "status": "error",
                "error": f"Invalid payload: expected dict mapping, got {type(payload).__name__}.",
            }

        raw_agent = payload.get("agent") or payload.get("subagent_type")
        raw_prompt = payload.get("prompt")
        raw_desc = payload.get("description")

        agent_type = (
            str(raw_agent).strip().lower()
            if raw_agent is not None and not isinstance(raw_agent, (list, dict, set, tuple))
            else ""
        )
        prompt = (
            str(raw_prompt).strip()
            if raw_prompt is not None and not isinstance(raw_prompt, (list, dict, set, tuple))
            else ""
        )
        desc_str = (
            str(raw_desc).strip()
            if raw_desc is not None and not isinstance(raw_desc, (list, dict, set, tuple))
            else ""
        )
        description = desc_str or f"{agent_type or 'subagent'} task"

        # 1. Validate prompt
        if not prompt:
            return {
                "status": "error",
                "error": "Subagent prompt cannot be empty or whitespace only.",
            }

        # 2. Validate agent type
        if agent_type not in ("general", "explore"):
            return {
                "status": "error",
                "error": f"Invalid subagent type '{agent_type}'. Permitted types are 'general' and 'explore'.",
            }

        # 3. Resolve parent_id and generate unique session_id
        parent_id = None
        if payload.get("parent_id"):
            parent_id = str(payload["parent_id"]).strip()
        elif getattr(self, "current_task_id", None):
            parent_id = str(self.current_task_id)
        elif getattr(self, "_current_action_id", None):
            parent_id = str(self._current_action_id)

        session_id = f"sub_{uuid.uuid4().hex[:12]}"

        # 4. Record child session in WorkingStateManager
        from src.memory.working_state import TaskWorkingState, WorkingStateManager
        ws_mgr = getattr(self, "working_state_mgr", None)
        if ws_mgr is None:
            try:
                ws_mgr = WorkingStateManager(self.workspace_root)
            except Exception:
                ws_mgr = None

        if ws_mgr is not None:
            try:
                child_state = TaskWorkingState(
                    task_id=session_id,
                    project_id=parent_id or "default_project",
                    goal=prompt,
                    current_plan=description,
                    parent_id=parent_id,
                    status="in_progress",
                    last_updated=time.time(),
                )
                ws_mgr.save_working_state(child_state)
            except Exception as ws_err:
                logger.warning("Failed to record child session in WorkingStateManager: %s", ws_err)

        # 5. Execute subagent task
        output = ""
        status = "completed"
        try:
            if agent_type == "explore":
                output = self._execute_explore_subagent(prompt, description)
            else:
                output = self._execute_general_subagent(prompt, description, session_id)
        except Exception as exc:
            status = "failed"
            output = f"Subagent execution failed: {exc}"

        # 6. Terminal state update in WorkingStateManager
        if ws_mgr is not None:
            try:
                if status == "completed":
                    ws_mgr.mark_completed(session_id, summary=output[:500])
                else:
                    st = ws_mgr.get_working_state(session_id)
                    if st:
                        st.status = "failed"
                        st.blockers.append(output[:500])
                        ws_mgr.save_working_state(st)
            except Exception:
                pass

        return {
            "session_id": session_id,
            "status": status,
            "output": output,
        }

    def _execute_explore_subagent(self, prompt: str, description: str) -> str:
        """Execute genuine multi-file read-only search and inspection across workspace."""
        ws = Path(self.workspace_root).resolve()

        # 1. Determine directory scope if specified (e.g., 'in src/', 'under tests/')
        target_dir = ws
        scope_match = _re_module.search(r"\b(?:in|under)\s+([a-zA-Z0-9_\-\./\\]+)", prompt, _re_module.IGNORECASE)
        if scope_match:
            _scope_norm = scope_match.group(1).replace("\\", "/").rstrip("/")
            candidate = (ws / _scope_norm).resolve()
            if candidate.exists() and candidate.is_dir() and (ws == candidate or ws in candidate.parents):
                target_dir = candidate

        # 2. Extract search terms & regex patterns
        stop_words = {
            "find", "all", "in", "the", "for", "defining", "defined", "definition", "definitions",
            "where", "search", "show", "get", "files", "file", "codebase", "workspace", "scan",
            "locate", "check", "report", "status", "project", "repo", "with", "and", "or", "of",
            "to", "is", "are", "class", "classes", "def", "function", "functions", "method",
            "methods", "src", "tests", "test", "dir", "directory", "folder", "implementation", "implementing",
        }
        if scope_match:
            for p in scope_match.group(1).replace("\\", "/").rstrip("/").lower().split("/"):
                if p:
                    stop_words.add(p)

        terms: list[str] = []
        for sym in _re_module.findall(r"(?:where|how)\s+([a-zA-Z0-9_]+)\s+is\s+defined", prompt, _re_module.IGNORECASE):
            terms.append(f"class {sym}")
            terms.append(f"def {sym}")
            terms.append(sym)
        for q in _re_module.findall(r"['\"]([^'\"]+)['\"]", prompt):
            if q.strip():
                terms.append(q.strip())
        for fn in _re_module.findall(r"(?:def|function|defining)\s+([a-zA-Z0-9_]+)", prompt):
            terms.append(f"def {fn}")
            terms.append(fn)
        for call in _re_module.findall(r"\b([a-zA-Z0-9_]+)\(\)", prompt):
            if call not in ("def", "in", "for", "if", "and", "or"):
                terms.append(f"def {call}")
                terms.append(call)
        for cls in _re_module.findall(r"\b(?:class)\s+([a-zA-Z0-9_]+)", prompt):
            terms.append(f"class {cls}")

        for w in _re_module.findall(r"[a-zA-Z0-9_\-\.]+", prompt.lower()):
            if len(w) > 2 and w not in stop_words and w not in terms:
                terms.append(w)

        # 3. Perform inspection across target directory
        ignore_parts = {".git", "__pycache__", "node_modules", ".venv", "venv", "dist", "build", ".pytest_cache", ".julius"}
        valid_exts = {".py", ".ts", ".tsx", ".js", ".json", ".md", ".yaml", ".yml", ".toml", ".sh"}

        matches_by_file: dict[str, list[tuple[int, str]]] = {}
        files_scanned = 0
        max_files = 300
        max_matches = 25

        for path in target_dir.rglob("*"):
            if not path.is_file():
                continue
            if any(part in ignore_parts for part in path.parts):
                continue
            if path.suffix not in valid_exts and not any(part in ("bin", "scripts") for part in path.parts):
                continue

            files_scanned += 1
            if files_scanned > max_files:
                break

            try:
                rel_p = path.relative_to(ws).as_posix()
            except ValueError:
                rel_p = path.as_posix()

            if not terms:
                if path.name in ("package.json", "pyproject.toml", "README.md", "PROJECT.md", "setup.py", "Cargo.toml"):
                    matches_by_file[rel_p] = [(1, f"Project manifest: {path.name}")]
                continue

            try:
                content = path.read_text(encoding="utf-8", errors="ignore")
                for term in terms:
                    pattern = rf"\b{_re_module.escape(term)}\b" if term.isalnum() else _re_module.escape(term)
                    if _re_module.search(pattern, content, _re_module.IGNORECASE):
                        for line_no, line in enumerate(content.splitlines(), start=1):
                            if _re_module.search(pattern, line, _re_module.IGNORECASE):
                                line_preview = line.strip()[:100]
                                if rel_p not in matches_by_file:
                                    matches_by_file[rel_p] = []
                                matches_by_file[rel_p].append((line_no, line_preview))
                                if len(matches_by_file[rel_p]) >= 3:
                                    break
                        if sum(len(v) for v in matches_by_file.values()) >= max_matches:
                            break
            except Exception:
                continue

            if sum(len(v) for v in matches_by_file.values()) >= max_matches:
                break

        # 4. Structured Synthesis with prioritized ranking
        def match_priority(item: tuple[str, list[tuple[int, str]]]) -> tuple[int, str]:
            fname, occs = item
            has_def = any("def " in text or "class " in text for _, text in occs)
            has_name = any(t.lower() in fname.lower() for t in terms)
            score = 0
            if has_def and has_name:
                score = -3
            elif has_def:
                score = -2
            elif has_name:
                score = -1
            return (score, fname)

        sorted_matches = dict(sorted(matches_by_file.items(), key=match_priority))
        total_matches = sum(len(v) for v in sorted_matches.values())
        scope_desc = f"{target_dir.relative_to(ws)}" if target_dir != ws else "workspace"

        if sorted_matches:
            lines = [
                f"Codebase exploration complete for '{description}'.",
                f"Query: '{prompt}' (Scope: {scope_desc}, scanned {files_scanned} files, {total_matches} matches found):",
            ]
            for fpath, occurrences in list(sorted_matches.items())[:10]:
                for lno, text in occurrences[:2]:
                    lines.append(f"  - {fpath}:{lno} → {text}")
            if len(sorted_matches) > 10:
                lines.append(f"  ... and {len(sorted_matches) - 10} more files.")
            return "\n".join(lines)
        else:
            return f"Codebase exploration completed for '{description}'. Scanned {files_scanned} files across {scope_desc} for '{prompt}'. No matching definitions or references found."

    def _execute_general_subagent(self, prompt: str, description: str, session_id: str) -> str:
        """Execute autonomous general subagent task through bound LLM runner with anti-recursion enforcement."""
        sub_policy = self.get_subagent_policy()
        if sub_policy.get("subagent") != "deny" or sub_policy.get("question") != "deny":
            raise RuntimeError("Anti-recursion policy violation: subagents must deny subagent and question.")

        runner = getattr(self, "_subagent_runner", None)
        if not callable(runner):
            raise RuntimeError(
                f"General subagent '{description}' cannot execute without a bound LLM runner (not_implemented)."
            )

        from src.coordinator.workflow_engine import WorkflowEngine
        engine = WorkflowEngine(workspace_root=self.workspace_root)
        res = engine.run_subagent(
            prompt=prompt,
            description=description,
            subagent_type="general-purpose",
            execute_inline=runner,
        )
        return res.conclusion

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
        """Capture screenshot of user's desktop display and inspect active window."""
        try:
            from src.perception.desktop_capture import get_desktop_engine
            engine = get_desktop_engine()
            res = engine.capture_screen(save_to_disk=save_to_disk)
            if not res.success:
                return ActionResult(success=False, output=f"Failed to capture screen: {res.error}", action='capture_screen', error=res.error)

            win_desc = f"Active Window: {res.active_window.app_name} — '{res.active_window.window_title}'" if res.active_window else "Active Window: Unknown"
            output = f"Desktop screenshot captured successfully ({res.width}x{res.height}).\n{win_desc}\nSaved to: {res.file_path}"
            return ActionResult(
                success=True,
                output=output,
                action='capture_screen',
                data={
                    "file_path": res.file_path,
                    "width": res.width,
                    "height": res.height,
                    "active_window": res.active_window.__dict__ if res.active_window else None,
                },
            )
        except Exception as exc:
            return ActionResult(success=False, output=f"Error in capture_screen: {exc}", action='capture_screen', error=str(exc))

    def get_active_window(self) -> ActionResult:
        """Inspect the current frontmost application and window title."""
        try:
            from src.perception.desktop_capture import get_desktop_engine
            win = get_desktop_engine().get_active_window()
            output = f"Frontmost Application: {win.app_name}\nWindow Title: '{win.window_title}'\nPID: {win.pid or 'N/A'}"
            return ActionResult(
                success=True,
                output=output,
                action='get_active_window',
                data=win.__dict__,
            )
        except Exception as exc:
            return ActionResult(success=False, output=f"Error inspecting active window: {exc}", action='get_active_window', error=str(exc))

    def get_system_vitals(self) -> ActionResult:
        """Collect live OS, CPU, RAM, disk, and battery telemetry."""
        try:
            from src.services.system_controller import get_system_controller
            vitals = get_system_controller().get_system_vitals()
            return ActionResult(
                success=True,
                output=f"System Vitals:\n{vitals.format_summary()}\nOS: {vitals.os_name} {vitals.os_release} ({vitals.hostname})",
                action='get_system_vitals',
                data=vitals.to_dict(),
            )
        except Exception as exc:
            return ActionResult(success=False, output=f"Error collecting system vitals: {exc}", action='get_system_vitals', error=str(exc))

    def send_system_notification(self, title: str, message: str, sound: bool = True) -> ActionResult:
        """Deliver a native desktop operating system notification banner."""
        try:
            from src.services.system_controller import get_system_controller
            ok = get_system_controller().send_notification(title=title, message=message, sound=sound)
            return ActionResult(
                success=ok,
                output=f"Sent desktop notification: '{title}'" if ok else f"Failed to deliver desktop notification: '{title}'",
                action='send_system_notification',
            )
        except Exception as exc:
            return ActionResult(success=False, output=f"Error sending notification: {exc}", action='send_system_notification', error=str(exc))

    def manage_clipboard(self, action: str = "read", text: str = "") -> ActionResult:
        """Read or write text from/to native system clipboard."""
        try:
            from src.services.system_controller import get_system_controller
            ctrl = get_system_controller()
            act = action.lower().strip()
            if act == "read":
                content = ctrl.read_clipboard()
                return ActionResult(success=True, output=f"Clipboard content ({len(content)} chars):\n{content}", action='manage_clipboard', data={"content": content})
            elif act == "write":
                ok = ctrl.write_clipboard(text)
                return ActionResult(success=ok, output=f"Copied {len(text)} characters to clipboard.", action='manage_clipboard')
            else:
                return ActionResult(success=False, output=f"Unsupported clipboard action: {action}. Use 'read' or 'write'.", action='manage_clipboard', error='invalid_action')
        except Exception as exc:
            return ActionResult(success=False, output=f"Error managing clipboard: {exc}", action='manage_clipboard', error=str(exc))

    def app_control(self, action: str, app_name: str = "") -> ActionResult:
        """Launch, focus, list, or quit desktop applications."""
        try:
            from src.services.system_controller import get_system_controller
            ctrl = get_system_controller()
            act = action.lower().strip()
            if act in ("list", "running"):
                apps = ctrl.list_running_apps()
                lines = [f"Running Applications ({len(apps)}):"]
                for a in apps[:30]:
                    lines.append(f"  • {a['name']} (PID: {a.get('pid', 'N/A')})")
                return ActionResult(success=True, output="\n".join(lines), action='app_control', data=apps)
            else:
                if not app_name:
                    return ActionResult(success=False, output=f"app_name is required for action '{action}'.", action='app_control', error='missing_app_name')
                ok, msg = ctrl.control_app(action, app_name)
                return ActionResult(success=ok, output=msg, action='app_control')
        except Exception as exc:
            return ActionResult(success=False, output=f"Error in app_control: {exc}", action='app_control', error=str(exc))

    def run_teamwork(self, goal: str, personas: list[str] | None = None) -> ActionResult:
        """Deploy a specialized multi-agent squad (Architect, Developer, Security Auditor, Verifier)."""
        try:
            from src.coordinator.agent_teamwork import get_teamwork_dispatcher
            dispatcher = get_teamwork_dispatcher()
            report = dispatcher.execute_mission(goal=goal, personas=personas)
            return ActionResult(
                success=report.success,
                output=report.format_markdown(),
                action='run_teamwork',
                data=report.to_dict(),
            )
        except Exception as exc:
            return ActionResult(success=False, output=f"Error executing teamwork swarm: {exc}", action='run_teamwork', error=str(exc))

    def generate_image(self, prompt: str, output_path: str = "") -> ActionResult:
        """Generate an image (requires external image-generation provider integration)."""
        return ActionResult(
            success=False,
            output="Image generation is not configured in ActionExecutor (not_implemented).",
            action='generate_image',
            error='not_implemented',
        )

    def analyze_image(self, image_path: str, prompt: str = "Analyze this image") -> ActionResult:
        """Inspect image (requires multimodal vision model call via WebAgent/Router)."""
        try:
            resolved = self._resolve_path(image_path, mode="read")
            if not Path(resolved).exists():
                return ActionResult(success=False, output=f"Image file not found: {image_path}", action='analyze_image', error='not_found')
            return ActionResult(
                success=False,
                output="Direct image analysis is not implemented in ActionExecutor; attach the image to a multimodal turn (not_implemented).",
                action='analyze_image',
                error='not_implemented',
            )
        except Exception as exc:
            return ActionResult(success=False, output=f"Error analyzing image: {exc}", action='analyze_image', error=str(exc))

    # ── Dispatch ──────────────────────────────────────────────────

    def execute(self, action: str, args: dict) -> ActionResult:
        """Dispatch an action by name to the appropriate method."""
        # WS2.1 Central Policy Engine Gate
        if hasattr(self, '_policy_engine') and self._policy_engine:
            target_path = args.get('path') or args.get('file') or args.get('file_path')
            role_eval = self.user_role if self.user_role not in ('user', 'normal') else 'developer'
            if self._host_access_allowed:
                role_eval = 'admin'
            canonical_to_policy = {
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
            policy_action = canonical_to_policy.get(action, action)
            decision = self._policy_engine.evaluate(
                action=policy_action,
                target_path=target_path,
                role=role_eval,
                actor=f"user_{self.user_id}" if self.user_id else "agent",
                details=args,
            )
            if decision.status == "denied":
                return ActionResult(
                    success=False,
                    output=f"Operation blocked by central security policy: {decision.reason}",
                    action=action,
                    error="policy_violation",
                )
            if decision.status == "needs_approval":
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
                        )
                else:
                    return ActionResult(
                        success=False,
                        output=f"Operation '{action}' requires interactive human approval ({decision.rule}).",
                        action=action,
                        error="approval_required",
                    )

        if getattr(self, "mode", "auto") == "plan" and action in (
            'write_file', 'edit_file', 'multi_edit', 'delete_file', 'remove_file',
            'Write', 'Edit', 'write', 'edit', 'NotebookEdit', 'notebook_edit'
        ):
            target_path = args.get('file_path') or args.get('path') or args.get('file') or args.get('notebook_path') or ''
            plan_err = self._check_plan_mode_restriction(action, target_path)
            if plan_err:
                return plan_err

        dispatch = {
            # Canonical Tool Mappings
            'Read': lambda: self.read_file(
                args.get('file_path') or args.get('path', ''),
                args.get('offset') or args.get('start_line'),
                (args.get('offset', 1) + args.get('limit', 2000) - 1) if args.get('limit') else args.get('end_line'),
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
                args.get('start_line'),
                args.get('end_line'),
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

        handler = dispatch.get(action)
        if handler is None:
            if action.startswith("link."):
                handler = lambda: self._execute_connector_action(action, args)
            elif action.startswith("mcp."):
                handler = lambda: self._execute_mcp_action(action, args)
        if handler is None:
            return ActionResult(
                success=False,
                output=f"Unknown action '{action}'. Valid actions: {', '.join(sorted(dispatch.keys()))}",
                action=action,
                error='unknown_action',
            )

        self._active_action_name = action
        self._active_action_args = args
        self._active_action_start = time.time()
        try:
            res = handler()
        except Exception as exc:
            res = ActionResult(
                success=False,
                output=f'Action {action} failed: {exc}',
                action=action,
                error=str(exc),
            )
        finally:
            self._active_action_name = None
            self._active_action_args = {}
            self._active_action_start = 0.0

        if hasattr(self, '_cryptographic_audit') and self._cryptographic_audit:
            try:
                self._cryptographic_audit.append_entry(
                    actor=f"user_{self.user_id}" if self.user_id else "agent",
                    action=action,
                    decision="allowed" if res.success else "failed",
                    policy_rule=getattr(decision, "rule", "standard") if 'decision' in locals() else "standard",
                    payload=args,
                )
            except Exception as e:
                logger.warning(f"Failed to append to cryptographic audit ledger: {e}")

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
