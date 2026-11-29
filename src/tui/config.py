"""
Configuration manager and greeting generator for Julius.

Manages ~/.config/julius/config.toml, detects user name, and generates
personalized, calm Julius time-of-day greetings.
"""

from __future__ import annotations

import datetime
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Optional

# In Python 3.11+, tomllib is in standard library
try:
    import tomllib
except ImportError:
    tomllib = None  # type: ignore


CONFIG_DIR = Path.home() / ".julius"
CONFIG_FILE = CONFIG_DIR / "config.toml"
LEGACY_CONFIG_FILE = Path.home() / ".config" / "julius" / "config.toml"


@dataclass
class JuliusConfig:
    """User preferences stored in ~/.julius/config.toml (with legacy fallback)."""
    theme: str = "dark"
    model: str = "nvidia"
    reduce_motion: bool = False
    user_name: Optional[str] = None
    onboarding_completed: bool = False
    max_content_width: int = 0  # 0 = unlimited full width; >0 caps assistant prose width

    def to_toml(self) -> str:
        lines = [
            "# Julius Configuration",
            f'theme = "{self.theme}"',
            f'model = "{self.model}"',
            f'reduce_motion = {"true" if self.reduce_motion else "false"}',
            f'onboarding_completed = {"true" if self.onboarding_completed else "false"}',
        ]
        if self.max_content_width > 0:
            lines.append(f"max_content_width = {self.max_content_width}")
        if self.user_name:
            lines.append(f'user_name = "{self.user_name}"')
        return "\n".join(lines) + "\n"


def _parse_toml_text(content: str) -> dict:
    if tomllib:
        return tomllib.loads(content)
    data = {}
    for line in content.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if v.lower() == "true":
            data[k] = True
        elif v.lower() == "false":
            data[k] = False
        else:
            data[k] = v
    return data


def load_config() -> JuliusConfig:
    """Load configuration from ~/.julius/config.toml (with legacy fallback) preserving defaults."""
    defaults = JuliusConfig()
    data: dict = {}

    if CONFIG_FILE != LEGACY_CONFIG_FILE and LEGACY_CONFIG_FILE.exists():
        try:
            data.update(_parse_toml_text(LEGACY_CONFIG_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass

    if CONFIG_FILE.exists():
        try:
            data.update(_parse_toml_text(CONFIG_FILE.read_text(encoding="utf-8")))
        except Exception:
            if not data:
                return defaults
    elif not data:
        try:
            from src.config_manager import ConfigManager

            cfg_mgr = ConfigManager(
                julius_home=CONFIG_DIR,
                legacy_config_dir=LEGACY_CONFIG_FILE.parent,
            )
            data.update(cfg_mgr.load_user_toml())
        except Exception:
            return defaults

    if not data:
        return defaults

    return JuliusConfig(
        theme=str(data.get("theme", defaults.theme)),
        model=str(data.get("model", defaults.model)),
        reduce_motion=bool(data.get("reduce_motion", defaults.reduce_motion)),
        user_name=data.get("user_name", defaults.user_name),
        onboarding_completed=bool(data.get("onboarding_completed", defaults.onboarding_completed)),
        max_content_width=int(data.get("max_content_width", defaults.max_content_width) or 0),
    )


def save_config(config: JuliusConfig) -> None:
    """Save configuration to ~/.julius/config.toml (mirroring legacy path only if it already exists)."""
    try:
        toml_text = config.to_toml()
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_FILE.write_text(toml_text, encoding="utf-8")
        if LEGACY_CONFIG_FILE != CONFIG_FILE and LEGACY_CONFIG_FILE.exists():
            LEGACY_CONFIG_FILE.write_text(toml_text, encoding="utf-8")
    except Exception:
        pass


def detect_user_first_name(configured_name: Optional[str] = None) -> str:
    """
    Detect the user's first name:
    1. Configured name if present
    2. macOS id -F (full name -> first name)
    3. Git config user.name
    4. os.getlogin()
    """
    if configured_name and configured_name.strip():
        return configured_name.strip().split()[0]

    # Try macOS full name via `id -F`
    try:
        proc = subprocess.run(["id", "-F"], capture_output=True, text=True, timeout=1.0)
        if proc.returncode == 0 and proc.stdout.strip():
            full = proc.stdout.strip()
            # E.g. "David Julius" -> "David"
            return full.split()[0].capitalize()
    except Exception:
        pass

    # Try git config
    try:
        proc = subprocess.run(["git", "config", "user.name"], capture_output=True, text=True, timeout=1.0)
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip().split()[0].capitalize()
    except Exception:
        pass

    # Fallback to system login username
    try:
        login = os.getlogin()
        if login:
            return login.capitalize()
    except Exception:
        pass

    return ""


def get_greeting(first_name: str = "") -> str:
    """
    Generate a calm Julius time-of-day greeting.
    Example: "Good morning, David. What are we working on?"
    """
    now = datetime.datetime.now()
    hour = now.hour

    if 5 <= hour < 12:
        salutation = "Good morning"
    elif 12 <= hour < 17:
        salutation = "Good afternoon"
    else:
        salutation = "Good evening"

    if first_name:
        return f"{salutation}, {first_name}. What are we working on?"
    return f"{salutation}. What are we working on?"
