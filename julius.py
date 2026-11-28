#!/usr/bin/env python3
"""
Julius Agent — Universal Cross-Platform Launcher (julius.py).

Launches Julius CLI, TUI, or GUI using the virtual environment across
Linux, macOS, and Windows.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT))

from src.platform_compat import IS_WINDOWS, python_executable


def main() -> int:
    args = sys.argv[1:]

    # Check for mode shortcuts
    target_script = PROJECT_ROOT / "run_agent.py"
    if args and args[0] == "--gui":
        target_script = PROJECT_ROOT / "julius_gui.py"
        args = args[1:]
    elif args and args[0] == "--tui":
        target_script = PROJECT_ROOT / "run_agent.py"
        # run_agent.py launches TUI by default when interactive
        args = args[1:]

    py_bin = python_executable(PROJECT_ROOT)

    env = os.environ.copy()
    env["JULIUS_REPO_ROOT"] = str(PROJECT_ROOT)
    env["JULIUS_PYTHON_EXE"] = py_bin
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"

    cmd = [py_bin, str(target_script)] + args

    if IS_WINDOWS:
        res = subprocess.run(cmd, env=env, shell=False)
        return res.returncode
    else:
        try:
            os.execve(py_bin, cmd, env)
        except OSError:
            res = subprocess.run(cmd, env=env, shell=False)
            return res.returncode


if __name__ == "__main__":
    sys.exit(main())
