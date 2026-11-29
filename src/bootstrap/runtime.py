"""Canonical entry-point bootstrap for CLI, IPC bridge, Web UI, and daemon.

Provides:
- Cross-platform `.venv` python discovery & optional re-exec (`Scripts/python.exe` on Windows,
  `bin/python` on POSIX; `subprocess.run(..., shell=False)` on Windows, `os.execv` on POSIX)
- Single deterministic `resolve_workspace(explicit_path)` function
- Single deterministic layered `.env` loader (`cli > os.environ > workspace/.env > ~/.julius/.env > repo/.env`)
"""
from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from src.platform_compat import IS_WINDOWS, python_executable


def get_repo_root() -> Path:
    """Return the Julius repository root directory."""
    return Path(__file__).resolve().parents[2]


def get_julius_home(create: bool = False) -> Path:
    """Return canonical ``~/.julius`` home directory."""
    home = Path.home() / ".julius"
    if create:
        home.mkdir(parents=True, exist_ok=True)
    return home


def get_legacy_julius_home() -> Path:
    """Return legacy macOS/case-variant ``~/.Julius`` directory path."""
    return Path.home() / ".Julius"


def resolve_workspace(
    explicit_path: str | Path | None = None,
    *,
    default_cwd: bool = True,
) -> Path:
    """Resolve the single canonical workspace root Path.

    Precedence:
    1. Explicit caller argument (``--workspace`` / route parameter)
    2. ``JULIUS_WORKSPACE`` environment variable (if non-empty)
    3. ``Path.cwd()`` (or repo root when ``default_cwd=False``)
    """
    if explicit_path is not None and str(explicit_path).strip():
        candidate = os.path.expanduser(str(explicit_path).strip())
        return Path(os.path.abspath(candidate)).resolve()

    env_ws = os.environ.get("JULIUS_WORKSPACE", "").strip()
    if env_ws:
        return Path(os.path.abspath(os.path.expanduser(env_ws))).resolve()

    base = Path.cwd() if default_cwd else get_repo_root()
    return Path(os.path.abspath(str(base))).resolve()


def parse_env_file(env_path: Path) -> dict[str, str]:
    """Parse a dotenv file into a dict without mutating process ``os.environ``."""
    parsed: dict[str, str] = {}
    if not env_path.exists() or not env_path.is_file():
        return parsed
    try:
        content = env_path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return parsed

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            value = value[1:-1]
        value = value.replace("\r\n", "\n").replace("\\n", "\n")
        parsed[key] = value
    return parsed


def load_layered_env(
    workspace: str | Path | None = None,
    *,
    repo_root: Path | None = None,
    julius_home: Path | None = None,
    overrides: Mapping[str, str] | None = None,
    inject_environ: bool = True,
) -> dict[str, str]:
    """Load environment layers in canonical precedence (lowest -> highest):

    1. ``<repo_root>/.env``
    2. ``~/.Julius/.env`` (silent legacy fallback)
    3. ``~/.julius/.env``
    4. ``<workspace>/.env``
    5. Process ``os.environ``
    6. Explicit ``overrides``
    """
    resolved_ws = resolve_workspace(workspace)
    resolved_repo = repo_root or get_repo_root()
    resolved_home = julius_home or get_julius_home(create=False)
    legacy_home = get_legacy_julius_home()

    merged: dict[str, str] = {}
    layer_paths = [
        resolved_repo / ".env",
        legacy_home / ".env",
        resolved_home / ".env",
        resolved_ws / ".env",
    ]
    for path in layer_paths:
        merged.update(parse_env_file(path))

    # Existing process environment always takes precedence over .env files
    for key, val in os.environ.items():
        merged[key] = val

    if overrides:
        for key, val in overrides.items():
            if val is not None:
                merged[str(key)] = str(val)

    if inject_environ:
        for key, val in merged.items():
            if key not in os.environ or (overrides and key in overrides):
                os.environ[key] = val

    return merged


def ensure_utf8_stdio() -> None:
    """Reconfigure stdout/stderr to UTF-8 with replacement error handling."""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def reexec_in_venv_if_needed(
    repo_root: Path | None = None,
    argv: list[str] | None = None,
    *,
    env_flag: str = "JULIUS_REEXEC_DONE",
) -> None:
    """Re-execute current entrypoint inside the workspace .venv if available."""
    if getattr(sys, "frozen", False):
        return
    if os.environ.get(env_flag) == "1":
        return

    resolved_root = repo_root or get_repo_root()
    venv_py = python_executable(resolved_root)
    try:
        venv_path = Path(venv_py).resolve()
        current_py = Path(sys.executable).resolve()
    except Exception:
        return

    if not venv_path.exists() or venv_path == current_py:
        return

    cmd_args = [str(venv_path)] + (list(argv) if argv is not None else sys.argv)
    os.environ[env_flag] = "1"
    if IS_WINDOWS:
        result = subprocess.run(cmd_args, shell=False)
        raise SystemExit(result.returncode)
    os.execv(str(venv_path), cmd_args)


@dataclass
class BootstrapContext:
    repo_root: Path
    workspace: Path
    julius_home: Path
    env: dict[str, str] = field(default_factory=dict)
    config_manager: Any = None


def bootstrap_runtime(
    workspace: str | Path | None = None,
    cli_args: Any = None,
    *,
    overrides: Mapping[str, str] | None = None,
    inject_environ: bool = True,
    ensure_stdio: bool = True,
    reexec_venv: bool = False,
) -> BootstrapContext:
    """Single canonical startup hook for CLI, IPC, Web UI, and Daemon."""
    repo_root = get_repo_root()
    if reexec_venv:
        reexec_in_venv_if_needed(repo_root)

    if ensure_stdio:
        ensure_utf8_stdio()

    # Ensure repo root is on sys.path for packaged imports
    repo_str = str(repo_root)
    if repo_str not in sys.path:
        sys.path.insert(0, repo_str)

    # Support PyInstaller / py2app bundled browsers seamlessly
    if getattr(sys, "frozen", False):
        bundle_dir = os.environ.get("RESOURCEPATH") or getattr(sys, "_MEIPASS", None)
        if bundle_dir:
            bundled_browsers = Path(bundle_dir) / ".local-browsers"
            if bundled_browsers.exists() and not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
                os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(bundled_browsers)

    # Extract workspace override from argparse-style cli_args if present
    explicit_ws = workspace
    if explicit_ws is None and cli_args is not None:
        explicit_ws = getattr(cli_args, "workspace", None)

    resolved_ws = resolve_workspace(explicit_ws)
    julius_home = get_julius_home(create=True)
    env = load_layered_env(
        resolved_ws,
        repo_root=repo_root,
        julius_home=julius_home,
        overrides=overrides,
        inject_environ=inject_environ,
    )

    from src.config_manager import ConfigManager

    cli_override_map: dict[str, Any] = {}
    if cli_args is not None:
        for attr in ("provider", "model", "max_steps", "headless", "accept", "profile_dir"):
            val = getattr(cli_args, attr, None)
            if val is not None:
                cli_override_map[attr] = val

    cfg_mgr = ConfigManager(
        workspace=resolved_ws,
        cli_overrides=cli_override_map,
        env_map=env,
        julius_home=julius_home,
        repo_root=repo_root,
    )
    return BootstrapContext(
        repo_root=repo_root,
        workspace=resolved_ws,
        julius_home=julius_home,
        env=env,
        config_manager=cfg_mgr,
    )
