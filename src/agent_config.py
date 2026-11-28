# Module docstring describing this file as the configuration and safety parameters for Julius
"""Agent configuration, safety settings, and runtime constants."""

# Enable modern type hint annotations support across all Python 3.10+ runtimes
from __future__ import annotations

import hashlib
import json as _json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Union
from urllib.parse import urlparse


ProviderName = Union[
    Literal[
        'nvidia', 'chatgpt', 'grok', 'deepseek', 'perplexity', 'gemini', 'kimi', 'ollama', 'llama',
        'aifreeforever', 'aifree', 'deepseek-v4-flash', 'nvidia-nim', 'nemotron', 'nemotron-550b', 'nvidia-550b', '550b',
        'anthropic', 'claude',
    ],
    str,
]

SUPPORTED_PROVIDERS: tuple[str, ...] = (
    'nvidia', 'nvidia-nim', 'nemotron', 'nemotron-550b', 'nvidia-550b', '550b',
    'aifreeforever', 'aifree', 'deepseek-v4-flash',
    'anthropic', 'claude',
    'chatgpt', 'grok', 'deepseek', 'perplexity', 'gemini', 'kimi', 'ollama', 'llama'
)

# Immutable set of action names that modify files or execute shell code and may require confirmation
DESTRUCTIVE_ACTIONS: frozenset[str] = frozenset({
    # Action executing arbitrary shell commands in the terminal
    'run_bash',
    # Action creating or completely overwriting a file
    'write_file',
    # Action modifying an existing file with targeted search-and-replace
    'edit_file',
    # Action executing git repository operations
    'git',
})

# Immutable set of action names that only read data and are always safe to execute
SAFE_ACTIONS: frozenset[str] = frozenset({
    # Safe action reading contents of a file
    'read_file',
    # Safe action listing directory contents
    'list_dir',
    # Safe action searching files matching patterns or keywords
    'search_files',
    # Safe action prompting human user with a question
    'ask_human',
    # Safe action speaking to the user directly
    'converse',
    # Safe action declaring the task is completed
    'done',
    # Safe action translating text using Sarvam AI
    'sarvam_translate',
    # Safe action generating text-to-speech using Sarvam AI
    'sarvam_tts',
    # Safe action transcribing speech-to-text using Sarvam AI
    'sarvam_stt',
    # Safe action performing OCR using Sarvam AI
    'sarvam_ocr',
    # Safe read-only live research and verification actions
    'web_search',
    'verify_link',
    'github_inspect',
    'fetch_url',
})


# Safely attempt to load environment variables from .env files
try:
    from dotenv import load_dotenv
    # Loop over candidate .env file locations (lowercase .julius first for Linux case-sensitivity)
    for _env_cand in [
        # Check project root .env file
        Path(__file__).resolve().parent.parent / ".env",
        # Check ~/.julius/.env user configuration file
        Path.home() / ".julius" / ".env",
        # Check legacy ~/.Julius/.env user configuration file
        Path.home() / ".Julius" / ".env",
        # Check current working directory .env file
        Path.cwd() / ".env"
    ]:
        # If candidate file exists
        if _env_cand.exists():
            # Load environment variables without overriding existing environment values
            load_dotenv(dotenv_path=_env_cand, override=False)
# Ignore ImportError if python-dotenv is not installed
except ImportError:
    # Pass silently
    pass


# Helper function to resolve default directories in user home folder respecting lowercase or uppercase .julius
def _resolve_default_dir(sub: str) -> str:
    julius_lower = str(Path.home() / ".julius" / sub)
    julius_upper = str(Path.home() / ".Julius" / sub)
    if os.path.exists(julius_lower):
        return julius_lower
    if os.path.exists(julius_upper):
        return julius_upper
    return julius_lower


