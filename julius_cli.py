#!/usr/bin/env python3
"""
Deprecated Julius CLI entrypoint shim.
Use `julius` or `run_agent.py` directly. Preserved as a compatibility alias.
"""
import os
import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.stderr.write("[julius] Warning: julius_cli.py is deprecated; forwarding to run_agent.py.\n")
    script_dir = Path(__file__).resolve().parent
    runner_path = script_dir / "run_agent.py"
    sys.exit(subprocess.run([sys.executable, str(runner_path)] + sys.argv[1:], shell=False).returncode)
