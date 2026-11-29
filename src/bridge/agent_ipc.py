#!/usr/bin/env python3
"""High-Performance NDJSON IPC Transport for Julius TypeScript TUI.

Thin stdio framing layer delegating all agent lifecycle, command routing,
model switching, telemetry, and security checks to :class:`AgentController`.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import sys
import threading
import time
from typing import Any, Dict, List, Optional

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

PROJECT_ROOT = Path(_REPO_ROOT)

# Save the real stdout stream exclusively for NDJSON messages
_REAL_STDOUT = sys.stdout

from src.bootstrap.runtime import bootstrap_runtime, load_layered_env  # noqa: E402
from src.config_manager import ConfigManager  # noqa: E402

_IPC_STARTUP_ENV = load_layered_env(inject_environ=True)

if hasattr(_REAL_STDOUT, "reconfigure"):
    try:
        _REAL_STDOUT.reconfigure(encoding="utf-8", errors="replace", newline="\n")
    except Exception:
        pass
if hasattr(sys.stdin, "reconfigure"):
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
if hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
sys.stdout = sys.stderr

_log_formatter = logging.Formatter("[%(asctime)s] [Python-IPC] %(levelname)s: %(message)s")
_stderr_handler = logging.StreamHandler(sys.stderr)
_stderr_handler.setFormatter(_log_formatter)
_stderr_handler.setLevel(logging.INFO)
root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)
root_logger.addHandler(_stderr_handler)

_SHUTDOWN_CALLBACK: Optional[Any] = None


def _setup_workspace_logging(workspace_dir: str) -> None:
    """Set up workspace-scoped log file and PID tracking for this instance."""
    import atexit
    import hashlib
    import signal

    ws_resolved = str(Path(workspace_dir).resolve())
    ws_hash = hashlib.sha1(os.path.normcase(ws_resolved).encode("utf-8")).hexdigest()[:12]

    log_dir = Path.home() / ".julius" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    ipc_log_file = log_dir / f"agent_ipc_{ws_hash}.log"

    file_handler = logging.FileHandler(str(ipc_log_file), encoding="utf-8")
    file_handler.setFormatter(_log_formatter)
    file_handler.setLevel(logging.INFO)
    root_logger.addHandler(file_handler)

    run_dir = Path.home() / ".julius" / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    pid_file = run_dir / f"{ws_hash}.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")

    def _remove_pid_file() -> None:
        try:
            if pid_file.exists() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_file.unlink(missing_ok=True)
        except Exception:
            pass

    atexit.register(_remove_pid_file)

    def _sigterm_handler(signum, frame) -> None:
        if callable(_SHUTDOWN_CALLBACK):
            try:
                _SHUTDOWN_CALLBACK()
                return
            except Exception:
                pass
        raise SystemExit(0)

    if threading.current_thread() is threading.main_thread():
        for sig_name in ("SIGTERM", "SIGBREAK"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                try:
                    signal.signal(sig, _sigterm_handler)
                except (ValueError, OSError, AttributeError):
                    pass

    root_logger.info(
        f"IPC Bridge started | workspace={ws_resolved} | pid={os.getpid()} | log={ipc_log_file}"
    )


logger = logging.getLogger("agent_ipc")

from src.agent_config import AgentConfig, get_default_provider  # noqa: E402
from src.constants.defaults import DEFAULT_MAX_CONTEXT_TOKENS  # noqa: E402
from src.providers import ProviderRouter, create_default_router  # noqa: E402
from src.runtime.controller import AgentController  # noqa: E402
from src.security.context import SecurityContext  # noqa: E402
from src.telemetry.token_service import TokenService  # noqa: E402
from src.tui.config import load_config, save_config  # noqa: E402
from src.tui.event_bridge import EventBridge  # noqa: E402
from src.tui.state import SessionState  # noqa: E402
from src.web_agent import WebAgent  # noqa: E402


def send_ipc_message(msg_type: str, **payload: Any) -> None:
    """Send a strictly framed single-line JSON event to TypeScript frontend."""
    message = {"type": msg_type, **payload}
    line = json.dumps(message, ensure_ascii=False)
    try:
        _REAL_STDOUT.write(line + "\n")
        _REAL_STDOUT.flush()
    except (BrokenPipeError, OSError):
        if callable(_SHUTDOWN_CALLBACK):
            try:
                _SHUTDOWN_CALLBACK()
            except Exception:
                pass


class AgentIPCServer:
    """Thin NDJSON stdio transport delegating execution/control to AgentController."""

    def __init__(self, workspace_dir: str = ".", initial_model: Optional[str] = None, accept_mode: bool = False):
        boot_ctx = bootstrap_runtime(workspace=workspace_dir, inject_environ=True, ensure_stdio=False)
        self.workspace_dir = str(boot_ctx.workspace)
        self.config_manager: ConfigManager = boot_ctx.config_manager
        try:
            from src.settings import get_settings
            get_settings(self.workspace_dir, refresh=True)
        except Exception as exc:
            logging.getLogger(__name__).debug("Settings refresh skipped during IPC init: %s", exc)

        self.app_config = load_config()
        sec_ctx = SecurityContext.for_local_cli(
            self.workspace_dir,
            accept_mode_allowed=bool(accept_mode),
            mode="accept" if accept_mode else "auto",
            session_id="ipc_session",
        )
        self.session_state = SessionState()
        self.event_bridge = EventBridge(
            self.session_state,
            self._on_bridge_message,
            self._on_status_update,
        )
        chosen_model = initial_model or self.app_config.model or get_default_provider()
        self.controller = AgentController(
            workspace=self.workspace_dir,
            security_context=sec_ctx,
            emit=lambda msg_type, payload: send_ipc_message(msg_type, **payload),
            raw_event_handler=self._handle_raw_event,
            config_manager=self.config_manager,
            session_state=self.session_state,
            session_id="ipc_session",
            initial_model=chosen_model,
            persist_model_state=True,
        )
        self.controller._on_status_update = self.event_bridge.update_status
        self.session_state.active_model = self.controller.active_model

    # ── Compatibility Properties Forwarded to AgentController ──────────────────
    @property
    def accept_mode_allowed(self) -> bool:
        return self.controller.accept_mode_allowed

    @property
    def active_model(self) -> str:
        return self.controller.active_model

    @active_model.setter
    def active_model(self, val: str) -> None:
        self.controller.active_model = val

    @property
    def agent_config(self) -> AgentConfig:
        return self.controller.agent_config

    @agent_config.setter
    def agent_config(self, val: AgentConfig) -> None:
        self.controller.agent_config = val

    @property
    def agent(self) -> Any:
        return self.controller.agent

    @agent.setter
    def agent(self, val: Any) -> None:
        self.controller.agent = val

    @property
    def _connector_probed_models(self) -> Dict[str, List[Dict[str, str]]]:
        return self.controller.connector_manager.probed_models

    @_connector_probed_models.setter
    def _connector_probed_models(self, val: Dict[str, List[Dict[str, str]]]) -> None:
        self.controller.connector_manager.probed_models = val

    @property
    def _connector_live_status(self) -> Dict[str, bool]:
        return self.controller.connector_manager.live_status

    @_connector_live_status.setter
    def _connector_live_status(self, val: Dict[str, bool]) -> None:
        self.controller.connector_manager.live_status = val

    @property
    def _ollama_probed_models(self) -> List[Dict[str, str]]:
        return self.controller.connector_manager.ollama_models

    @property
    def _current_task(self) -> Optional[asyncio.Task[Any]]:
        return self.controller._current_task

    @_current_task.setter
    def _current_task(self, val: Optional[asyncio.Task[Any]]) -> None:
        self.controller._current_task = val

    @property
    def _is_running(self) -> bool:
        return self.controller._is_running

    @_is_running.setter
    def _is_running(self, val: bool) -> None:
        self.controller._is_running = val

    # ── Bridge Event Wiring ────────────────────────────────────────────────────
    def _on_bridge_message(self, msg: Dict[str, Any]) -> None:
        tools = msg.get("tools")
        if tools and isinstance(tools, list):
            cleaned_tools = []
            for t in tools:
                if hasattr(t, "__dict__"):
                    cleaned_tools.append(t.__dict__)
                elif isinstance(t, dict):
                    cleaned_tools.append(t)
            msg["tools"] = cleaned_tools
        send_ipc_message("bridge_event", event=msg)

    def _on_status_update(self, status: str) -> None:
        send_ipc_message("status_update", status=status)

    def _handle_raw_event(self, event: Dict[str, Any]) -> None:
        self.event_bridge.handle_event(event)

    # ── Delegated Controller Methods ───────────────────────────────────────────
    def initialize_agent(self) -> None:
        self.controller.initialize_agent()

    async def _probe_all_live_models_async(self, timeout: float = 2.5) -> bool:
        return await self.controller.connector_manager.probe_live_models(timeout=timeout)

    async def get_available_models(self, probe_local: bool = True) -> List[Dict[str, str]]:
        return await self.controller.get_available_models(probe_local=probe_local)

    async def _refresh_connector_models_async(self) -> None:
        await self.controller.refresh_models_async()

    async def _switch_model(self, model_id: str) -> None:
        await self.controller.switch_model(model_id)
        self.app_config.model = self.controller.active_model

    async def _execute_prompt(
        self,
        prompt: str,
        attachments: list | None = None,
        image_path: str | None = None,
    ) -> Any:
        """Compatibility forwarder for legacy callers/tests calling AgentIPCServer._execute_prompt."""
        if self.controller.agent is None:
            self.initialize_agent()
        return await self.controller.execute_prompt(
            prompt,
            attachments=attachments,
            image_path=image_path,
        )

    async def handle_command(self, cmd_data: Dict[str, Any]) -> None:
        def _on_after(success: bool, stop_reason: str, summary: str) -> None:
            if not self.event_bridge._has_finalized_turn:
                self.event_bridge.handle_event(
                    {"type": "finished", "success": success, "summary": summary, "stop_reason": stop_reason}
                )
            _REAL_STDOUT.flush()
            sys.stdout.flush()

        def _on_err(exc: Exception) -> None:
            if not self.event_bridge._has_finalized_turn:
                self.event_bridge.handle_event({"type": "error", "message": str(exc)})
            _REAL_STDOUT.flush()
            sys.stdout.flush()

        await self.controller.handle_command(
            cmd_data,
            on_before_run=self.event_bridge.start_turn,
            on_after_run=_on_after,
            on_error=_on_err,
        )

    async def run(self) -> None:
        """Main IPC server loop: initializes agent, emits ready, listens on stdin."""
        self.initialize_agent()
        available_models = await self.get_available_models(probe_local=False)
        send_ipc_message(
            "ready",
            active_model=self.active_model,
            theme=self.app_config.theme,
            models=available_models,
            pid=os.getpid(),
            accept_mode=self.accept_mode_allowed,
            mode=getattr(self.session_state, "permission_mode", "auto"),
        )
        asyncio.create_task(self._refresh_connector_models_async())

        max_ctx = TokenService.resolve_max_context_tokens(self.active_model, agent=self.agent)
        self.session_state.max_context_tokens = max_ctx
        if self.agent:
            self.agent.context_tokens = 0
            self.agent.turn_output_tokens = 0
            self.agent.session_total_tokens = 0
            self.agent.usage_is_estimated = False
        send_ipc_message(
            "bridge_event",
            event={
                "kind": "usage_update",
                "context_tokens": 0,
                "max_context_tokens": max_ctx,
                "turn_output_tokens": 0,
                "session_total_tokens": 0,
                "is_estimated": False,
            },
        )

        loop = asyncio.get_running_loop()
        global _SHUTDOWN_CALLBACK
        stdin_task: Optional[asyncio.Task[str]] = None
        stdin_queue: asyncio.Queue[str] = asyncio.Queue()

        def _stdin_reader_thread() -> None:
            try:
                while self._is_running:
                    line = sys.stdin.readline()
                    try:
                        loop.call_soon_threadsafe(stdin_queue.put_nowait, line)
                    except RuntimeError:
                        break
                    if not line:
                        break
            except Exception:
                try:
                    loop.call_soon_threadsafe(stdin_queue.put_nowait, "")
                except Exception:
                    pass

        threading.Thread(target=_stdin_reader_thread, name="ipc-stdin-reader", daemon=True).start()

        def _request_graceful_shutdown() -> None:
            self._is_running = False
            try:
                loop.call_soon_threadsafe(stdin_queue.put_nowait, "")
            except Exception:
                pass
            if self._current_task and not self._current_task.done():
                loop.call_soon_threadsafe(self._current_task.cancel)
            if stdin_task and not stdin_task.done():
                loop.call_soon_threadsafe(stdin_task.cancel)

        _SHUTDOWN_CALLBACK = _request_graceful_shutdown

        async_fire_actions = {
            "get_models", "reload_connectors", "switch_model",
            "doctor", "context", "cost", "compact", "undo", "task_wait",
        }
        try:
            while self._is_running:
                try:
                    stdin_task = asyncio.create_task(stdin_queue.get())
                    line = await stdin_task
                    if not line:
                        logger.info("STDIN EOF reached. Exiting IPC server.")
                        break
                    line_str = line.strip()
                    if not line_str:
                        continue
                    try:
                        cmd_data = json.loads(line_str)
                        action = cmd_data.get("action", "")
                        if action in async_fire_actions:
                            asyncio.create_task(self.handle_command(cmd_data))
                        else:
                            await self.handle_command(cmd_data)
                    except json.JSONDecodeError as err:
                        logger.error(f"Malformed JSON command received: {line_str!r} ({err})")
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    logger.exception(f"Unexpected error in IPC loop: {exc}")
        finally:
            _SHUTDOWN_CALLBACK = None
            await self.controller.shutdown()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Julius Python-TypeScript IPC Bridge")
    parser.add_argument("--workspace", default=".", help="Workspace path")
    parser.add_argument("--model", default=None, help="Initial model")
    parser.add_argument("--accept", action="store_true", default=False, help="Enable unrestricted accept mode")
    args = parser.parse_args()

    _setup_workspace_logging(args.workspace)
    server = AgentIPCServer(
        workspace_dir=args.workspace,
        initial_model=args.model,
        accept_mode=bool(args.accept),
    )
    try:
        asyncio.run(server.run())
    except (KeyboardInterrupt, SystemExit):
        logger.info("IPC Bridge terminated.")


if __name__ == "__main__":
    main()
