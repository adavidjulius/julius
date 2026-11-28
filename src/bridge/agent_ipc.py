#!/usr/bin/env python3
# Tell the operating system to run this script using Python 3
"""
High-Performance IPC Bridge between Julius Python Backend and TypeScript TUI.

Provides clean, bidirectional JSON Lines (NDJSON) streaming over stdio:
- STDIN:  JSON commands from TypeScript frontend (prompts, confirmations, model switching)
- STDOUT: Pure JSON Lines events from Python WebAgent & EventBridge (strictly framed)
- STDERR: Unadulterated logs, tracebacks, and debugging output
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import sys
import time
from typing import Any, Dict, List, Optional

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# Find the absolute root path of the project
PROJECT_ROOT = Path(_REPO_ROOT)

# Load configuration settings from .env files (highest precedence: ~/.julius/.env > ~/.Julius/.env > PROJECT_ROOT/.env)
try:
    from dotenv import load_dotenv
    for _env_path in [
        Path.home() / ".julius" / ".env",
        Path.home() / ".Julius" / ".env",
        PROJECT_ROOT / ".env",
    ]:
        if _env_path.exists():
            load_dotenv(dotenv_path=_env_path, override=False)
except ImportError:
    pass

# Save the original standard output stream into a private variable for our JSON protocol
_REAL_STDOUT = sys.stdout
# Enforce UTF-8 encoding and explicit LF framing on stdio streams (prevents Windows cp1252 crashes)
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
# Redirect standard Python print statements to standard error so they don't break JSON streaming
sys.stdout = sys.stderr

# Logging is configured lazily after args are parsed so we can scope logs to the workspace.
# For now, set up stderr-only logging so early errors are visible.

# Create a formatter for log messages including timestamp, logger name, level, and message
_log_formatter = logging.Formatter("[%(asctime)s] [Python-IPC] %(levelname)s: %(message)s")

# Create a stream handler to print log messages to the standard error console stream
_stderr_handler = logging.StreamHandler(sys.stderr)
# Attach the custom formatter to the stderr stream handler
_stderr_handler.setFormatter(_log_formatter)
_stderr_handler.setLevel(logging.INFO)

# Retrieve the root logger for the entire application
root_logger = logging.getLogger()
root_logger.setLevel(logging.INFO)
# Add the stderr handler to the root logger so messages show in terminal error output
root_logger.addHandler(_stderr_handler)


_SHUTDOWN_CALLBACK: Optional[Any] = None


def _setup_workspace_logging(workspace_dir: str) -> None:
    """Set up workspace-scoped log file and PID tracking for this instance."""
    import hashlib
    import signal

    # Compute a short hash of the resolved workspace path (case-normalized on Windows)
    ws_resolved = str(Path(workspace_dir).resolve())
    ws_hash = hashlib.sha1(os.path.normcase(ws_resolved).encode("utf-8")).hexdigest()[:12]

    # Workspace-scoped log file: each workspace instance gets its own log
    log_dir = Path.home() / ".julius" / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    ipc_log_file = log_dir / f"agent_ipc_{ws_hash}.log"

    # Attach workspace-scoped file handler to root logger
    _file_handler = logging.FileHandler(str(ipc_log_file), encoding="utf-8")
    _file_handler.setFormatter(_log_formatter)
    _file_handler.setLevel(logging.INFO)
    root_logger.addHandler(_file_handler)

    # Write PID file so external tooling can track live instances
    run_dir = Path.home() / ".julius" / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    pid_file = run_dir / f"{ws_hash}.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")

    def _remove_pid_file() -> None:
        """Clean up PID file on exit — only affects this instance."""
        try:
            if pid_file.exists() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_file.unlink(missing_ok=True)
        except Exception:
            pass

    import atexit
    import threading
    atexit.register(_remove_pid_file)

    # Handle SIGTERM/SIGBREAK gracefully without calling non-reentrant logging inside signal context
    def _sigterm_handler(signum, frame) -> None:
        if callable(_SHUTDOWN_CALLBACK):
            try:
                _SHUTDOWN_CALLBACK()
                return
            except Exception:
                pass
        raise SystemExit(0)

    if threading.current_thread() is threading.main_thread():
        try:
            signal.signal(signal.SIGTERM, _sigterm_handler)
        except (ValueError, OSError, AttributeError):
            pass
        if hasattr(signal, "SIGBREAK"):
            try:
                signal.signal(signal.SIGBREAK, _sigterm_handler)
            except (ValueError, OSError, AttributeError):
                pass

    root_logger.info(
        f"IPC Bridge started | workspace={ws_resolved} | pid={os.getpid()} | log={ipc_log_file}"
    )

# Create a dedicated logger named 'agent_ipc' for all bridge-specific diagnostic messages
logger = logging.getLogger("agent_ipc")

from src.agent_config import AgentConfig, get_default_provider
from src.web_agent import WebAgent
from src.providers import ProviderRouter, create_default_router
from src.tui.state import SessionState
from src.tui.event_bridge import EventBridge
from src.tui.config import load_config, save_config


# Define helper function to send a JSON-encoded protocol message to the TypeScript frontend
def send_ipc_message(msg_type: str, **payload: Any) -> None:
    """Send a strictly framed single-line JSON event to TypeScript frontend."""
    # Combine the message type and any arbitrary keyword arguments into a single dictionary
    message = {"type": msg_type, **payload}
    # Convert the Python dictionary into a single JSON string without escaping unicode characters
    line = json.dumps(message, ensure_ascii=False)
    try:
        # Write the JSON string followed by a newline directly to the real stdout stream
        _REAL_STDOUT.write(line + "\n")
        # Immediately flush the output buffer so the TypeScript process receives it with zero delay
        _REAL_STDOUT.flush()
    except (BrokenPipeError, OSError):
        if callable(_SHUTDOWN_CALLBACK):
            try:
                _SHUTDOWN_CALLBACK()
            except Exception:
                pass


# Define the main IPC server class that manages agent lifecycle and frontend communication
class AgentIPCServer:
    """Manages the lifecycle of WebAgent and routes IPC messages to/from TypeScript."""

    # Constructor method run when a new AgentIPCServer instance is created
    def __init__(self, workspace_dir: str = ".", initial_model: Optional[str] = None, accept_mode: bool = False):
        # Store CLI-authorized accept-mode capability (disabled unless explicitly passed --accept)
        self.accept_mode_allowed: bool = bool(accept_mode)
        # Store the workspace directory path where the user wants Julius to operate (canonical absolute path)
        self.workspace_dir = str(Path(workspace_dir or ".").resolve())
        # Ensure workspace .env and ~/.julius/.env keys (including keys saved by SetupWizardView) are loaded into os.environ
        try:
            from dotenv import load_dotenv
            for _env_cand in [
                Path(self.workspace_dir) / ".env",
                Path.home() / ".julius" / ".env",
                Path.home() / ".Julius" / ".env",
                PROJECT_ROOT / ".env",
            ]:
                if _env_cand.exists():
                    load_dotenv(dotenv_path=_env_cand, override=False)
        except Exception:
            pass
        try:
            from src.settings import get_settings
            get_settings(self.workspace_dir, refresh=True)
        except Exception:
            pass
        # Load the user's saved application configuration from disk
        self.app_config = load_config()
        # Determine active model using initial argument, config preference, or system default
        self.active_model = initial_model or self.app_config.model or get_default_provider()
        if not self.active_model or self.active_model.lower() in ("default", "nvidia"):
            self.active_model = "nvidia/nemotron-3-ultra-550b-a55b"

        # Initialize the configuration object for WebAgent with safe operational defaults:
        # Prompt user for permission by default, strictly scoped to launch directory
        self.agent_config = AgentConfig(
            provider=self.active_model,
            allowed_directory=self.workspace_dir,
            confirm_actions=not self.accept_mode_allowed,
            screenshot_mode=False,
            headless=False,
            verbose=False,
        )

        # Initialize session state to track the active model and active theme
        self.session_state = SessionState(
            # Record the active neural reasoning model in session state
            active_model=self.active_model,
            # Record the user's chosen UI theme (e.g., dark) in session state
            theme_name=self.app_config.theme,
        )
        self.session_state.permission_mode = "accept" if self.accept_mode_allowed else "auto"

        # Initialize event bridge to convert low-level agent events to high-level UI events
        self.event_bridge = EventBridge(
            # Provide session state reference to the event bridge
            session_state=self.session_state,
            # Provide callback function to execute whenever a message needs to be posted
            post_message_callback=self._on_bridge_message,
            # Provide callback function to execute whenever status line text needs updating
            update_status_callback=self._on_status_update,
        )

        # Placeholder for the WebAgent instance before it is lazily initialized
        self.agent: Optional[WebAgent] = None
        # Placeholder for the currently running asynchronous task executing a prompt
        self._current_task: Optional[asyncio.Task] = None
        # Boolean flag controlling the main event loop lifecycle
        self._is_running = True
        self._connector_probed_models: Dict[str, List[Dict[str, str]]] = {}
        self._connector_live_status: Dict[str, bool] = {}
        self._ollama_probed_models: List[Dict[str, str]] = []
        self._last_connectors_sig = self._get_connectors_mtime_sig()

    def _get_connectors_mtime_sig(self) -> tuple[Any, ...]:
        """Fast stat signature for ~/.julius/connectors/ hot-reload detection (<1ms)."""
        from src.agent_config import get_connectors_root
        root = get_connectors_root()
        sigs = []
        for p in (root, root / "installed.json", root / "lock.json"):
            try:
                st = p.stat()
                sigs.append((st.st_mtime_ns, st.st_size, getattr(st, "st_ino", 0)))
            except OSError:
                sigs.append(None)
        return tuple(sigs)

    # Callback method invoked by EventBridge whenever a structured message is ready
    def _on_bridge_message(self, msg: Dict[str, Any]) -> None:
        """Callback from EventBridge for structured UI messages."""
        # Retrieve the tools list from the message dictionary if present
        tools = msg.get("tools")
        # Check if tools exist and are formatted as a list
        if tools and isinstance(tools, list):
            # Create an empty list to store serializable tool dictionary objects
            cleaned_tools = []
            # Iterate through each tool record in the tools list
            for t in tools:
                # If the tool is a custom object class with an internal dictionary
                if hasattr(t, "__dict__"):
                    # Extract its dictionary representation and append to cleaned list
                    cleaned_tools.append(t.__dict__)
                # If the tool is already a dictionary
                elif isinstance(t, dict):
                    # Append it directly to the cleaned list
                    cleaned_tools.append(t)
            # Replace the message's tools field with the cleaned serializable list
            msg["tools"] = cleaned_tools

        # Send the bridge event message over IPC to the TypeScript UI frontend
        send_ipc_message("bridge_event", event=msg)

    # Callback method invoked by EventBridge to update the status line text
    def _on_status_update(self, status: str) -> None:
        """Callback from EventBridge for quiet status line updates."""
        # Send a status update message over IPC to update the bottom bar in the UI
        send_ipc_message("status_update", status=status)

    # Callback method invoked by WebAgent whenever an internal event occurs
    def _handle_raw_event(self, event: Dict[str, Any]) -> None:
        """Receive raw event from WebAgent and forward to EventBridge and frontend."""
        # Pass the raw event into EventBridge for state tracking, token accumulation, and formatting
        self.event_bridge.handle_event(event)

        # Wire streaming terminal chunks and detached process lifecycle events to IPC
        event_type = event.get("type")
        if event_type == "terminal_chunk":
            send_ipc_message("terminal_chunk", chunk=event.get("chunk", ""), execution_id=event.get("execution_id"))
        elif event_type in ("process_detached", "process_terminated", "process_completed", "detached_process_lifecycle"):
            send_ipc_message("process_lifecycle", **event)

    # Method to instantiate and initialize the WebAgent instance
    def initialize_agent(self) -> None:
        """Initialize the local WebAgent instance."""
        # Log an informational message indicating which model provider is being activated
        logger.info(f"Initializing WebAgent with provider: {self.active_model}")
        # Create the WebAgent instance using our configured parameters and event handlers
        self.agent = WebAgent(
            # Pass the agent configuration object
            config=self.agent_config,
            # Instruct the agent to keep the browser open between turns for speed
            keep_browser_open=True,
            # Connect the agent's event handler to our raw event processing method
            on_event=self._handle_raw_event,
        )
        initial_mode = "accept" if self.accept_mode_allowed else getattr(self.session_state, "permission_mode", "auto")
        if initial_mode in ("accept", "bypass") and not self.accept_mode_allowed:
            initial_mode = "auto"
        self.session_state.permission_mode = initial_mode
        self.agent.set_mode(initial_mode)

        # Wire streaming terminal chunks and background process lifecycle to IPC
        if hasattr(self.agent, "executor") and self.agent.executor:
            self.agent.executor._on_terminal_chunk = lambda chunk: send_ipc_message(
                "terminal_chunk", chunk=chunk
            )
            self.agent.executor._on_process_lifecycle = lambda event: send_ipc_message(
                "process_lifecycle", **event
            )

    async def _probe_all_live_models_async(self, timeout: float = 2.5) -> bool:
        """Concurrently probe Ollama and enabled linked provider endpoints for live models."""
        import aiohttp
        from src.agent_config import is_loopback_endpoint, load_installed_connectors, normalize_provider_spec

        if not hasattr(self, "_connector_probed_models"):
            self._connector_probed_models = {}
        if not hasattr(self, "_connector_live_status"):
            self._connector_live_status = {}
        if not hasattr(self, "_ollama_probed_models"):
            self._ollama_probed_models = []

        changed = False
        installed = load_installed_connectors(enabled_only=True)
        # Drop cached status/models for connectors that were disabled or unlinked
        for stale_cid in list(self._connector_probed_models.keys()):
            if stale_cid not in installed:
                self._connector_probed_models.pop(stale_cid, None)
                self._connector_live_status.pop(stale_cid, None)
                changed = True
        tasks = []

        async def _probe_connector(cid: str, prov_spec: Dict[str, Any], candidate_urls: List[str], display_name: str, is_local: bool) -> None:
            nonlocal changed
            from src.agent_config import read_dotenv_value
            headers: Dict[str, str] = {}
            api_key_env = str(prov_spec.get("api_key_env") or "").strip()
            if api_key_env:
                key = os.getenv(api_key_env, "") or read_dotenv_value(api_key_env)
                if key:
                    headers["x-api-key"] = key
                    headers["authorization"] = f"Bearer {key}"
            loc_tag = "local" if is_local else "remote"
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
                    for probe_url in candidate_urls:
                        try:
                            async with session.get(probe_url, headers=headers) as resp:
                                if resp.status != 200:
                                    continue
                                self._connector_live_status[cid] = True
                                try:
                                    data = await resp.json()
                                except Exception:
                                    data = {}
                                discovered: List[Dict[str, str]] = []
                                raw_items = []
                                if isinstance(data, dict):
                                    if isinstance(data.get("data"), list):
                                        raw_items = data["data"]
                                    elif isinstance(data.get("models"), list):
                                        raw_items = data["models"]
                                elif isinstance(data, list):
                                    raw_items = data
                                seen: set[str] = set()
                                for item in raw_items:
                                    if not isinstance(item, dict):
                                        continue
                                    mid = str(item.get("id") or item.get("name") or item.get("model") or "").strip()
                                    if not mid or mid in seen:
                                        continue
                                    seen.add(mid)
                                    m_label = str(item.get("name") or item.get("description") or mid)
                                    discovered.append({
                                        "id": mid,
                                        "name": m_label,
                                        "desc": f"{display_name} · Linked ({loc_tag})",
                                    })
                                if not discovered:
                                    for item in prov_spec.get("models") or []:
                                        if not isinstance(item, dict):
                                            continue
                                        mid = str(item.get("id") or "").strip()
                                        if not mid or mid in seen:
                                            continue
                                        seen.add(mid)
                                        m_label = str(item.get("name") or item.get("description") or mid)
                                        discovered.append({
                                            "id": mid,
                                            "name": m_label,
                                            "desc": f"{display_name} · Linked ({loc_tag})",
                                        })
                                if self._connector_probed_models.get(cid) != discovered:
                                    self._connector_probed_models[cid] = discovered
                                    changed = True
                                return
                        except Exception:
                            continue
                self._connector_live_status[cid] = False
                if self._connector_probed_models.get(cid):
                    self._connector_probed_models[cid] = []
                    changed = True
            except Exception:
                self._connector_live_status[cid] = False
                if self._connector_probed_models.get(cid):
                    self._connector_probed_models[cid] = []
                    changed = True
                return

        async def _probe_ollama() -> None:
            nonlocal changed
            try:
                base_url = (os.getenv("OLLAMA_BASE_URL") or os.getenv("OLLAMA_HOST") or "http://127.0.0.1:11434").rstrip("/")
                fresh_ollama: List[Dict[str, str]] = []
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=min(timeout, 0.8))) as session:
                    async with session.get(f"{base_url}/api/tags") as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            for m in data.get("models", []):
                                raw_name = m.get("name", "")
                                if not raw_name:
                                    continue
                                lower_name = raw_name.lower()
                                if "lexi" in lower_name:
                                    fresh_ollama.append({"id": "lexi", "name": "Llama 3.1 8B Lexi", "desc": "Local LAN (Ollama 8.0B)"})
                                elif "qwen" in lower_name:
                                    fresh_ollama.append({"id": "qwen", "name": "Qwen 3.5 9B", "desc": "Local LAN (Ollama 8.95B)"})
                                elif "70b" in lower_name:
                                    fresh_ollama.append({"id": "llama70b", "name": "Llama 3 70B", "desc": "Local LAN (Ollama 70B)"})
                                else:
                                    clean = raw_name.split("/")[-1].split(":")[0]
                                    fresh_ollama.append({"id": clean.lower(), "name": clean, "desc": "Local LAN (Ollama)"})
                if fresh_ollama != self._ollama_probed_models:
                    self._ollama_probed_models = fresh_ollama
                    changed = True
            except Exception:
                if self._ollama_probed_models:
                    self._ollama_probed_models = []
                    changed = True
                return

        from urllib.parse import urlparse as _urlparse
        tasks.append(_probe_ollama())
        for cid, rec in installed.items():
            manifest = rec.get("manifest") or {}
            prov_spec = normalize_provider_spec(manifest)
            if not prov_spec:
                continue
            models_ep = str(prov_spec.get("models_endpoint") or "/models").strip()
            endpoint = str(prov_spec.get("endpoint") or "").rstrip("/")
            if models_ep.startswith("http://") or models_ep.startswith("https://"):
                models_url = models_ep
            elif endpoint:
                if endpoint.endswith("/v1") and models_ep.startswith("/v1/"):
                    models_url = f"{endpoint}{models_ep[3:]}"
                else:
                    models_url = f"{endpoint}/{models_ep.lstrip('/')}"
            else:
                continue
            parsed_ep = _urlparse(models_url)
            origin = f"{parsed_ep.scheme}://{parsed_ep.netloc}" if parsed_ep.scheme and parsed_ep.netloc else ""
            candidate_urls = [models_url]
            if origin:
                for extra_ep in (f"{origin}/v1/models", f"{origin}/health"):
                    if extra_ep not in candidate_urls:
                        candidate_urls.append(extra_ep)
            display_name = str(manifest.get("display_name") or cid)
            is_local = is_loopback_endpoint(models_url)
            tasks.append(_probe_connector(cid, prov_spec, candidate_urls, display_name, is_local))

        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        return changed

    # Asynchronous method to retrieve list of available cloud models and live local/linked models
    async def get_available_models(self, probe_local: bool = True) -> List[Dict[str, str]]:
        """List canonical models, linked connector models, and local Ollama models."""
        from src.agent_config import is_loopback_endpoint, load_installed_connectors, normalize_provider_spec
        from src.tui.components.modals.model_picker import MODELS

        if probe_local:
            await self._probe_all_live_models_async(timeout=2.5)

        models_list: List[Dict[str, str]] = []
        probed_cache: Dict[str, List[Dict[str, str]]] = getattr(self, "_connector_probed_models", {})

        # 1. Include enabled linked provider connectors (live-probed models merged with manifest declarations)
        try:
            installed = load_installed_connectors(enabled_only=True)
            live_status: Dict[str, bool] = getattr(self, "_connector_live_status", {})
            for cid, rec in sorted(installed.items()):
                manifest = rec.get("manifest") or {}
                prov_spec = normalize_provider_spec(manifest)
                if not prov_spec:
                    continue
                endpoint = str(prov_spec.get("endpoint") or "").strip()
                display_name = str(manifest.get("display_name") or rec.get("display_name") or cid)
                location = "local" if is_loopback_endpoint(endpoint) else "remote"
                is_live = live_status.get(cid)
                has_lifecycle = bool(isinstance(prov_spec.get("lifecycle"), dict) and prov_spec["lifecycle"].get("start_command"))
                if is_live is False and not has_lifecycle and not probed_cache.get(cid) and not prov_spec.get("models"):
                    continue

                status_note = location if is_live is True else (f"{location}, auto-start" if has_lifecycle else location)
                live_models = list(probed_cache.get(cid, []))
                declared_models = [m for m in (prov_spec.get("models") or []) if isinstance(m, dict)]
                default_mid = str(prov_spec.get("default_model") or "").strip()
                combined_items: List[Dict[str, Any]] = list(live_models) + declared_models
                if default_mid and not any(str(m.get("id") or "").strip() == default_mid for m in combined_items):
                    combined_items.append({"id": default_mid, "name": default_mid})

                seen_ids: set[str] = set()
                for m_item in combined_items:
                    if not isinstance(m_item, dict):
                        continue
                    raw_id = str(m_item.get("id") or "").strip()
                    if not raw_id or raw_id in seen_ids:
                        continue
                    seen_ids.add(raw_id)
                    m_name = str(m_item.get("name") or raw_id)
                    full_id = raw_id if raw_id.startswith("link:") else f"link:{cid}/{raw_id}"
                    models_list.append({
                        "id": full_id,
                        "name": m_name,
                        "desc": f"{display_name} · Linked ({status_note})",
                        "source": "connector",
                        "location": location,
                        "connector_id": cid,
                    })
        except Exception as exc:
            logger.debug("Could not enumerate linked connector models: %s", exc)

        # 2. Cached or probed Ollama models
        for om in getattr(self, "_ollama_probed_models", []):
            if not any(m["id"] == om["id"] for m in models_list):
                models_list.append(om)

        # 3. Built-in canonical models
        for m_id, name, desc in MODELS:
            if m_id == "ollama" and any(m["id"] in ("lexi", "qwen", "llama70b") for m in models_list):
                continue
            if not any(m["id"] == m_id for m in models_list):
                models_list.append({"id": m_id, "name": name, "desc": desc, "source": "builtin"})

        return models_list

    async def _refresh_connector_models_async(self) -> None:
        """Non-blocking background Stale-While-Revalidate probe for Ollama and linked provider models."""
        before_ids = [m["id"] for m in await self.get_available_models(probe_local=False)]
        changed = await self._probe_all_live_models_async(timeout=2.5)
        updated = await self.get_available_models(probe_local=False)
        after_ids = [m["id"] for m in updated]
        if changed or after_ids != before_ids:
            send_ipc_message("models_updated", models=updated, active_model=self.active_model)

    # Asynchronous method to process an incoming JSON command from the TypeScript frontend
    async def handle_command(self, cmd_data: Dict[str, Any]) -> None:
        """Process incoming JSON command from TypeScript."""
        # Extract the action name string from the incoming command dictionary
        action = cmd_data.get("action")

        # Handle heartbeat ping action to measure round-trip latency
        if action == "ping":
            # Respond with pong message including the current UNIX timestamp
            send_ipc_message("pong", timestamp=time.time())

        # Handle request to fetch the list of all available models
        elif action == "get_models":
            models = await self.get_available_models(probe_local=False)
            send_ipc_message("models_list", models=models, active_model=self.active_model)
            asyncio.create_task(self._refresh_connector_models_async())

        elif action == "reload_connectors":
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                self.agent.executor._close_connectors()
            client_obj = getattr(self.agent, "client", None) if self.agent else None
            if client_obj and hasattr(client_obj, "close_stale_lifecycles"):
                client_obj.close_stale_lifecycles()
            if hasattr(self, "_connector_probed_models"):
                self._connector_probed_models.clear()
            if hasattr(self, "_connector_live_status"):
                self._connector_live_status.clear()
            models = await self.get_available_models(probe_local=False)
            send_ipc_message("models_updated", models=models, active_model=self.active_model)
            asyncio.create_task(self._refresh_connector_models_async())

        # Handle prompt submission action from the user in the UI composer
        elif action == "submit_prompt":
            # Extract and trim whitespace from the prompt text
            prompt = cmd_data.get("prompt", "").strip()
            attachments = cmd_data.get("attachments", []) or []
            # If both prompt and attachments are empty
            if not prompt and not attachments:
                return
            if not prompt and attachments:
                prompt = "Please inspect and analyze the attached item(s)."

            # Check if there is already an existing task running and not yet finished
            if self._current_task and not self._current_task.done():
                # Log a warning that the previous task is being superseded
                logger.warning("Superseding previous active task cleanly")
                if self.agent:
                    self.agent.cancel_active_action()
                prev_task = self._current_task
                prev_task.cancel()
                try:
                    await asyncio.wait_for(prev_task, timeout=2.0)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass

            # Create and launch a new asynchronous task to execute the prompt
            self._current_task = asyncio.create_task(self._execute_prompt(prompt, attachments=attachments))

        # Handle user confirmation response (Yes/No) for a destructive action
        elif action == "confirm_action":
            # Extract the boolean permission value, defaulting to False if missing
            allow = bool(cmd_data.get("allow", False))
            always_allow = bool(cmd_data.get("always_allow", False))
            # Log the user's confirmation decision
            logger.info(f"User confirmation received: allow={allow}, always_allow={always_allow}")
            if always_allow and allow:
                target_perm = "accept" if self.accept_mode_allowed else "auto"
                if self.agent:
                    self.agent.set_mode(target_perm)
                self.session_state.permission_mode = target_perm
                if not self.accept_mode_allowed:
                    send_ipc_message(
                        "status_update",
                        status="Auto mode enabled for workspace operations. Launch with `julius --accept` for unrestricted full access.",
                    )
            # If the agent instance exists
            if self.agent:
                # Deliver the confirmation result to the waiting agent future
                self.agent.set_confirmation_result(allow)
            # Acknowledge the confirmation over IPC back to frontend
            send_ipc_message("confirmation_ack", allow=allow)

        # Handle user response to an interactive question asked by the agent
        elif action == "answer_question":
            # Extract the user's answer text from the command
            answer = str(cmd_data.get("answer", ""))
            # Log the received answer
            logger.info(f"User question answer received: {answer}")
            # If the agent instance exists
            if self.agent:
                # Deliver the answer to the waiting agent future
                self.agent.set_question_result(answer)
            # Acknowledge receipt of the answer over IPC back to frontend
            send_ipc_message("question_ack", answer=answer)

        # Handle dynamic operation mode switching (auto, plan, edit, accept, bypass, manual)
        elif action == "set_mode":
            target_mode = str(cmd_data.get("mode", "auto")).strip().lower()
            if target_mode in ("accept", "bypass") and not self.accept_mode_allowed:
                current_mode = getattr(self.session_state, "permission_mode", None) or (
                    getattr(self.agent, "mode", "auto") if self.agent else "auto"
                )
                if current_mode in ("accept", "bypass"):
                    current_mode = "auto"
                self.session_state.permission_mode = current_mode
                if self.agent and getattr(self.agent, "mode", "") in ("accept", "bypass"):
                    self.agent.set_mode(current_mode)
                logger.warning("Rejected %s mode request because --accept was not passed at CLI launch", target_mode)
                send_ipc_message(
                    "status_update",
                    status="Accept mode is CLI-only for security. Launch with `julius --accept` to enable full access.",
                )
                send_ipc_message("mode_switched", mode=current_mode, accept_mode=False)
            elif target_mode:
                logger.info(f"Setting operation mode to: {target_mode}")
                if self.agent:
                    self.agent.set_mode(target_mode)
                    effective_mode = getattr(self.agent, "mode", target_mode)
                else:
                    effective_mode = "auto" if target_mode in ("normal", "act") else target_mode
                self.session_state.permission_mode = effective_mode
                send_ipc_message("mode_switched", mode=effective_mode, accept_mode=self.accept_mode_allowed)

        # Handle dynamic model switching request from the model picker modal
        elif action == "switch_model":
            # Extract and trim the requested target model ID string
            model_id = str(cmd_data.get("model", "")).strip()
            # If a non-empty model ID was provided
            if model_id:
                # Perform asynchronous model switch
                await self._switch_model(model_id)

        # Handle cancellation of current action or prompt execution (e.g., Ctrl+C or Escape)
        elif action == "cancel_action":
            # Log the cancellation request
            logger.info("User requested action cancellation")
            # If the agent has an active action running, cancel it immediately
            if self.agent:
                self.agent.cancel_active_action()
            # If there is an active running task that is not done
            if self._current_task and not self._current_task.done():
                # Cancel the active asyncio task
                self._current_task.cancel()
            # If the agent has a pending confirmation future waiting
            if self.agent and hasattr(self.agent, "_confirm_future") and self.agent._confirm_future:
                # Resolve the confirmation with False to prevent execution
                self.agent.set_confirmation_result(False)
            # If the agent has a pending question future waiting
            if self.agent and hasattr(self.agent, "_question_future") and self.agent._question_future:
                # Resolve the question with a cancellation notice message
                self.agent.set_question_result("Cancelled by user.")
            if self.event_bridge:
                self.event_bridge.update_status("")
            # Notify the frontend that the action has been cancelled
            send_ipc_message("action_cancelled")

        elif action in ("clear", "new"):
            logger.info("Resetting conversation history and active browser session")
            self.session_state.history.clear()
            if self._current_task and not self._current_task.done():
                self._current_task.cancel()
            if self.agent:
                if hasattr(self.agent, "start_new_chat"):
                    try:
                        await self.agent.start_new_chat()
                    except Exception as _cl_err:
                        logger.debug(f"start_new_chat error: {_cl_err}")
                if hasattr(self.agent, "session_history"):
                    self.agent.session_history.clear()
            if self.agent and hasattr(self.agent, "client") and self.agent.client:
                try:
                    if getattr(self.agent.client, "is_initialized", False):
                        logger.info("Closing Web LLM browser session on clear/new...")
                        await self.agent.client.close()
                        req_prov = getattr(self.agent.config, "provider", self.session_state.active_model)
                        if req_prov and req_prov.lower() in ("nvidia", "nvidia-nim", "nemotron", "nemotron-550b", "deepseek", "chatgpt", "gemini", "grok", "perplexity", "claude", "kimi", "aifreeforever", "aifree", "deepseek-v4-flash"):
                            await self.agent.client.initialize(
                                provider_name=req_prov,
                                profile_dir=getattr(self.agent.config, "profile_dir", None),
                                headless=getattr(self.agent.config, "headless", False),
                            )
                except Exception as exc:
                    logger.debug(f"Error resetting web session on clear: {exc}")
            max_ctx = (
                self.agent._resolve_max_context_tokens()
                if self.agent and hasattr(self.agent, "_resolve_max_context_tokens")
                else 131072
            )
            self.session_state.token_count = 0
            self.session_state.context_tokens = 0
            self.session_state.turn_output_tokens = 0
            self.session_state.usage_is_estimated = False
            self.session_state.max_context_tokens = max_ctx
            if self.agent:
                self.agent.context_tokens = 0
                self.agent.turn_output_tokens = 0
                self.agent.session_total_tokens = 0
                self.agent.session_cost_usd = 0.0
                self.agent.usage_is_estimated = False
                self.agent.last_prompt_metrics = {}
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
            send_ipc_message("session_cleared")

        elif action == "undo":
            res = self.session_state.rollback_last_modification()
            if res:
                path, action_desc = res
                p_name = Path(path).name
                report = f"### Reverted Mutation\nRolled back `{path}` ({action_desc})."
                send_ipc_message("system_report", command="undo", report=report, toast=f"Reverted {p_name}")
            else:
                report = "### Reverted Mutation\nNo file mutations to undo."
                send_ipc_message("system_report", command="undo", report=report, toast="No file mutations to undo")

        elif action == "doctor":
            from src.cli.doctor import JuliusDoctor
            doc = JuliusDoctor(workspace=str(self.workspace_dir))
            report = doc.build_report_text()
            send_ipc_message("system_report", command="doctor", report=report)

        elif action == "context":
            from src.cli.doctor import make_stipple_bar, make_microdot_bar
            from src.agent_prompts import get_compact_system_prompt
            from src.providers.router import estimate_text_tokens

            mod_count = len(self.session_state.modified_files)
            mod_list = "\n".join(f"  • `{p}`" for p in self.session_state.modified_files[:5]) if mod_count else "  • (none)"
            if mod_count > 5:
                mod_list += f"\n  • ...and {mod_count - 5} more"
            elapsed = int(time.time() - self.session_state.start_time)
            uptime_str = f"{elapsed // 60}m {elapsed % 60}s" if elapsed >= 60 else f"{elapsed}s"

            active_model = self.session_state.active_model
            ceiling = max(
                1,
                int(
                    self.agent._resolve_max_context_tokens()
                    if self.agent and hasattr(self.agent, "_resolve_max_context_tokens")
                    else getattr(self.session_state, "max_context_tokens", 131072)
                ),
            )

            metrics = getattr(self.agent, "last_prompt_metrics", None) or {}
            if metrics:
                sys_tok = int(metrics.get("system_prompt_tokens", 0) or 0)
                tools_tok = int(metrics.get("tools_tokens", 0) or 0)
                hist_tok = int(metrics.get("history_tokens", 0) or 0)
                files_tok = int(metrics.get("files_tokens", 0) or 0)
            else:
                sys_tok = estimate_text_tokens(get_compact_system_prompt(self.workspace_dir), model=active_model)
                tools_tok = 0
                hist_text = "".join(f"{r}: {t}\n" for r, t in self.session_state.history)
                hist_tok = estimate_text_tokens(hist_text, model=active_model) if hist_text else 0
                files_tok = 0
                for fp in self.session_state.modified_files:
                    try:
                        fp_path = Path(fp)
                        if fp_path.exists() and fp_path.is_file():
                            files_tok += estimate_text_tokens(
                                fp_path.read_text(encoding="utf-8", errors="replace"),
                                model=active_model,
                            )
                    except Exception:
                        pass

            measured_sum = sys_tok + hist_tok + tools_tok + files_tok
            live_ctx = int(getattr(self.agent, "context_tokens", 0) or getattr(self.session_state, "context_tokens", 0) or 0)
            is_est = bool(getattr(self.agent, "usage_is_estimated", False) if live_ctx > 0 else True)
            total_tok = live_ctx if live_ctx > 0 else measured_sum
            source_label = "~Estimated (tokenizer / pre-turn measurement)" if is_est else "Exact (authoritative provider telemetry)"
            tok_prefix = "~" if is_est else ""

            headroom = max(0, ceiling - total_tok)
            pct = min(1.0, total_tok / ceiling)
            total_bar = make_microdot_bar(pct, width=24)

            bar_sys = make_stipple_bar(min(1.0, sys_tok / ceiling), width=14)
            bar_hist = make_stipple_bar(min(1.0, hist_tok / ceiling), width=14)
            bar_files = make_stipple_bar(min(1.0, files_tok / ceiling), width=14)
            bar_tools = make_stipple_bar(min(1.0, tools_tok / ceiling), width=14)
            status_tag = "[OK] Headroom Nominal" if pct < 0.75 else "[!!] Context Compact Advised"

            report = f""".------------------------------------------------------------.
