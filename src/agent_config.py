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

from src.constants.defaults import (
    DEFAULT_BASH_TIMEOUT_S,
    DEFAULT_CLI_MAX_STEPS,
    DEFAULT_DOCKER_MEMORY_LIMIT,
    DEFAULT_MAX_BASH_OUTPUT_CHARS,
    DEFAULT_MAX_FILE_READ_LINES,
    DEFAULT_RESPONSE_TIMEOUT_S,
    DEFAULT_RETRY_BACKOFF_BASE,
    DEFAULT_RETRY_LIMIT,
)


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


# ── Connector Registry & Integrity Helpers (Forwarded from ConnectorManager) ──
from src.connectors.manager import (  # noqa: E402
    _BUILTIN_PROVIDER_ALIASES,
    _CONNECTOR_JSON_CACHE,
    _is_safe_rel_path,
    _load_connector_json_cached,
    _resolve_manifest_and_dir,
    get_connectors_root,
    is_loopback_endpoint,
    load_installed_connectors,
    normalize_provider_spec,
    read_dotenv_value,
    resolve_connector_model,
    verify_connector_lock,
)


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
    max_steps: int = DEFAULT_CLI_MAX_STEPS  # 0 denotes unlimited iterations until the job completes
    # Maximum seconds to wait for LLM response
    response_timeout: int = int(os.getenv("LOCAL_LLM_TIMEOUT", str(DEFAULT_RESPONSE_TIMEOUT_S)))  # generous timeout for local LAN 9B model
    # Number of times to retry failed LLM queries
    retry_limit: int = DEFAULT_RETRY_LIMIT  # retries per LLM request on failure
    # Base multiplier for exponential retry backoff delays
    retry_backoff_base: float = DEFAULT_RETRY_BACKOFF_BASE  # exponential backoff multiplier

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
    max_file_read_lines: int = DEFAULT_MAX_FILE_READ_LINES  # limit file reads to prevent huge context
    # Maximum characters of terminal output to return in observation prompt
    max_bash_output_chars: int = DEFAULT_MAX_BASH_OUTPUT_CHARS  # truncate bash output
    # Maximum seconds before a bash command execution times out
    bash_timeout: int = DEFAULT_BASH_TIMEOUT_S  # seconds per bash command (prevents premature timeouts on builds/tests)

    # ── Sandbox (Phase 2) ─────────────────────────────────────────
    # Whether to isolate execution inside a Docker container
    use_docker_sandbox: bool = False       # Docker sandbox disabled — run commands directly
    # Memory cap for Docker container
    docker_memory_limit: str = DEFAULT_DOCKER_MEMORY_LIMIT      # container memory cap (e.g. '256m', '1g')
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
        """Verify path resolves safely inside allowed_directory or strict_write_paths via PathGuard."""
        if not path or not str(path).strip():
            return False
        from src.security.path_guard import PathGuard

        guard = PathGuard(
            workspace_root=self.allowed_directory,
            strict_write_paths=self.strict_write_paths,
            host_access_allowed=False,
            role="developer",
        )
        return guard.is_path_allowed(path, mode="write" if self.strict_write_paths else "read", block_sensitive=True)

    @property
    def model_config(self) -> Any:
        """Cohesive ModelConfig view backed by this AgentConfig instance."""
        from src.config_manager import ModelConfig
        return ModelConfig(provider=str(self.provider), model=str(self.provider))

    @property
    def loop_config(self) -> Any:
        """Cohesive LoopConfig view backed by this AgentConfig instance."""
        from src.config_manager import LoopConfig
        return LoopConfig(
            max_steps=self.max_steps,
            response_timeout=self.response_timeout,
            retry_limit=self.retry_limit,
            retry_backoff_base=self.retry_backoff_base,
            bash_timeout=self.bash_timeout,
            max_file_read_lines=self.max_file_read_lines,
            max_bash_output_chars=self.max_bash_output_chars,
            enable_self_healing=self.enable_self_healing,
            self_heal_attempts=self.self_heal_attempts,
            screenshot_mode=self.screenshot_mode,
            use_perception=self.use_perception,
            verbose=self.verbose,
        )

    @property
    def sandbox_config(self) -> Any:
        """Cohesive SandboxConfig view backed by this AgentConfig instance."""
        from src.config_manager import SandboxConfig
        return SandboxConfig(
            allowed_directory=self.allowed_directory,
            confirm_actions=self.confirm_actions,
            confirm_destructive_only=self.confirm_destructive_only,
            confirm_writes=self.confirm_writes,
            deferred_writes=self.deferred_writes,
            headless=self.headless,
            profile_dir=self.profile_dir,
            abort_hotkey=self.abort_hotkey,
            enable_pyautogui_failsafe=self.enable_pyautogui_failsafe,
            use_docker_sandbox=self.use_docker_sandbox,
            docker_memory_limit=self.docker_memory_limit,
            strict_write_paths=list(self.strict_write_paths) if self.strict_write_paths else None,
        )

    @classmethod
    def from_subconfigs(
        cls,
        *,
        model_config: Any = None,
        loop_config: Any = None,
        sandbox_config: Any = None,
        **overrides: Any,
    ) -> "AgentConfig":
        """Construct an AgentConfig cleanly from typed sub-configs plus overrides."""
        kwargs: dict[str, Any] = {}
        if model_config is not None:
            kwargs["provider"] = model_config.provider
        if loop_config is not None:
            kwargs.update(
                max_steps=loop_config.max_steps,
                response_timeout=loop_config.response_timeout,
                retry_limit=loop_config.retry_limit,
                retry_backoff_base=loop_config.retry_backoff_base,
                bash_timeout=loop_config.bash_timeout,
                max_file_read_lines=loop_config.max_file_read_lines,
                max_bash_output_chars=loop_config.max_bash_output_chars,
                enable_self_healing=loop_config.enable_self_healing,
                self_heal_attempts=loop_config.self_heal_attempts,
                screenshot_mode=loop_config.screenshot_mode,
                use_perception=loop_config.use_perception,
                verbose=loop_config.verbose,
            )
        if sandbox_config is not None:
            kwargs.update(
                allowed_directory=sandbox_config.allowed_directory,
                confirm_actions=sandbox_config.confirm_actions,
                confirm_destructive_only=sandbox_config.confirm_destructive_only,
                confirm_writes=sandbox_config.confirm_writes,
                deferred_writes=sandbox_config.deferred_writes,
                headless=sandbox_config.headless,
                profile_dir=sandbox_config.profile_dir or _resolve_default_dir("browser_profile"),
                abort_hotkey=sandbox_config.abort_hotkey,
                enable_pyautogui_failsafe=sandbox_config.enable_pyautogui_failsafe,
                use_docker_sandbox=sandbox_config.use_docker_sandbox,
                docker_memory_limit=sandbox_config.docker_memory_limit,
                strict_write_paths=list(sandbox_config.strict_write_paths or []),
            )
        kwargs.update(overrides)
        return cls(**kwargs)
