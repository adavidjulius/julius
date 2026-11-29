"""Unified configuration manager and layered precedence engine for Julius.

Single source of truth backing:
- Typed sub-configs (`ModelConfig`, `LoopConfig`, `SandboxConfig`, `ServerConfig`, `UiConfig`)
- `~/.julius/config.toml` with silent fallback/migration from `~/.config/julius/config.toml`
  and `~/.julius/preferences.json`
- Workspace `.env`, user `~/.julius/.env`, repo `.env`, process env, and CLI overrides
- Safe workspace-isolated settings dicts for multi-user HTTP/WebSocket handlers
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

try:
    import tomllib  # Python 3.11+
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]

from src.agent_prompts import SYSTEM_PROMPT
from src.bootstrap.runtime import (
    get_julius_home,
    get_legacy_julius_home,
    get_repo_root,
    load_layered_env,
    parse_env_file,
    resolve_workspace,
)
from src.constants.defaults import (
    DEFAULT_AGENT_MODE,
    DEFAULT_AGENT_NAME,
    DEFAULT_BASH_TIMEOUT_S,
    DEFAULT_CLIENT_MAX_SIZE_BYTES,
    DEFAULT_CLI_MAX_STEPS,
    DEFAULT_CONNECT_TIMEOUT_S,
    DEFAULT_DAEMON_PORT,
    DEFAULT_GUI_MAX_STEPS,
    DEFAULT_GUI_PROVIDER,
    DEFAULT_HOST,
    DEFAULT_HTTP_TIMEOUT_S,
    DEFAULT_MAX_BASH_OUTPUT_CHARS,
    DEFAULT_MAX_FILE_READ_LINES,
    DEFAULT_MILLIE_FILTER_RADIUS,
    DEFAULT_MILLIE_INDEX_RATIO,
    DEFAULT_MILLIE_PITCH_SHIFT,
    DEFAULT_OLLAMA_HOST,
    DEFAULT_PROVIDER,
    DEFAULT_RESPONSE_TIMEOUT_S,
    DEFAULT_RETRY_BACKOFF_BASE,
    DEFAULT_RETRY_LIMIT,
    DEFAULT_SETTINGS_MAX_STEPS,
    DEFAULT_STREAM_IDLE_TIMEOUT_S,
    DEFAULT_STT_LANGUAGE,
    DEFAULT_TEMPERATURE,
    DEFAULT_THEME,
    DEFAULT_VOICE_MODEL,
    DEFAULT_VOICE_NAME,
    DEFAULT_VOICE_RATE,
    DEFAULT_WEB_PORT,
)


WEB_CONNECTOR_INTEGRATIONS: tuple[str, ...] = (
    "canva",
    "youtube",
    "instagram",
    "slack",
    "notion",
    "github",
    "gmail",
    "google_calendar",
    "google_drive",
    "figma",
    "trello",
    "zoom",
    "discord",
    "hubspot",
    "jira",
    "linear",
    "stripe",
    "shopify",
)


@dataclass
class ModelConfig:
    provider: str = DEFAULT_PROVIDER
    model: str = ""
    temperature: float = DEFAULT_TEMPERATURE
    streaming: bool = True


@dataclass
class LoopConfig:
    max_steps: int = DEFAULT_CLI_MAX_STEPS
    response_timeout: int = DEFAULT_RESPONSE_TIMEOUT_S
    retry_limit: int = DEFAULT_RETRY_LIMIT
    retry_backoff_base: float = DEFAULT_RETRY_BACKOFF_BASE
    bash_timeout: int = DEFAULT_BASH_TIMEOUT_S
    max_file_read_lines: int = DEFAULT_MAX_FILE_READ_LINES
    max_bash_output_chars: int = DEFAULT_MAX_BASH_OUTPUT_CHARS
    enable_self_healing: bool = False
    self_heal_attempts: int = 0
    screenshot_mode: bool = False
    use_perception: bool = True
    verbose: bool = False


@dataclass
class SandboxConfig:
    allowed_directory: str = "."
    confirm_actions: bool = True
    confirm_destructive_only: bool = False
    confirm_writes: bool = False
    deferred_writes: bool = False
    headless: bool = False
    profile_dir: str = ""
    abort_hotkey: str = ""
    enable_pyautogui_failsafe: bool = False
    use_docker_sandbox: bool = False
    docker_memory_limit: str = "512m"
    strict_write_paths: list[str] | None = None


@dataclass
class ServerConfig:
    host: str = DEFAULT_HOST
    port: int = DEFAULT_WEB_PORT
    daemon_port: int = DEFAULT_DAEMON_PORT
    client_max_size: int = DEFAULT_CLIENT_MAX_SIZE_BYTES
    voice_enabled: bool = True
    voice_name: str = DEFAULT_VOICE_NAME
    voice_rate: int = DEFAULT_VOICE_RATE
    stt_language: str = DEFAULT_STT_LANGUAGE
    voice_model: str = DEFAULT_VOICE_MODEL
    profile_dir: str = ""
    headless: bool = False
    max_steps: int = DEFAULT_GUI_MAX_STEPS


@dataclass
class UiConfig:
    theme: str = DEFAULT_THEME
    reduce_motion: bool = False
    user_name: str | None = None
    onboarding_completed: bool = False
    max_content_width: int = 0
    agent_name: str = DEFAULT_AGENT_NAME
    agent_mode: str = DEFAULT_AGENT_MODE
    system_prompt: str = SYSTEM_PROMPT


def _coerce_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    cleaned = str(value).strip().lower()
    if cleaned in ("true", "1", "yes", "on"):
        return True
    if cleaned in ("false", "0", "no", "off"):
        return False
    return default


def _coerce_int(value: Any, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _coerce_float(value: Any, default: float) -> float:
    if value is None or value == "":
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_toml_dict(path: Path) -> dict[str, Any]:
    if not path.exists() or not path.is_file():
        return {}
    raw = path.read_text(encoding="utf-8", errors="replace")
    if tomllib is not None:
        try:
            parsed = tomllib.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
    # Lightweight fallback for simple key = value TOML files
    data: dict[str, Any] = {}
    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("[") or "=" not in stripped:
            continue
        k, v = stripped.split("=", 1)
        k = k.strip()
        v = v.strip()
        if v.lower() == "true":
            data[k] = True
        elif v.lower() == "false":
            data[k] = False
        elif (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
            data[k] = v[1:-1]
        else:
            try:
                data[k] = int(v)
            except ValueError:
                try:
                    data[k] = float(v)
                except ValueError:
                    data[k] = v
    return data


def _toml_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def format_toml_dict(data: Mapping[str, Any]) -> str:
    """Serialize flat config fields into canonical TOML."""
    lines: list[str] = []
    for key, val in data.items():
        if val is None:
            continue
        if isinstance(val, bool):
            lines.append(f"{key} = {'true' if val else 'false'}")
        elif isinstance(val, int):
            lines.append(f"{key} = {val}")
        elif isinstance(val, float):
            lines.append(f"{key} = {val}")
        elif isinstance(val, str):
            lines.append(f'{key} = "{_toml_escape(val)}"')
    return "\n".join(lines) + ("\n" if lines else "")


class ConfigManager:
    """Unified configuration reader/writer following one canonical precedence chain."""

    def __init__(
        self,
        workspace: str | Path | None = None,
        *,
        cli_overrides: Mapping[str, Any] | None = None,
        env_map: Mapping[str, str] | None = None,
        julius_home: Path | None = None,
        legacy_config_dir: Path | None = None,
        repo_root: Path | None = None,
    ) -> None:
        self.workspace: Path = resolve_workspace(workspace)
        self.repo_root: Path = repo_root or get_repo_root()
        self.julius_home: Path = julius_home or get_julius_home(create=False)
        self.legacy_config_dir: Path = legacy_config_dir or (Path.home() / ".config" / "julius")
        self.cli_overrides: dict[str, Any] = dict(cli_overrides or {})
        if env_map is not None:
            self.env: dict[str, str] = dict(env_map)
        else:
            self.env = load_layered_env(
                self.workspace,
                repo_root=self.repo_root,
                julius_home=self.julius_home,
                inject_environ=False,
            )

    @property
    def primary_toml_path(self) -> Path:
        return self.julius_home / "config.toml"

    @property
    def legacy_toml_path(self) -> Path:
        return self.legacy_config_dir / "config.toml"

    @property
    def legacy_uppercase_toml_path(self) -> Path:
        return get_legacy_julius_home() / "config.toml"

    @property
    def preferences_json_path(self) -> Path:
        return self.julius_home / "preferences.json"

    def load_preferences_json(self) -> dict[str, Any]:
        for path in (self.preferences_json_path, self.julius_home / "user_preferences.json"):
            if path.exists() and path.is_file():
                try:
                    raw = json.loads(path.read_text(encoding="utf-8", errors="replace"))
                    if isinstance(raw, dict):
                        return raw
                except Exception:
                    continue
        return {}

    def load_user_toml(self) -> dict[str, Any]:
        """Load user TOML with silent fallback/migration from legacy paths & preferences.json."""
        merged: dict[str, Any] = {}

        # Lowest fallback: preferences.json
        prefs = self.load_preferences_json()
        if isinstance(prefs.get("theme"), str) and prefs["theme"]:
            merged["theme"] = prefs["theme"]
        if isinstance(prefs.get("lastUsedModel"), str) and prefs["lastUsedModel"]:
            merged["model"] = prefs["lastUsedModel"]
        if isinstance(prefs.get("userName"), str) and prefs["userName"]:
            merged["user_name"] = prefs["userName"]

        # Legacy ~/.Julius/config.toml & ~/.config/julius/config.toml
        for candidate in (self.legacy_uppercase_toml_path, self.legacy_toml_path):
            parsed = _parse_toml_dict(candidate)
            merged.update(parsed)

        # Primary ~/.julius/config.toml
        primary = _parse_toml_dict(self.primary_toml_path)
        merged.update(primary)

        # Silent migration: if primary doesn't exist yet but legacy data exists, write primary
        if not self.primary_toml_path.exists() and merged:
            try:
                self.primary_toml_path.parent.mkdir(parents=True, exist_ok=True)
                self.primary_toml_path.write_text(format_toml_dict(merged), encoding="utf-8")
            except Exception:
                pass

        return merged

    def save_user_toml(self, updates: Mapping[str, Any], *, replace: bool = False) -> Path:
        """Persist user config to ~/.julius/config.toml (mirroring legacy file only if it exists)."""
        merged = {} if replace else self.load_user_toml()
        for k, v in updates.items():
            if v is not None:
                merged[k] = v

        self.primary_toml_path.parent.mkdir(parents=True, exist_ok=True)
        content = format_toml_dict(merged)
        self.primary_toml_path.write_text(content, encoding="utf-8")
        if self.legacy_toml_path != self.primary_toml_path and self.legacy_toml_path.exists():
            try:
                self.legacy_toml_path.write_text(content, encoding="utf-8")
            except OSError:
                pass
        return self.primary_toml_path

    def get(self, key: str, default: Any = None, *, env_keys: tuple[str, ...] = ()) -> Any:
        """Resolve a setting using the canonical precedence chain."""
        if key in self.cli_overrides and self.cli_overrides[key] is not None:
            return self.cli_overrides[key]
        for ek in env_keys:
            if ek in self.env and self.env[ek] != "":
                return self.env[ek]
        user_toml = self.load_user_toml()
        if key in user_toml and user_toml[key] is not None:
            return user_toml[key]
        return default

    def resolve_provider(self, default: str = DEFAULT_PROVIDER) -> str:
        """Resolve provider/model selection across CLI, env, and config.toml."""
        val = self.get(
            "provider",
            None,
            env_keys=("JULIUS_PROVIDER", "JULIUS_DEFAULT_MODEL"),
        )
        if not val:
            user_toml = self.load_user_toml()
            val = user_toml.get("provider") or user_toml.get("model")
        return str(val or default).strip()

    def build_model_config(self) -> ModelConfig:
        provider = self.resolve_provider(DEFAULT_PROVIDER)
        model = str(self.get("model", provider, env_keys=("JULIUS_MODEL", "JULIUS_DEFAULT_MODEL")) or provider)
        temperature = _coerce_float(
            self.get("temperature", DEFAULT_TEMPERATURE, env_keys=("JULIUS_TEMPERATURE",)),
            DEFAULT_TEMPERATURE,
        )
        streaming = _coerce_bool(
            self.get("streaming", True, env_keys=("JULIUS_STREAMING",)),
            True,
        )
        return ModelConfig(provider=provider, model=model, temperature=temperature, streaming=streaming)

    def build_loop_config(self) -> LoopConfig:
        return LoopConfig(
            max_steps=_coerce_int(self.get("max_steps", DEFAULT_CLI_MAX_STEPS, env_keys=("JULIUS_MAX_STEPS",)), DEFAULT_CLI_MAX_STEPS),
            response_timeout=_coerce_int(
                self.get("response_timeout", DEFAULT_RESPONSE_TIMEOUT_S, env_keys=("LOCAL_LLM_TIMEOUT", "JULIUS_RESPONSE_TIMEOUT")),
                DEFAULT_RESPONSE_TIMEOUT_S,
            ),
            bash_timeout=_coerce_int(
                self.get("bash_timeout", DEFAULT_BASH_TIMEOUT_S, env_keys=("JULIUS_BASH_TIMEOUT",)),
                DEFAULT_BASH_TIMEOUT_S,
            ),
            use_perception=_coerce_bool(
                self.get("use_perception", True, env_keys=("JULIUS_USE_PERCEPTION",)),
                True,
            ),
            verbose=_coerce_bool(self.get("verbose", False, env_keys=("JULIUS_VERBOSE",)), False),
        )

    def build_server_config(self) -> ServerConfig:
        has_display = (
            sys.platform in ("win32", "darwin")
            or bool(self.env.get("DISPLAY") or self.env.get("WAYLAND_DISPLAY"))
        )
        return ServerConfig(
            host=str(self.env.get("JULIUS_HOST", DEFAULT_HOST)),
            port=_coerce_int(self.env.get("JULIUS_WS_PORT"), DEFAULT_WEB_PORT),
            daemon_port=_coerce_int(self.env.get("JULIUS_DAEMON_PORT"), DEFAULT_DAEMON_PORT),
            client_max_size=_coerce_int(self.env.get("JULIUS_CLIENT_MAX_SIZE"), DEFAULT_CLIENT_MAX_SIZE_BYTES),
            voice_enabled=_coerce_bool(self.env.get("JULIUS_VOICE_ENABLED"), True),
            voice_name=str(self.env.get("JULIUS_VOICE_NAME", DEFAULT_VOICE_NAME)),
            voice_rate=_coerce_int(self.env.get("JULIUS_VOICE_RATE"), DEFAULT_VOICE_RATE),
            stt_language=str(self.env.get("JULIUS_STT_LANGUAGE", DEFAULT_STT_LANGUAGE)),
            voice_model=str(self.env.get("JULIUS_VOICE_MODEL", DEFAULT_VOICE_MODEL)),
            profile_dir=str(self.env.get("JULIUS_PROFILE_DIR", "")),
            headless=_coerce_bool(self.env.get("JULIUS_HEADLESS"), not has_display),
            max_steps=_coerce_int(self.env.get("JULIUS_MAX_STEPS"), DEFAULT_GUI_MAX_STEPS),
        )

    def build_web_settings(self) -> dict[str, Any]:
        """Build isolated per-workspace Web UI settings without global mutation."""
        ws_env = parse_env_file(self.workspace / ".env")
        effective_env = dict(self.env)
        effective_env.update(ws_env)

        sys_prompt = effective_env.get("JULIUS_SYSTEM_PROMPT", SYSTEM_PROMPT).replace("\\n", "\n")
        settings: dict[str, Any] = {
            "model": effective_env.get("JULIUS_DEFAULT_MODEL", DEFAULT_GUI_PROVIDER),
            "agentName": effective_env.get("JULIUS_AGENT_NAME", DEFAULT_AGENT_NAME),
            "agentMode": effective_env.get("JULIUS_AGENT_MODE", DEFAULT_AGENT_MODE),
            "sysPrompt": sys_prompt,
            "autoApprove": _coerce_bool(effective_env.get("JULIUS_AUTO_APPROVE"), True),
            "confirmWrites": _coerce_bool(effective_env.get("JULIUS_CONFIRM_WRITES"), True),
            "temp": _coerce_float(effective_env.get("JULIUS_TEMPERATURE"), DEFAULT_TEMPERATURE),
            "streaming": _coerce_bool(effective_env.get("JULIUS_STREAMING"), True),
            "max_steps": _coerce_int(effective_env.get("JULIUS_MAX_STEPS"), DEFAULT_GUI_MAX_STEPS),
            "voice_name": effective_env.get("JULIUS_VOICE_NAME", DEFAULT_VOICE_NAME),
            "voice_rate": _coerce_int(effective_env.get("JULIUS_VOICE_RATE"), DEFAULT_VOICE_RATE),
            "stt_language": effective_env.get("JULIUS_STT_LANGUAGE", DEFAULT_STT_LANGUAGE),
            "voice_model": effective_env.get("JULIUS_VOICE_MODEL", DEFAULT_VOICE_MODEL),
            "dark": _coerce_bool(effective_env.get("JULIUS_DARK_THEME"), False),
            "canva_authenticated": _coerce_bool(effective_env.get("CANVA_AUTHENTICATED"), False),
            "millie_pitch_shift": _coerce_int(effective_env.get("MILLIE_PITCH_SHIFT"), DEFAULT_MILLIE_PITCH_SHIFT),
            "millie_index_ratio": _coerce_float(effective_env.get("MILLIE_INDEX_RATIO"), DEFAULT_MILLIE_INDEX_RATIO),
            "millie_filter_radius": _coerce_int(effective_env.get("MILLIE_FILTER_RADIUS"), DEFAULT_MILLIE_FILTER_RADIUS),
            "deepseek_api_key": effective_env.get("DEEPSEEK_API_KEY", ""),
            "openai_api_key": effective_env.get("OPENAI_API_KEY", ""),
            "sarvam_api_key": effective_env.get("SARVAM_API_KEY", ""),
            "use_perception": _coerce_bool(effective_env.get("JULIUS_USE_PERCEPTION"), True),
        }
        for app_name in WEB_CONNECTOR_INTEGRATIONS:
            upper = app_name.upper()
            settings[f"{app_name}_authenticated"] = _coerce_bool(effective_env.get(f"{upper}_AUTHENTICATED"), False)
            if f"{upper}_ACCESS_TOKEN" in effective_env:
                settings[f"{app_name}_access_token"] = effective_env[f"{upper}_ACCESS_TOKEN"]
            if f"{upper}_REFRESH_TOKEN" in effective_env:
                settings[f"{app_name}_refresh_token"] = effective_env[f"{upper}_REFRESH_TOKEN"]
        return settings

    def save_workspace_env(self, updates: Mapping[str, str]) -> Path:
        """Update <workspace>/.env in place preserving comments and unrelated keys."""
        env_path = self.workspace / ".env"
        lines: list[str] = []
        if env_path.exists():
            lines = env_path.read_text(encoding="utf-8", errors="replace").splitlines()

        new_lines: list[str] = []
        seen_keys: set[str] = set()
        for line in lines:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and "=" in stripped:
                key, _ = stripped.split("=", 1)
                key = key.strip()
                if key in updates:
                    new_lines.append(f"{key}={updates[key]}")
                    seen_keys.add(key)
                    continue
            new_lines.append(line)

        for key, val in updates.items():
            if key not in seen_keys:
                new_lines.append(f"{key}={val}")

        env_path.parent.mkdir(parents=True, exist_ok=True)
        env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        return env_path
