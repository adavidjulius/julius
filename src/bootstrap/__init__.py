"""Python package placeholder for the archived `bootstrap` subsystem."""

from __future__ import annotations

from src._archive_helper import load_archive_metadata

_SNAPSHOT = load_archive_metadata("bootstrap")

ARCHIVE_NAME = _SNAPSHOT["archive_name"]
MODULE_COUNT = _SNAPSHOT["module_count"]
SAMPLE_FILES = tuple(_SNAPSHOT["sample_files"])
PORTING_NOTE = f"Python placeholder package for '{ARCHIVE_NAME}' with {MODULE_COUNT} archived module references."

from .runtime import (  # noqa: E402
    BootstrapContext,
    bootstrap_runtime,
    ensure_utf8_stdio,
    get_julius_home,
    get_legacy_julius_home,
    get_repo_root,
    load_layered_env,
    parse_env_file,
    reexec_in_venv_if_needed,
    resolve_workspace,
)

__all__ = [
    "ARCHIVE_NAME",
    "MODULE_COUNT",
    "PORTING_NOTE",
    "SAMPLE_FILES",
    "BootstrapContext",
    "bootstrap_runtime",
    "ensure_utf8_stdio",
    "get_julius_home",
    "get_legacy_julius_home",
    "get_repo_root",
    "load_layered_env",
    "parse_env_file",
    "reexec_in_venv_if_needed",
    "resolve_workspace",
]