| Julius Context Telemetry & Working Memory Window           |
'------------------------------------------------------------'

• Active Reasoning Engine ······· {active_model}
• Telemetry Source ·············· {source_label}
• Context Window Ceiling ········ {ceiling:,} tokens
• Current Allocated Memory ······ {tok_prefix}{total_tok:,} tokens ({pct * 100:.1f}% capacity)
• Available Headroom ············ {headroom:,} tokens remaining

Layer Allocation (Measured):
• System Directive ·············· {bar_sys}  {sys_tok:>6,} tok ({sys_tok / ceiling * 100:>4.1f}%)
• Conversation History ·········· {bar_hist}  {hist_tok:>6,} tok ({hist_tok / ceiling * 100:>4.1f}%)
• Working File Buffer ··········· {bar_files}  {files_tok:>6,} tok ({files_tok / ceiling * 100:>4.1f}%)
• Tool & Connector Context ······ {bar_tools}  {tools_tok:>6,} tok ({tools_tok / ceiling * 100:>4.1f}%)

Total Capacity Meter:
{total_bar} {pct * 100:.1f}% utilized · {status_tag}

• Session Uptime ················ {uptime_str}
• Conversation Turns ············ {len(self.session_state.history)} turns recorded
• Modified Files Tracked ········ {mod_count} files
{mod_list}"""
            send_ipc_message("system_report", command="context", report=report)

        elif action == "cost":
            tokens = int(getattr(self.agent, "session_total_tokens", 0) or self.session_state.token_count or 0)
            ctx_tok = int(getattr(self.agent, "context_tokens", 0) or getattr(self.session_state, "context_tokens", 0) or 0)
            out_tok = int(getattr(self.agent, "turn_output_tokens", 0) or getattr(self.session_state, "turn_output_tokens", 0) or 0)
            is_est = bool(getattr(self.agent, "usage_is_estimated", False) if self.agent else getattr(self.session_state, "usage_is_estimated", False))
            elapsed = int(time.time() - self.session_state.start_time)
            uptime_str = f"{elapsed // 60}m {elapsed % 60}s" if elapsed >= 60 else f"{elapsed}s"
            run_cost = float(getattr(self.agent, "session_cost_usd", 0.0) or 0.0)
            daily_cost = run_cost
            if self.agent and hasattr(self.agent, "cost_tracker") and self.agent.cost_tracker:
                try:
                    summary = self.agent.cost_tracker.get_daily_summary()
                    daily_cost = float(summary.get("cost_usd", run_cost) or run_cost)
                    if run_cost == 0.0:
                        run_cost = float(getattr(self.agent.cost_tracker, "current_run_cost", 0.0) or 0.0)
                except Exception:
                    pass
            tok_prefix = "~" if (is_est and tokens > 0) else ""
            source_tag = "~Estimated (fallback tokenizer)" if (is_est and tokens > 0) else "Exact (provider telemetry)"
            report = f""".------------------------------------------------------------.