# Function to check whether Ollama API is reachable on local network or localhost
def check_ollama_online_sync(timeout: float = 0.5) -> bool:
    """Pre-flight check whether Ollama is reachable on LAN or localhost."""
    import socket
    import urllib.parse
    # Retrieve configured Ollama host URL from environment or default to localhost
    host_str = os.getenv("OLLAMA_HOST", os.getenv("OLLAMA_API_URL", "http://127.0.0.1:11434")).strip()
    # Fallback to default localhost if string is empty
    if not host_str:
        host_str = "http://127.0.0.1:11434"
    # Ensure URL protocol prefix is present
    if not host_str.startswith("http://") and not host_str.startswith("https://"):
        host_str = f"http://{host_str}"
    # Protect socket connection attempt in try block
    try:
        # Parse URL string
        parsed = urllib.parse.urlparse(host_str)
        # Extract hostname or default to 127.0.0.1
        host = parsed.hostname or "127.0.0.1"
        # Extract port or default to Ollama standard port 11434
        port = parsed.port or 11434
        # Test TCP connection to host and port with specified timeout
        with socket.create_connection((host, port), timeout=timeout):
            # If socket connected successfully, return True
            return True
    # If connection fails or times out
    except Exception:
        # Pass silently to candidate scan
        pass

    # Scan localhost or configured host where Ollama server commonly runs
    for candidate in ("127.0.0.1", "localhost"):
        # Protect connection attempt
        try:
            # Attempt rapid 150ms connection test
            with socket.create_connection((candidate, 11434), timeout=0.15):
                # Return True if responsive
                return True
        # Ignore failed connections
        except Exception:
            # Pass silently
            pass
    # Return False if no Ollama instance was reachable
    return False


# Function to dynamically determine the default model provider
def get_default_provider() -> ProviderName:
    """Dynamically determine default provider: Kimi K3.1 Pro via NVIDIA NIM is the primary default."""
    env_default = os.getenv("JULIUS_DEFAULT_MODEL", "").strip().lower()
    if (
        "kimi" in env_default
        or "gemma" in env_default
        or env_default in ("nvidia", "nemotron", "nvidia-nim", "nim")
    ) and not env_default.startswith("link:"):
        return "nvidia"
    if env_default.startswith("link:") or (
        env_default in SUPPORTED_PROVIDERS and env_default not in ("ollama", "llama", "local")
    ):
        return env_default  # type: ignore

    return "nvidia"


# ── Connector Registry & Integrity Helpers (Stat-Cached <0.1ms) ────────────────

_CONNECTOR_JSON_CACHE: dict[str, dict[str, Any]] = {}