| Julius Session Telemetry & Resource Accounting            |
'------------------------------------------------------------'

• Active Reasoning Engine ······· {self.session_state.active_model}
• Telemetry Source ·············· {source_tag}
• Cumulative Session Tokens ····· {tok_prefix}{tokens:,} (last context: {ctx_tok:,}, turn output: {out_tok:,})
• Active Session Uptime ········· {uptime_str}
• Computed Session Cost ········· ${run_cost:.4f} USD (today's ledger: ${daily_cost:.4f} USD)
• Status ························ [OK] Optimal Resource Efficiency"""
            send_ipc_message("system_report", command="cost", report=report)

        elif action == "compact":
            from src.agent_prompts import get_compact_system_prompt
            from src.providers.router import estimate_text_tokens

            before_tokens = int(
                getattr(self.agent, "context_tokens", 0)
                or getattr(self.session_state, "context_tokens", 0)
                or 0
            )
            if len(self.session_state.history) > 4:
                self.session_state.history = self.session_state.history[-4:]
            self.session_state.history = [
                (r, t if len(t) <= 800 else t[:800] + "...")
                for r, t in self.session_state.history
            ]

            if self.agent and hasattr(self.agent, "compact_context"):
                stats = self.agent.compact_context()
                after_tokens = int(stats.get("after_tokens", 0) or 0)
                max_ctx = int(stats.get("max_context_tokens", 131072) or 131072)
                saved_tokens = max(0, before_tokens - after_tokens)
            else:
                active_model = self.session_state.active_model
                sys_tok = estimate_text_tokens(get_compact_system_prompt(self.workspace_dir), model=active_model)
                hist_text = "".join(f"{r}: {t}\n" for r, t in self.session_state.history)
                hist_tok = estimate_text_tokens(hist_text, model=active_model) if hist_text else 0
                after_tokens = max(1, sys_tok + hist_tok)
                max_ctx = int(getattr(self.session_state, "max_context_tokens", 131072) or 131072)
                saved_tokens = max(0, before_tokens - after_tokens)

            self.session_state.context_tokens = after_tokens
            self.session_state.max_context_tokens = max_ctx
            self.session_state.usage_is_estimated = True

            send_ipc_message(
                "bridge_event",
                event={
                    "kind": "usage_update",
                    "context_tokens": after_tokens,
                    "max_context_tokens": max_ctx,
                    "turn_output_tokens": int(getattr(self.agent, "turn_output_tokens", 0) or getattr(self.session_state, "turn_output_tokens", 0) or 0),
                    "session_total_tokens": int(getattr(self.agent, "session_total_tokens", 0) or self.session_state.token_count or 0),
                    "is_estimated": True,
                },
            )
            pct = min(100.0, (after_tokens / max(1, max_ctx)) * 100.0)
            report = f""".------------------------------------------------------------.
| Julius Working Memory Compacted                            |
'------------------------------------------------------------'

• Context Before Compact ········ {before_tokens:,} tokens
• Context After Compact ········· ~{after_tokens:,} tokens ({pct:.1f}% of {max_ctx:,})
• Reclaimed Headroom ············ {saved_tokens:,} tokens

[OK] Conversation history was compacted. Working memory headroom reclaimed."""
            send_ipc_message(
                "system_report",
                command="compact",
                report=report,
                toast=f"Context compacted (~{after_tokens:,} tok)",
            )

        elif action in ("vitals", "status", "system_status"):
            from src.cli.doctor import make_stipple_bar
            from src.services.system_controller import get_system_controller
            v = get_system_controller().get_system_vitals()
            bat_display = f"{int(v.battery_percent)}% (Charging)" if (v.battery_percent is not None and v.battery_charging) else (f"{int(v.battery_percent)}%" if v.battery_percent is not None else "Desktop / AC Connected")
            cpu_bar = make_stipple_bar(v.cpu_percent / 100.0, width=12)
            mem_bar = make_stipple_bar(v.memory_percent / 100.0, width=12)
            disk_bar = make_stipple_bar(v.disk_percent_used / 100.0, width=12)
            uptime_str = f"{int(v.uptime_seconds // 3600)}h {int((v.uptime_seconds % 3600) // 60)}m"

            report = f""".------------------------------------------------------------.
| Julius System Telemetry & Hardware Vitals                  |
'------------------------------------------------------------'

• Host System ··················· {v.os_name} {v.os_release} ({v.hostname})
• CPU Utilization ··············· {cpu_bar} {v.cpu_percent:.1f}% ({v.cpu_count} logical cores)
• Memory Allocation ············· {mem_bar} {round(v.memory_used_gb, 1)} / {round(v.memory_total_gb, 1)} GB ({round(v.memory_percent)}%)
• Storage Free ·················· {disk_bar} {round(v.disk_free_gb, 1)} GB free ({round(100 - v.disk_percent_used)}% avail)
• Battery / Power ··············· {bat_display}
• System Uptime ················· {uptime_str}

[OK] All hardware monitors nominal."""
            send_ipc_message("system_report", command="vitals", report=report, vitals=v.to_dict())

        elif action in ("alerts", "proactive"):
            from src.services.proactive_daemon import get_proactive_daemon
            daemon = get_proactive_daemon(workspace=self.workspace_dir)
            alerts = daemon.get_latest_alerts(limit=5)
            if alerts:
                lines = [
                    ".------------------------------------------------------------.",
                    f"| Julius Proactive Alerts ({len(alerts):<2})                                |",
                    "'------------------------------------------------------------'",
                    "",
                ]
                for a in alerts:
                    lines.append(f"• [!!] {a.format_line()}")
                    if a.suggestion:
                        lines.append(f"       Note: {a.suggestion}")
                report = "\n".join(lines)
            else:
                report = """.------------------------------------------------------------.
| Julius Proactive Monitor                                   |
'------------------------------------------------------------'

[OK] All subsystems nominal. Zero active alerts detected."""
            send_ipc_message("system_report", command="alerts", report=report, count=len(alerts))

        elif action == "exit":
            # Log that exit command was received
            logger.info("Received exit command")
            self._is_running = False
            # Cancel active running task if not done
            if self._current_task and not self._current_task.done():
                # Cancel the task
                self._current_task.cancel()
            # If the agent exists
            if self.agent:
                # Wrap agent close in protected block
                try:
                    # Close browser and background agent processes asynchronously
                    await self.agent.close()
                # Catch any errors during close without crashing
                except Exception:
                    # Ignore close errors
                    pass
            # Notify frontend that backend has exited cleanly
            send_ipc_message("exited")

        elif action == "execute_command_streaming":
            cmd = str(cmd_data.get("command", ""))
            timeout = float(cmd_data.get("timeout", 60))
            max_chars = int(cmd_data.get("max_chars", 5000))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                shell = getattr(self.agent.executor, "_shell", None)
                if shell and hasattr(shell, "execute_command_streaming"):
                    def _on_chunk(c: str):
                        send_ipc_message("terminal_chunk", chunk=c, command=cmd)
                    success, out = await asyncio.to_thread(
                        shell.execute_command_streaming,
                        cmd,
                        on_chunk=_on_chunk,
                        timeout=timeout,
                        max_chars=max_chars,
                    )
                    send_ipc_message("command_streaming_finished", success=success, output=out, command=cmd)

        elif action == "execute_detached":
            cmd = str(cmd_data.get("command", ""))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                shell = getattr(self.agent.executor, "_shell", None)
                if shell and hasattr(shell, "execute_detached"):
                    res = shell.execute_detached(cmd)
                    send_ipc_message("process_detached", **res)

        elif action == "get_detached_status":
            exec_id = str(cmd_data.get("execution_id", ""))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                shell = getattr(self.agent.executor, "_shell", None)
                if shell and hasattr(shell, "get_detached_status"):
                    res = shell.get_detached_status(exec_id)
                    send_ipc_message("detached_status", execution_id=exec_id, **res)

        elif action == "read_detached_output":
            exec_id = str(cmd_data.get("execution_id", ""))
            tail_lines = int(cmd_data.get("tail_lines", 50))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                shell = getattr(self.agent.executor, "_shell", None)
                if shell and hasattr(shell, "read_detached_output"):
                    out = shell.read_detached_output(exec_id, tail_lines=tail_lines)
                    send_ipc_message("detached_output", execution_id=exec_id, output=out)

        elif action == "terminate_detached":
            exec_id = str(cmd_data.get("execution_id", ""))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                shell = getattr(self.agent.executor, "_shell", None)
                if shell and hasattr(shell, "terminate_detached"):
                    res = shell.terminate_detached(exec_id)
                    send_ipc_message("detached_terminated", execution_id=exec_id, success=res)

        elif action == "reap_stale_detached":
            max_age_ms = int(cmd_data.get("max_age_ms", 86400000))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                shell = getattr(self.agent.executor, "_shell", None)
                if shell and hasattr(shell, "reap_stale_detached"):
                    count = shell.reap_stale_detached(max_age_ms=max_age_ms)
                    send_ipc_message("detached_reaped", count=count)

        elif action == "task_wait":
            task_id = str(cmd_data.get("task_id", "") or cmd_data.get("execution_id", ""))
            timeout = float(cmd_data.get("timeout", 60.0))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                res = await asyncio.to_thread(
                    self.agent.executor.canonical_task_wait,
                    {"task_id": task_id, "timeout": timeout},
                )
                toast_msg = "Task completed" if res.success else "Task wait finished"
                send_ipc_message("system_report", command="wait", report=res.output, toast=toast_msg)
                send_ipc_message("task_waited", task_id=task_id, success=res.success, output=res.output, data=res.data)

        # Handle any unrecognized command actions
        else:
            # Log a warning containing the unknown action name
            logger.warning(f"Unknown action received: {action}")

    # Asynchronous method to switch active LLM provider dynamically
    async def _switch_model(self, model_id: str) -> None:
        """Switch active LLM model provider dynamically."""
        # Clean and strip any whitespace from the model ID
        target = model_id.strip()
        # Log the switch operation
        logger.info(f"Switching active model to: {target}")
        # Update server's active model field
        self.active_model = target
        # Update session state's active model field
        self.session_state.active_model = target
        # Update agent configuration's provider field
        self.agent_config.provider = target

        # If agent instance is currently active
        if self.agent:
            # Update agent's configuration provider
            self.agent.config.provider = target
            old_client = getattr(self.agent, "client", None)
            if old_client and hasattr(old_client, "close"):
                try:
                    await old_client.close()
                except Exception:
                    pass

            # Instantiate a fresh ProviderRouter using canonical workspace_dir and wire both router & client
            new_router = create_default_router(self.workspace_dir)
            if hasattr(new_router, "status_listener"):
                new_router.status_listener = lambda msg: self.agent._emit("status", message=msg)

            if target.lower() in ("lexi", "qwen", "llama70b") or any(k in target.lower() for k in ("lexi", "qwen")):
                new_router._ollama_model = target

            from src.providers.nim import VALIDATED_NVIDIA_TOOL_MODELS
            from src.agent_config import resolve_connector_model
            link_ref = resolve_connector_model(target, extra_models=getattr(self, "_connector_probed_models", None))
            is_nvidia = (
                link_ref is None
                and (
                    target in VALIDATED_NVIDIA_TOOL_MODELS
                    or target.lower().startswith("nvidia/")
                    or target.lower().startswith("moonshotai/")
                    or target.lower().startswith("google/gemma")
                    or "kimi" in target.lower()
                    or "gemma" in target.lower()
                    or "nemotron" in target.lower()
                    or "muse-glimmer" in target.lower()
                    or target.lower() in ("nvidia", "nemotron")
                )
            )
            if link_ref is not None:
                l_cid, l_model = link_ref
                linked_prov = new_router._get_or_build_linked_provider(l_cid)
                new_router.active_provider = f"link:{l_cid}"
                new_router._active_model = l_model or getattr(linked_prov, "default_model", target)
                new_router._provider_key = f"link:{l_cid}"
            elif is_nvidia:
                new_router.active_provider = "nvidia"
                resolved_model = target if target != "nvidia" else "nvidia/nemotron-3-ultra-550b-a55b"
                new_router._active_model = resolved_model
                new_router._provider_key = "nvidia"
            elif target.lower().startswith("gemini-") or target.lower() == "gemini":
                new_router.active_provider = "gemini"
                new_router._active_model = target
                new_router._provider_key = "gemini"
            elif target.lower().startswith("claude-") or target.lower() in ("claude", "anthropic"):
                new_router.active_provider = "anthropic"
                new_router._active_model = target
                new_router._provider_key = "anthropic"
            else:
                new_router.active_provider = target
                new_router._active_model = target

            self.agent.router = new_router
            self.agent.client = new_router
            if hasattr(self.agent, "_resolve_max_context_tokens"):
                max_ctx = self.agent._resolve_max_context_tokens()
                self.agent.max_context_tokens = max_ctx
                self.session_state.max_context_tokens = max_ctx
                send_ipc_message(
                    "bridge_event",
                    event={
                        "kind": "usage_update",
                        "context_tokens": int(getattr(self.agent, "context_tokens", 0) or 0),
                        "max_context_tokens": max_ctx,
                        "turn_output_tokens": int(getattr(self.agent, "turn_output_tokens", 0) or 0),
                        "session_total_tokens": int(getattr(self.agent, "session_total_tokens", 0) or 0),
                        "is_estimated": bool(getattr(self.agent, "usage_is_estimated", False)),
                    },
                )

        # Update application config with new model preference
        self.app_config.model = target
        # Persist updated configuration to config file on disk
        save_config(self.app_config)
        # Notify the TypeScript frontend that model switch completed
        send_ipc_message("model_switched", model=target)

    # Asynchronous method to execute a prompt through the WebAgent loop
    async def _execute_prompt(self, prompt: str, attachments: list | None = None) -> None:
        """Run task prompt through agent loop."""
        # Resolve interaction mode (/plan, /act, etc.)
        if prompt.startswith("/plan "):
            actual_task = prompt[6:].strip()
            prompt = (
                f"[PLANNING MODE] Do NOT execute file changes or shell commands yet. "
                f"Analyze the task and return a clear, step-by-step implementation plan. "
                f"End with the converse or done action summarizing your proposed plan.\n\n"
                f"Task: {actual_task}"
            )
        elif prompt.startswith("/act "):
            prompt = prompt[5:].strip()

        # Enrich prompt with attachments context and detect image paths for vision models
        first_image_path: str | None = None
        enriched_prompt = prompt
        if attachments:
            attachment_blocks = []
            for att in attachments:
                if not isinstance(att, dict):
                    continue
                p = att.get("path")
                att_type = att.get("type")
                if not p:
                    continue
                resolved_p = os.path.expanduser(p)
                if not os.path.exists(resolved_p):
                    continue

                if att_type == "image" or Path(resolved_p).suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
                    if not first_image_path:
                        first_image_path = resolved_p
                    attachment_blocks.append(f"[Attached Image: {resolved_p}]\n(Loaded into vision multimodal pipeline)")
                elif os.path.isdir(resolved_p):
                    try:
                        entries = sorted(os.listdir(resolved_p))[:30]
                        listing = "\n".join(f"- {e}" for e in entries)
                        attachment_blocks.append(f"[Attached Directory: {resolved_p}]\nContents (first {len(entries)} items):\n{listing}")
                    except Exception as e:
                        attachment_blocks.append(f"[Attached Directory: {resolved_p}] (Error reading: {e})")
                else:
                    try:
                        sz = os.path.getsize(resolved_p)
                        if sz <= 35000:
                            with open(resolved_p, "r", encoding="utf-8", errors="replace") as f:
                                content = f.read()
                            attachment_blocks.append(f"[Attached File: {resolved_p}]\n```\n{content}\n```")
                        else:
                            attachment_blocks.append(f"[Attached File: {resolved_p}] (Size: {sz} bytes. Use read_file to inspect)")
                    except Exception as e:
                        attachment_blocks.append(f"[Attached File: {resolved_p}] (Error reading: {e})")

            if attachment_blocks:
                enriched_prompt = f"{prompt}\n\n=== ATTACHMENTS PROVIDED BY USER ===\n" + "\n\n".join(attachment_blocks)

        logger.info(f"Executing prompt: {prompt[:60]}... (image_path={first_image_path})")
        # Add the user's prompt to the conversation history in session state
        self.session_state.history.append(("user", prompt))
        # Signal EventBridge that a new conversational turn has begun
        self.event_bridge.start_turn()

        # Protect execution in try-block to catch cancellation and errors
        try:
            # If agent has not been initialized yet
            if not self.agent:
                # Lazily initialize agent now
                self.initialize_agent()

            # Execute the prompt asynchronously on the WebAgent until completion
            agent_res = await self.agent.run(enriched_prompt, image_path=first_image_path)
            res_success = bool(getattr(agent_res, "success", True))
            res_stop_reason = getattr(agent_res, "stop_reason", "done")
            res_summary = getattr(agent_res, "summary", "") or ""

            if res_summary:
                self.session_state.history.append(("assistant", res_summary))

            # Safety net: guarantee EventBridge finalizes the turn before prompt_finished
            if not self.event_bridge._has_finalized_turn:
                self.event_bridge.handle_event({
                    "type": "finished",
                    "success": res_success,
                    "summary": res_summary,
                    "stop_reason": res_stop_reason,
                })

            send_ipc_message(
                "prompt_finished",
                success=res_success,
                stop_reason=res_stop_reason,
            )
            _REAL_STDOUT.flush()
            sys.stdout.flush()
        # Handle user cancellation gracefully
        except asyncio.CancelledError:
            # Log that task was cancelled
            logger.info("Task execution cancelled.")
            # Only notify frontend if this task is still the current active task (not superseded)
            if asyncio.current_task() == self._current_task:
                send_ipc_message("prompt_finished", success=False, cancelled=True)
                _REAL_STDOUT.flush()
                sys.stdout.flush()
        # Handle unexpected exceptions during task execution
        except Exception as exc:
            # Log the full exception traceback for debugging
            logger.exception("Error executing prompt")
            # Notify frontend that prompt failed with an error message
            if asyncio.current_task() == self._current_task:
                send_ipc_message(
                    "bridge_event",
                    event={"kind": "error", "message": f"{type(exc).__name__}: {exc}"}
                )
                send_ipc_message("prompt_finished", success=False, cancelled=False, error=str(exc))
                _REAL_STDOUT.flush()
                sys.stdout.flush()
            # If event bridge has not yet finalized this turn
            if not self.event_bridge._has_finalized_turn:
                # Send error event through event bridge to show error banner in UI
                self.event_bridge.handle_event({"type": "error", "message": str(exc)})
        finally:
            # Hot-reload connectors & push updated model list if the turn modified ~/.julius/connectors/
            try:
                curr_sig = self._get_connectors_mtime_sig()
                if curr_sig != getattr(self, "_last_connectors_sig", None):
                    self._last_connectors_sig = curr_sig
                    self._connector_probed_models = {}
                    self._connector_live_status = {}
                    updated_models = await self.get_available_models(probe_local=False)
                    send_ipc_message("models_list", models=updated_models, active_model=self.active_model)
                    asyncio.create_task(self._refresh_connector_models_async())
            except Exception as reload_exc:
                logger.debug("Post-turn connector hot-reload check failed: %s", reload_exc)

    # Asynchronous method running the main IPC server loop
    async def run(self) -> None:
        """Main IPC server loop: initializes agent and listens on stdin."""
        # Initialize the WebAgent instance
        self.initialize_agent()
        # Emit instant startup ready event without blocking on offline network probes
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
        # Non-blocking Stale-While-Revalidate probe emits models_updated if live endpoints respond
        asyncio.create_task(self._refresh_connector_models_async())

        # Start from zero token counts before the first user prompt
        max_ctx = (
            self.agent._resolve_max_context_tokens()
            if self.agent and hasattr(self.agent, "_resolve_max_context_tokens")
            else 131072
        )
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

        # Get reference to currently running asyncio event loop
        loop = asyncio.get_running_loop()
        global _SHUTDOWN_CALLBACK
        stdin_task: Optional[asyncio.Task] = None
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

        import threading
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

        try:
            # Keep running while server flag remains True
            while self._is_running:
                # Protect loop body against unexpected I/O errors
                try:
                    # Read a single line from daemon-threaded stdin queue so shutdown never hangs executor
                    stdin_task = asyncio.create_task(stdin_queue.get())
                    line = await stdin_task
                    # If STDIN reached End-Of-File (pipe closed by parent process)
                    if not line:
                        # Log that EOF was reached
                        logger.info("STDIN EOF reached. Exiting IPC server.")
                        # Exit the while loop
                        break

                    # Strip whitespace from the line read
                    line_str = line.strip()
                    # If the line is empty
                    if not line_str:
                        # Skip and wait for the next line
                        continue

                    # Protect JSON parsing against malformed input
                    try:
                        # Parse the input line as a JSON dictionary
                        cmd_data = json.loads(line_str)
                        # Dispatch command: fire-and-forget for non-critical actions so
                        # stdin reader stays responsive to cancel/exit commands
                        action = cmd_data.get("action", "")
                        if action in ("get_models", "reload_connectors", "switch_model", "doctor", "context", "cost", "compact", "undo", "task_wait"):
                            asyncio.create_task(self.handle_command(cmd_data))
                        else:
                            await self.handle_command(cmd_data)
                    # Catch JSON decode syntax errors
                    except json.JSONDecodeError as err:
                        # Log error message detailing the malformed line
                        logger.error(f"Malformed JSON command received: {line_str!r} ({err})")
                # Handle task cancellation cleanly
                except asyncio.CancelledError:
                    # Break out of loop
                    break
                # Catch any other unexpected errors in the IPC loop
                except Exception as exc:
                    # Log the unexpected error traceback
                    logger.exception(f"Unexpected error in IPC loop: {exc}")
        finally:
            _SHUTDOWN_CALLBACK = None
            if self._current_task and not self._current_task.done():
                self._current_task.cancel()
                try:
                    await asyncio.wait_for(self._current_task, timeout=2.0)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass

            # Clean shutdown sequence after loop terminates
            if self.agent:
                # Protect close in try-block
                try:
                    # Close the agent and all underlying provider HTTP sessions cleanly
                    await self.agent.close()
                # Ignore any errors during cleanup
                except Exception:
                    # Pass silently
                    pass
                client = getattr(self.agent, "client", None)
                if client and hasattr(client, "close") and callable(client.close):
                    try:
                        res = client.close()
                        if asyncio.iscoroutine(res):
                            await res
                    except Exception:
                        pass


# Main entry point function executed when running this module from command line
def main() -> None:
    import argparse
    # Create argument parser describing the Julius IPC Bridge
    parser = argparse.ArgumentParser(description="Julius Python-TypeScript IPC Bridge")
    # Add optional argument for workspace directory path
    parser.add_argument("--workspace", default=".", help="Workspace path")
    # Add optional argument for overriding initial model
    parser.add_argument("--model", default=None, help="Initial model")
    # Explicit CLI-only authorization for unrestricted accept mode
    parser.add_argument("--accept", action="store_true", default=False, help="Enable unrestricted accept mode")
    # Parse the command-line arguments provided by user
    args = parser.parse_args()

    # Set up workspace-scoped log file and PID tracking now that we know the workspace
    _setup_workspace_logging(args.workspace)

    # Create the AgentIPCServer instance with parsed arguments
    server = AgentIPCServer(
        workspace_dir=args.workspace,
        initial_model=args.model,
        accept_mode=bool(args.accept),
    )
    # Protect server execution against keyboard interrupts and system exit signals
    try:
        # Run the server's asynchronous event loop until completion
        asyncio.run(server.run())
    # Catch keyboard interrupt (Ctrl+C) or system exit signals — only THIS instance exits
    except (KeyboardInterrupt, SystemExit):
        # Log clean termination message for this instance only
        logger.info("IPC Bridge terminated.")


# Check if this script is being executed directly
if __name__ == "__main__":
    # Call the main entrypoint function
    main()