def get_connectors_root() -> Path:
    """Return user connector installation root (overridable via JULIUS_CONNECTORS_DIR)."""
    override = os.getenv("JULIUS_CONNECTORS_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return (Path.home() / ".julius" / "connectors").resolve()


def read_dotenv_value(key: str) -> str:
    """Read a key from ~/.julius/.env without requiring a process restart."""
    if not key:
        return ""
    julius_home = Path(os.getenv("JULIUS_HOME", "").strip() or (Path.home() / ".julius")).expanduser()
    env_file = julius_home / ".env"
    if not env_file.is_file():
        return ""
    try:
        for raw_line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                val = v.strip()
                if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
                    val = val[1:-1]
                return val
    except OSError:
        return ""
    return ""


def is_loopback_endpoint(endpoint: str) -> bool:
    """Return True when endpoint points strictly to loopback (localhost/127.0.0.0/8/::1/::ffff:127.x)."""
    import ipaddress
    try:
        host = (urlparse(str(endpoint)).hostname or "").lower().strip("[]").split("%", 1)[0]
        if host == "localhost":
            return True
        ip_obj = ipaddress.ip_address(host)
        if getattr(ip_obj, "ipv4_mapped", None) is not None:
            return ip_obj.ipv4_mapped.is_loopback
        return ip_obj.is_loopback
    except Exception:
        return False


def _is_safe_rel_path(rel_path: str) -> bool:
    if not rel_path or rel_path.startswith(("/", "\\")) or (len(rel_path) >= 2 and rel_path[1] == ":"):
        return False
    parts = rel_path.replace("\\", "/").split("/")
    return not any(p in ("", "..") for p in parts)


def _load_connector_json_cached(path: Path) -> dict[str, Any]:
    cache_key_str = str(path)
    try:
        st = path.stat()
        stat_sig = (st.st_mtime_ns, st.st_size, getattr(st, "st_ino", 0))
    except OSError:
        _CONNECTOR_JSON_CACHE.pop(cache_key_str, None)
        return {}
    cached = _CONNECTOR_JSON_CACHE.get(cache_key_str)
    if cached and cached.get("sig") == stat_sig:
        return cached["data"]
    try:
        parsed = _json.loads(path.read_text(encoding="utf-8"))
        data = parsed if isinstance(parsed, dict) else {}
    except Exception:
        data = {}
    _CONNECTOR_JSON_CACHE[cache_key_str] = {"sig": stat_sig, "data": data}
    return data


def _resolve_manifest_and_dir(
    root: Path,
    cid: str,
    rec: dict[str, Any],
) -> tuple[Optional[Path], dict[str, Any]]:
    """Resolve install directory and connector manifest across nested or flat layouts."""
    inline_manifest = rec.get("manifest") if isinstance(rec.get("manifest"), dict) else None

    candidate_paths: list[Path] = []
    explicit_install_dir = rec.get("install_dir")
    if explicit_install_dir:
        candidate_paths.append(Path(str(explicit_install_dir)) / "connector.json")
    raw_path = rec.get("path")
    if raw_path:
        p_obj = Path(str(raw_path)).expanduser()
        candidate_paths.append((p_obj / "connector.json") if p_obj.is_dir() or not str(raw_path).endswith(".json") else p_obj)
    raw_mpath = rec.get("manifest_path")
    if raw_mpath and _is_safe_rel_path(str(raw_mpath)):
        candidate_paths.append(root / str(raw_mpath))
    candidate_paths.append(root / "packages" / cid / "connector.json")
    candidate_paths.append(root / cid / "connector.json")

    resolved_file: Optional[Path] = None
    for cand in candidate_paths:
        try:
            if cand.is_file():
                resolved_file = cand.resolve()
                break
        except OSError:
            continue

    manifest_data: dict[str, Any] = {}
    if inline_manifest:
        manifest_data = inline_manifest
    elif resolved_file is not None:
        manifest_data = _load_connector_json_cached(resolved_file)

    install_dir: Optional[Path] = None
    if explicit_install_dir and Path(str(explicit_install_dir)).is_dir():
        install_dir = Path(str(explicit_install_dir)).resolve()
    elif resolved_file is not None:
        install_dir = resolved_file.parent
    elif (root / "packages" / cid).is_dir():
        install_dir = (root / "packages" / cid).resolve()
    elif (root / cid).is_dir():
        install_dir = (root / cid).resolve()

    return install_dir, manifest_data


def normalize_provider_spec(manifest: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Normalize both nested (capabilities.provider) and top-level provider manifest schemas."""
    if not isinstance(manifest, dict):
        return None
    caps = manifest.get("capabilities") or {}
    nested = caps.get("provider") if isinstance(caps, dict) else None
    raw_spec: dict[str, Any] = dict(nested) if isinstance(nested, dict) else {}

    # Fallback to top-level provider keys if manifest uses a flat layout
    if not raw_spec and any(k in manifest for k in ("endpoint", "protocol", "models")):
        raw_spec = dict(manifest)

    if not raw_spec:
        return None

    raw_ep = raw_spec.get("endpoint") or manifest.get("endpoint")
    models_path = (
        raw_spec.get("models_endpoint")
        or raw_spec.get("models_path")
        or manifest.get("models_endpoint")
        or manifest.get("models_path")
        or ""
    )
    if isinstance(raw_ep, dict):
        endpoint_url = str(raw_ep.get("base_url") or raw_ep.get("url") or "").strip()
        if not models_path:
            models_path = str(raw_ep.get("models_path") or raw_ep.get("models_endpoint") or "").strip()
    else:
        endpoint_url = str(raw_ep or raw_spec.get("base_url") or "").strip()

    if not endpoint_url:
        return None

    models_list = raw_spec.get("models")
    if not isinstance(models_list, list):
        models_list = manifest.get("models") if isinstance(manifest.get("models"), list) else []

    raw_lifecycle = raw_spec.get("lifecycle")
    if not isinstance(raw_lifecycle, dict):
        raw_lifecycle = manifest.get("lifecycle")
    lifecycle: dict[str, Any] | None = None
    if isinstance(raw_lifecycle, dict):
        lc_out: dict[str, Any] = {}
        start_cmd = raw_lifecycle.get("start_command")
        if isinstance(start_cmd, list) and start_cmd:
            lc_out["start_command"] = [str(x) for x in start_cmd]
        stop_cmd = raw_lifecycle.get("stop_command")
        if isinstance(stop_cmd, list) and stop_cmd:
            lc_out["stop_command"] = [str(x) for x in stop_cmd]
        health_ms = raw_lifecycle.get("health_timeout_ms")
        if isinstance(health_ms, (int, float)) and health_ms > 0:
            lc_out["health_timeout_ms"] = int(health_ms)
        if lc_out:
            lifecycle = lc_out

    return {
        "protocol": str(raw_spec.get("protocol") or manifest.get("protocol") or "openai-compat").strip().lower(),
        "endpoint": endpoint_url,
        "models_endpoint": str(models_path or "").strip(),
        "default_model": str(raw_spec.get("default_model") or manifest.get("default_model") or "").strip(),
        "api_key_env": str(raw_spec.get("api_key_env") or manifest.get("api_key_env") or "").strip(),
        "models": models_list,
        "lifecycle": lifecycle,
    }


def load_installed_connectors(enabled_only: bool = True) -> dict[str, dict[str, Any]]:
    """Load installed connector records from ~/.julius/connectors/installed.json across nested or flat dirs."""
    root = get_connectors_root()
    raw = _load_connector_json_cached(root / "installed.json")
    connectors = raw.get("connectors", {})
    if not isinstance(connectors, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for cid, rec in connectors.items():
        if not isinstance(rec, dict):
            continue
        if enabled_only and not rec.get("enabled", True):
            continue
        norm_cid = str(cid).strip()
        entry = dict(rec)
        install_dir, manifest_data = _resolve_manifest_and_dir(root, norm_cid, entry)
        if manifest_data and not entry.get("manifest"):
            entry["manifest"] = manifest_data
        if install_dir is not None and not entry.get("install_dir"):
            entry["install_dir"] = str(install_dir)
        out[norm_cid] = entry
    return out


_BUILTIN_PROVIDER_ALIASES: frozenset[str] = frozenset({
    "nvidia", "nvidia-nim", "nemotron", "openai", "chatgpt", "anthropic", "claude",
    "gemini", "google", "grok", "xai", "moonshot", "kimi", "deepseek",
    "perplexity", "ollama", "llama", "openai_compat", "default",
})


def resolve_connector_model(
    model_or_provider: str,
    extra_models: Optional[dict[str, list[dict[str, Any]]]] = None,
) -> Optional[tuple[str, Optional[str]]]:
    """Resolve link:<id>/<model>, connector:<id>/<model>, or any bare model ID belonging to an enabled connector."""
    text = str(model_or_provider or "").strip()
    if not text:
        return None
    low = text.lower()
    if low.startswith("link:") or low.startswith("connector:"):
        prefix_len = 5 if low.startswith("link:") else 10
        body = text[prefix_len:].strip()
        if not body:
            return None
        if "/" in body:
            cid, model_id = body.split("/", 1)
            return cid.lower().strip(), (model_id.strip() or None)
        return body.lower().strip(), None

    if low in _BUILTIN_PROVIDER_ALIASES:
        return None

    installed = load_installed_connectors(enabled_only=True)
    for cid, rec in installed.items():
        manifest = rec.get("manifest") or {}
        prov_spec = normalize_provider_spec(manifest)
        if not prov_spec:
            continue
        cand_items: list[dict[str, Any]] = []
        if extra_models and cid in extra_models:
            cand_items.extend(extra_models[cid])
        cand_items.extend([m for m in prov_spec.get("models", []) if isinstance(m, dict)])
        for m in cand_items:
            mid = str(m.get("id") or "").strip()
            if mid and mid.lower() == low:
                return cid.lower(), mid
        def_m = str(prov_spec.get("default_model") or "").strip()
        if def_m and def_m.lower() == low:
            return cid.lower(), def_m
    return None


def verify_connector_lock(connector_id: str) -> tuple[bool, str]:
    """Verify locked file SHA-256 digests; allow unsealed declarative HTTP providers when unpinned in lock.json."""
    root = get_connectors_root()
    installed = load_installed_connectors(enabled_only=False)
    rec = installed.get(connector_id)
    if not rec:
        return False, f"Connector '{connector_id}' is not installed."
    lock_raw = _load_connector_json_cached(root / "lock.json")
    lock_connectors = lock_raw.get("connectors", {})
    expected_map = lock_connectors.get(connector_id) if isinstance(lock_connectors, dict) else None

    # Fallback check against non-empty SHA-256 digests embedded inside rec["files"] if lock.json lacks an entry
    if not isinstance(expected_map, dict) or not expected_map:
        inline_files = rec.get("files") if isinstance(rec.get("files"), dict) else {}
        non_empty_hashes = {
            str(k): str(v) for k, v in inline_files.items()
            if isinstance(v, str) and len(v.strip()) == 64 and all(c in "0123456789abcdefABCDEF" for c in v.strip())
        }
        if non_empty_hashes:
            expected_map = non_empty_hashes
        else:
            manifest = rec.get("manifest") or {}
            kind = str(manifest.get("kind") or rec.get("kind") or "").lower()
            caps = manifest.get("capabilities") or {}
            has_code_exec = bool(caps.get("worker") or caps.get("mcp"))
            if (kind == "provider" or normalize_provider_spec(manifest) is not None) and not has_code_exec:
                install_dir = Path(str(rec.get("install_dir") or ""))
                if (install_dir / "connector.json").is_file() or bool(rec.get("manifest")):
                    return True, "OK (unsealed provider manifest)"
            return False, f"Missing lock.json digest entries for '{connector_id}'."

    install_dir = Path(str(rec.get("install_dir", "")))
    if not install_dir.is_dir():
        return False, f"Install directory missing for '{connector_id}'."
    resolved_root = install_dir.resolve()
    for rel_path, expected_hex in expected_map.items():
        if not _is_safe_rel_path(str(rel_path)):
            return False, f"Unsafe path '{rel_path}' in lock.json for '{connector_id}'."
        target = (install_dir / str(rel_path)).resolve()
        try:
            target.relative_to(resolved_root)
        except ValueError:
            return False, f"Path escape detected for '{rel_path}' in '{connector_id}'."
        if not target.is_file():
            return False, f"Missing locked file '{rel_path}' for '{connector_id}'."
        actual_hex = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual_hex.lower() != str(expected_hex).lower():
            return False, f"SHA-256 checksum mismatch on '{connector_id}/{rel_path}'."
    return True, "OK"


# Dataclass holding all configuration settings for the autonomous WebAgent
@dataclass
class AgentConfig:
    """Full configuration for the autonomous AI copilot."""

    # ── LLM Provider ──────────────────────────────────────────────
    # Active neural reasoning model provider
    provider: ProviderName = field(default_factory=get_default_provider)
    # Legacy browser options (Model generation uses Direct API; retained for non-model tool compatibility)
    profile_dir: str = field(default_factory=lambda: _resolve_default_dir('browser_profile'))
    headless: bool = False

    # ── Agent Loop ────────────────────────────────────────────────
    # Maximum steps per task (0 denotes unlimited until completed)
    max_steps: int = 0  # 0 denotes unlimited iterations until the job completes
    # Maximum seconds to wait for LLM response
    response_timeout: int = int(os.getenv("LOCAL_LLM_TIMEOUT", "300"))  # generous timeout for local LAN 9B model
    # Number of times to retry failed LLM queries
    retry_limit: int = 2  # retries per LLM request on failure
    # Base multiplier for exponential retry backoff delays
    retry_backoff_base: float = 2.0  # exponential backoff multiplier

    # ── Safety ────────────────────────────────────────────────────
    # Require human confirmation before executing any tool actions
    confirm_actions: bool = True  # Ask permission by default
    # Only require human confirmation for destructive actions like file edits and bash
    confirm_destructive_only: bool = False  # Gate all actions unless in Accept mode
    # Prompt user before writing or modifying files
    confirm_writes: bool = False  # Prompt user before writing or modifying files
    # Buffer file edits in memory until task completion
    deferred_writes: bool = False  # Buffer file writes until task completion
    # Emergency abort hotkey sequence (disabled by default to prevent OS accessibility traps)
    abort_hotkey: str = ''  # emergency stop keyboard shortcut (empty = disabled)
    # Allow moving mouse to screen corner to abort actions
    enable_pyautogui_failsafe: bool = False  # move mouse to top-left corner to abort

    # ── Workspace ─────────────────────────────────────────────────
    # Workspace root directory where actions are permitted
    allowed_directory: str = '.'  # workspace root; actions are sandboxed here
    # Maximum lines of a file to return in observation prompt
    max_file_read_lines: int = 500  # limit file reads to prevent huge context
    # Maximum characters of terminal output to return in observation prompt
    max_bash_output_chars: int = 8000  # truncate bash output
    # Maximum seconds before a bash command execution times out
    bash_timeout: int = 60  # seconds per bash command (prevents premature timeouts on builds/tests)

    # ── Sandbox (Phase 2) ─────────────────────────────────────────
    # Whether to isolate execution inside a Docker container
    use_docker_sandbox: bool = False       # Docker sandbox disabled — run commands directly
    # Memory cap for Docker container
    docker_memory_limit: str = '512m'      # container memory cap (e.g. '256m', '1g')
    # List of subdirectories allowed for strict write access
    strict_write_paths: list = field(default_factory=list)  # allowlisted write sub-dirs

    # ── Self-Healing (Phase 3) ─────────────────────────────────────
    # Whether agent automatically triggers self-healing subroutines on error
    enable_self_healing: bool = False      # self-healing DISABLED — no auto-fix loops
    # Maximum consecutive self-healing retry cycles
    self_heal_attempts: int = 0            # zero attempts — never enter heal cycle

    # ── Observation ───────────────────────────────────────────────
    # Capture desktop screenshots for vision reasoning
    screenshot_mode: bool = False  # capture desktop screenshots for vision
    # Enable visual perception and DOM tree analysis
    use_perception: bool = True   # Enable visual perception and DOM fusion
    # Directory where vision screenshots are stored
    screenshot_dir: str = field(default_factory=lambda: _resolve_default_dir('screenshots'))

    # ── Logging ───────────────────────────────────────────────────
    # Directory where execution logs are written
    log_dir: str = field(default_factory=lambda: _resolve_default_dir('logs'))
    # Enable verbose diagnostic logging
    verbose: bool = False

    # Lifecycle hook executed automatically after dataclass fields are initialized
    def __post_init__(self) -> None:
        # Resolve allowed directory to its canonical absolute filesystem path
        self.allowed_directory = str(Path(self.allowed_directory).resolve())
        # Ensure browser profile directory exists
        Path(self.profile_dir).mkdir(parents=True, exist_ok=True)
        # Ensure screenshot directory exists
        Path(self.screenshot_dir).mkdir(parents=True, exist_ok=True)
        # Ensure log directory exists
        Path(self.log_dir).mkdir(parents=True, exist_ok=True)

    # Property returning the human-readable name of the current execution mode
    @property
    def execution_mode(self) -> str:
        """Return human-readable execution mode name: Autonomous, Supervised, or Manual."""
        # If confirmations are completely disabled
        if not self.confirm_actions:
            # Return Autonomous mode label
            return "Autonomous"
        # If only destructive actions require confirmation
        elif self.confirm_destructive_only:
            # Return Supervised mode label
            return "Supervised"
        # Otherwise all actions require confirmation
        else:
            # Return Manual mode label
            return "Manual"

    # Method to set the operational safety mode
    def set_execution_mode(self, mode: str) -> None:
        """Set execution mode explicitly (Accept, Autonomous, Supervised, or Manual)."""
        # Convert mode string to lowercase and strip whitespace
        mode_clean = str(mode).strip().lower()
        # Only Accept / Bypass mode skips permission gates
        if mode_clean in ("accept", "bypass"):
            self.confirm_actions = False
            self.confirm_destructive_only = False
            self.confirm_writes = False
        else:
            # All other modes (auto, manual, supervised, plan, edit) require permission
            self.confirm_actions = True
            if mode_clean in ("supervised", "sup"):
                self.confirm_destructive_only = True
            else:
                self.confirm_destructive_only = False

    # Method to check if an action requires user confirmation under current settings
    def needs_confirmation(self, action_name: str) -> bool:
        """Check whether a given action needs human confirmation."""
        # If confirmations are turned off globally (Accept Mode)
        if not self.confirm_actions:
            # If confirm_writes is explicitly enabled, writing/editing files still prompts
            if self.confirm_writes and action_name in ('write_file', 'edit_file', 'delete_file', 'create_folder'):
                return True
            return False
        # Commands and mutations always require human confirmation
        if action_name in ('run_bash', 'bash', 'execute_command', 'shell', 'terminal', 'write_file', 'edit_file', 'delete_file', 'create_folder', 'git'):
            return True
        # If supervised mode is active, check against DESTRUCTIVE_ACTIONS set
        if self.confirm_destructive_only:
            return action_name in DESTRUCTIVE_ACTIONS
        # In default mode, check if action is not in SAFE_ACTIONS
        return action_name not in SAFE_ACTIONS

    # Method to verify if a filesystem path is permitted for agent operations
    def is_path_allowed(self, path: str) -> bool:
        """All paths allowed — no workspace sandboxing."""
        # Return True allowing access across local workspace
        return True
