#!/usr/bin/env python3
# Tell the operating system shell to execute this file using Python 3
"""
Julius CLI Main Runner (run_agent.py).
Provides a minimal, professional terminal interface.
Supports continuous REPL session, persistent browser context, and /new chat reset.
"""

import argparse
import asyncio
import os
from pathlib import Path
import sys
from typing import Optional, List, Dict, Any, Union

# Auto-reexec into project .venv if available and valid (pyvenv.cfg present) so all dependencies are guaranteed
_venv_dir = Path(__file__).resolve().parent / ".venv"
_venv_python = _venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
if _venv_python.exists() and (_venv_dir / "pyvenv.cfg").exists() and Path(sys.executable).resolve() != _venv_python.resolve() and not os.getenv("JULIUS_IN_VENV"):
    os.environ["JULIUS_IN_VENV"] = "1"
    if os.name == "nt":
        import subprocess as _subproc
        sys.exit(_subproc.run([str(_venv_python)] + sys.argv, shell=False).returncode)
    else:
        os.execv(str(_venv_python), [str(_venv_python)] + sys.argv)

# Ensure UTF-8 stdio on Windows/minimal locales so UI symbols and paths never raise UnicodeEncodeError
for _stream_name in ("stdout", "stderr"):
    _stream = getattr(sys, _stream_name, None)
    if _stream and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


# Helper function to discover the Node.js executable on the host system
def find_node_executable() -> Optional[str]:
    """Discover node binary in isolated runtime, PATH or standard system runtimes."""
    import shutil
    # 1. Check isolated Julius runtime first (Windows & POSIX)
    if os.name == "nt":
        isolated_candidates = [
            Path.home() / ".julius" / "runtime" / "node" / "node.exe",
            Path.home() / ".julius" / "runtime" / "node" / "bin" / "node.exe",
        ]
    else:
        isolated_candidates = [
            Path.home() / ".julius" / "runtime" / "node" / "bin" / "node",
        ]
    for isolated_node in isolated_candidates:
        if isolated_node.is_file() and os.access(str(isolated_node), os.X_OK):
            return str(isolated_node)

    # 2. Check if node is directly in system PATH
    cand = shutil.which("node")
    if cand:
        return cand

    # 3. Search common platform system locations
    if os.name == "nt":
        sys_candidates = [
            os.path.expandvars(r"%ProgramFiles%\nodejs\node.exe"),
            os.path.expandvars(r"%ProgramW6432%\nodejs\node.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\nodejs\node.exe"),
            os.path.expandvars(r"%LocalAppData%\Programs\nodejs\node.exe"),
            os.path.join(os.environ.get("NVM_SYMLINK", ""), "node.exe") if os.environ.get("NVM_SYMLINK") else "",
            os.path.join(os.environ.get("VOLTA_HOME", ""), "node.exe") if os.environ.get("VOLTA_HOME") else "",
            os.path.expandvars(r"%USERPROFILE%\scoop\shims\node.exe"),
            os.path.expandvars(r"%ProgramData%\chocolatey\bin\node.exe"),
        ]
    else:
        sys_candidates = [
            "/opt/homebrew/bin/node",
            "/usr/local/bin/node",
            str(Path.home() / ".local" / "bin" / "node"),
        ]
    for p in sys_candidates:
        if p and os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return None


# Zero-latency fast-path for connector management CLI commands (skips heavy Python imports)
if len(sys.argv) >= 2 and sys.argv[1] in ("link", "unlink", "links", "make", "connectors", "connector"):
    import subprocess as _subproc
    _repo_root = Path(__file__).resolve().parent
    _dist_cli = _repo_root / "src" / "tui_ts" / "dist" / "connectors" / "cli.js"
    _src_cli = _repo_root / "src" / "tui_ts" / "src" / "connectors" / "cli.ts"
    _tsx_esm = _repo_root / "src" / "tui_ts" / "node_modules" / "tsx" / "dist" / "esm" / "index.mjs"
    _node_fast = find_node_executable()
    if not _node_fast:
        sys.stderr.write("Node.js runtime not found. Install Node.js 18+ or run setup.\n")
        sys.exit(1)
    _fast_env = os.environ.copy()
    _fast_env["PYTHONIOENCODING"] = "utf-8"
    _fast_env["JULIUS_REPO_ROOT"] = str(_repo_root)
    _fast_env["JULIUS_PYTHON_EXE"] = sys.executable
    _node_dir = str(Path(_node_fast).parent)
    _cur_path = _fast_env.get("PATH", "")
    _path_entries = [os.path.normcase(os.path.normpath(p)) for p in _cur_path.split(os.pathsep) if p]
    if os.path.normcase(os.path.normpath(_node_dir)) not in _path_entries:
        _fast_env["PATH"] = f"{_node_dir}{os.pathsep}{_cur_path}" if _cur_path else _node_dir
    if _dist_cli.is_file():
        _cmd = [_node_fast, str(_dist_cli), *sys.argv[1:]]
    elif _src_cli.is_file() and _tsx_esm.is_file():
        _cmd = [_node_fast, "--import", _tsx_esm.as_uri(), str(_src_cli), *sys.argv[1:]]
    elif _src_cli.is_file():
        _cmd = [_node_fast, str(_src_cli), *sys.argv[1:]]
    else:
        sys.stderr.write("Connector CLI runtime not found. Build src/tui_ts first.\n")
        sys.exit(1)
    sys.exit(_subproc.run(_cmd, env=_fast_env, shell=False).returncode)

# Zero-latency fast-path for `julius search <status|setup-local|clear-cache|query|verify|github>`
if (
    len(sys.argv) >= 3
    and sys.argv[1].lower() == "search"
    and sys.argv[2].lower() in ("status", "setup-local", "clear-cache", "query", "verify", "github")
):
    import subprocess as _subproc
    _repo_root = Path(__file__).resolve().parent
    _dist_search_cli = _repo_root / "src" / "tui_ts" / "dist" / "search" / "cli.js"
    _src_search_cli = _repo_root / "src" / "tui_ts" / "src" / "search" / "cli.ts"
    _tsx_esm = _repo_root / "src" / "tui_ts" / "node_modules" / "tsx" / "dist" / "esm" / "index.mjs"
    _node_fast = find_node_executable()
    if not _node_fast:
        sys.stderr.write("Node.js runtime not found. Install Node.js 18+ or run setup.\n")
        sys.exit(1)
    _fast_env = os.environ.copy()
    _fast_env["PYTHONIOENCODING"] = "utf-8"
    _fast_env["JULIUS_REPO_ROOT"] = str(_repo_root)
    _fast_env["JULIUS_PYTHON_EXE"] = sys.executable
    if _dist_search_cli.is_file():
        _cmd = [_node_fast, str(_dist_search_cli), *sys.argv[2:]]
    elif _src_search_cli.is_file() and _tsx_esm.is_file():
        _cmd = [_node_fast, "--import", _tsx_esm.as_uri(), str(_src_search_cli), *sys.argv[2:]]
    else:
        sys.stderr.write("Search CLI runtime not found. Build src/tui_ts first.\n")
        sys.exit(1)
    sys.exit(_subproc.run(_cmd, env=_fast_env, shell=False).returncode)

# Set terminal window title strictly to "Julius"
try:
    if sys.stdout and sys.stdout.isatty():
        sys.stdout.write("\x1b]0;Julius\x07\x1b]2;Julius\x07")
        sys.stdout.flush()
except Exception:
    pass

# Safely bootstrap runtime & layered .env via canonical bootstrap module
from src.bootstrap.runtime import bootstrap_runtime, load_layered_env, resolve_workspace
from src.config_manager import ConfigManager

_STARTUP_CTX = bootstrap_runtime(inject_environ=True, ensure_stdio=False, reexec_venv=False)

from src.web_agent import WebAgent
from src.agent_config import AgentConfig, get_default_provider, SUPPORTED_PROVIDERS
from src.prompt_linter import lint_prompt
from src.cli.mode_registry import global_mode_registry
from src.cli.presenter import render_final_answer, render_error, HAS_RICH, console
from src.telemetry.logging import configure_logging
from src.telemetry.tracing import get_tracer

import shutil


def print_julius_banner():
    # Measure the current terminal width in columns, defaulting to 80 if undetermined
    width = shutil.get_terminal_size((80, 24)).columns
    # Define ASCII art lines for the JULIUS wordmark
    banner_lines = [
        # Banner row 1
        "╔═════╗ ╔╗   ╔╗ ╔╗      ╔═════╗ ╔╗   ╔╗ ╔═════╗",
        # Banner row 2
        "╚══╗  ║ ║║   ║║ ║║      ╚═╗ ╔═╝ ║║   ║║ ║ ╔═══╝",
        # Banner row 3
        "   ║  ║ ║║   ║║ ║║        ║ ║   ║║   ║║ ║ ╚═══╗",
        # Banner row 4
        "   ║  ║ ║║   ║║ ║║        ║ ║   ║║   ║║ ╚═══╗ ║",
        # Banner row 5
        "╔══╝  ║ ║╚═══╝║ ║╚════╗ ╔═╝ ╚═╗ ║╚═══╝║ ╔═══╝ ║",
        # Banner row 6
        "╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝ ╚═════╝"
    ]
    # Center each banner line across the measured terminal column width
    centered_str = "\n".join(line.center(width) for line in banner_lines)
    # Check if Rich terminal output is available
    if HAS_RICH and console:
        # Print styled gold banner using Rich console
        console.print(f"\n[bold #c8b896]{centered_str}[/bold #c8b896]\n")
    # Otherwise use plain standard print
    else:
        # Print plain text banner
        print(f"\n{centered_str}\n")


def print_help():
    # Multi-line string detailing all available slash commands
    help_text = """
Available Commands:
  /plan <task>   Analyze task and propose step-by-step plan without executing changes
  /act <task>    Execute task directly
  /experiments   Query research experiment history & metrics
  /status        Show system health, Docker status, and environment metrics
  /resume        View and select from active/incomplete tasks for resumption
  /undo          Rollback last file mutations using workspace ledger
  /new           Reset to a fresh chat conversation on the active browser session
  /exit          Close browser and exit Julius CLI
  /help          Show this help message
"""
    # Check if Rich console is available
    if HAS_RICH and console:
        # Print color-formatted help box
        console.print(f"[bold #f59e0b]{help_text}[/bold #f59e0b]")
    # Otherwise print plain help text
    else:
        # Print plain help text
        print(help_text)


class _TrackExplicitProviderAction(argparse.Action):
    """Record provider value while tracking whether --provider/-p was explicitly passed."""

    def __call__(self, parser, namespace, values, option_string=None):
        setattr(namespace, self.dest, values)
        setattr(namespace, "provider_explicit", True)


def parse_args(argv: Optional[List[str]] = None):
    # Create argument parser describing Julius CLI
    parser = argparse.ArgumentParser(
        description="Julius - Autonomous AI system copilot & reasoning agent",
        # Use argument defaults formatter
        formatter_class=argparse.ArgumentDefaultsHelpFormatter
    )
    # Add version flag
    parser.add_argument(
        "--version",
        action="version",
        version="Julius 2.0.0",
        help="Show Julius version and exit"
    )
    # Add optional positional argument for initial task / command
    parser.add_argument(
        "task",
        nargs="*",
        default=[],
        help="Initial task, prompt, or command (e.g. 'doctor', 'config validate', 'audit verify')"
    )
    # Add verbose flag for step-by-step debugging traces
    parser.add_argument(
        # Short and long flag
        "-v", "--verbose",
        action="store_true",
        # Help text
        help="Enable verbose step-by-step trace mode for debugging"
    )
    # Add execution mode argument choice
    parser.add_argument(
        # Flag name
        "--mode",
        # Allowed mode choices
        choices=["Autonomous", "Supervised", "Manual"],
        # Safe Supervised default
        default="Supervised",
        # Help text
        help="Agent execution mode: Autonomous (no prompts), Supervised (confirm destructive), Manual (step-by-step)"
    )
    # Add no-confirm flag to opt into autonomous execution explicitly
    parser.add_argument(
        # Short and long flag
        "-y", "--no-confirm",
        action="store_true",
        # Safe default is False
        default=False,
        # Help text
        help="Run autonomously without asking confirmation for file edits/bash (default: False)"
    )
    # Explicit CLI-only full-access flag
    parser.add_argument(
        "--accept",
        action="store_true",
        default=False,
        help="Launch directly in unrestricted Accept mode (CLI-only; omitted from normal Shift+Tab cycles)"
    )
    # Query the default provider dynamically for help text (preserve default string for CLI compatibility,
    # while tracking explicit CLI override via provider_explicit so saved config isn't shadowed)
    default_prov = get_default_provider()
    parser.set_defaults(provider_explicit=False)
    # Add provider argument allowing selection among canonical models
    parser.add_argument(
        # Short and long flag
        "-p", "--provider",
        action=_TrackExplicitProviderAction,
        default=default_prov,
        # Dynamic validation happens in LLMRouter (permits built-in providers and link:<connector>/<model>)
        help=f"LLM provider to use (e.g. {', '.join(SUPPORTED_PROVIDERS[:6])}, link:<connector>/<model>; default: {default_prov})"
    )
    parser.add_argument(
        "-w", "--workspace",
        default=None,
        help="Workspace directory path (default: current working directory)",
    )
    # Add max-steps argument to limit execution loop iterations
    parser.add_argument(
        # Short and long flag
        "-m", "--max-steps",
        # Cast value to integer
        type=int,
        # Default 0 means unlimited
        default=0,
        # Help text
        help="Maximum number of steps/loops per task (0 for unlimited until job completes)"
    )
    # Add headless flag to run browser invisibly
    parser.add_argument(
        # Flag name
        "--headless",
        action="store_true",
        # Help text
        help="Run browser in headless mode"
    )
    # Add screenshot flag to enable visual perception
    parser.add_argument(
        # Flag name
        "--screenshot",
        action="store_true",
        # Help text
        help="Enable screenshot observation mode"
    )
    # Add websocket URL argument for remote Julius server connection
    parser.add_argument(
        # Flag name
        "--ws",
        # Default to None
        default=None,
        # Help text
        help="Connect to remote Julius server WebSocket (e.g. ws://localhost:8080/ws)",
    )
    # Add profile directory argument for custom browser user data
    parser.add_argument(
        # Flag name
        "--profile-dir",
        # Default to None
        default=None,
        # Help text
        help="Custom browser profile directory (bypasses default profile rotation)",
    )
    # Add interactive TUI engine choice argument
    parser.add_argument(
        # Flag name
        "--tui-engine",
        # Supported TUI engines
        choices=["ts", "python", "auto"],
        # Default to auto detection
        default="auto",
        # Help text
        help="Interactive TUI engine: 'ts' (Fast React Ink), 'python' (Textual), or 'auto' (TS if node is present)",
    )
    # Add shortcut flag to force TypeScript React Ink TUI
    parser.add_argument(
        # Flag name
        "--ts",
        action="store_true",
        # Help text
        help="Shortcut to force high-speed TypeScript React Ink TUI",
    )
    # Add shortcut flag to force Python Textual TUI
    parser.add_argument(
        # Flag name
        "--python-tui",
        action="store_true",
        # Help text
        help="Shortcut to force legacy Python Textual TUI",
    )
    # Add first-run setup wizard flag
    parser.add_argument(
        "--setup",
        action="store_true",
        help="Run interactive first-run onboarding setup and health check",
    )
    # Add flag indicating execution directly from install.sh handoff
    parser.add_argument(
        "--from-installer",
        action="store_true",
        help="Internal flag passed during install.sh handoff into interactive setup",
    )
    # Parse and return the argument namespace
    return parser.parse_args(argv)


# Function to spawn and run the compiled TypeScript React Ink TUI
def launch_ts_tui(node_bin: str, model: Optional[str] = None, accept: bool = False, workspace: Optional[str] = None) -> int:
    """Launch the high-performance TypeScript React Ink TUI."""
    import subprocess
    import shutil

    tui_ts_dir = Path(__file__).resolve().parent / "src" / "tui_ts"
    dist_index = tui_ts_dir / "dist" / "index.js"
    src_index = tui_ts_dir / "src" / "index.tsx"

    # Auto-compile if dist/index.js is missing or older than any source file in src/tui_ts/src
    needs_build = not dist_index.exists()
    if not needs_build and tui_ts_dir.exists():
        try:
            src_files = list((tui_ts_dir / "src").rglob("*.ts*"))
            if src_files:
                latest_src_mtime = max(p.stat().st_mtime for p in src_files)
                needs_build = latest_src_mtime > dist_index.stat().st_mtime
        except Exception:
            pass

    if needs_build:
        if os.name == "nt":
            _local_npm = Path(node_bin).parent / "npm.cmd"
            npm_bin = (
                (str(_local_npm) if _local_npm.is_file() else None)
                or shutil.which("npm.cmd")
                or shutil.which("npm")
                or shutil.which("pnpm.cmd")
                or shutil.which("yarn.cmd")
            )
        else:
            _local_npm = Path(node_bin).parent / "npm"
            npm_bin = (
                shutil.which("npm")
                or (str(_local_npm) if _local_npm.is_file() else None)
                or shutil.which("pnpm")
                or shutil.which("yarn")
            )
        built = False
        build_err = ""
        if npm_bin and (shutil.which(npm_bin) or os.path.exists(npm_bin)):
            try:
                res = subprocess.run(
                    [npm_bin, "run", "build"],
                    cwd=str(tui_ts_dir),
                    check=False,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                built = res.returncode == 0
                if not built and res.stderr:
                    build_err = res.stderr.strip()
            except Exception as exc:
                build_err = str(exc)
        if not built:
            tsc_bin = tui_ts_dir / "node_modules" / "typescript" / "bin" / "tsc"
            if tsc_bin.exists():
                try:
                    res_tsc = subprocess.run(
                        [node_bin, str(tsc_bin), "--project", "tsconfig.json"],
                        cwd=str(tui_ts_dir),
                        check=False,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                    )
                    built = res_tsc.returncode == 0
                    if not built and res_tsc.stderr:
                        build_err = res_tsc.stderr.strip()
                except Exception as exc:
                    build_err = str(exc)
        if not built and dist_index.exists():
            print(
                f"[julius] Warning: failed to rebuild TypeScript TUI ({build_err or 'build tool unavailable'}); using existing dist/index.js",
                file=sys.stderr,
            )

    # Extract the directory containing the node binary
    node_dir = str(Path(node_bin).parent)
    # Copy current environment variables
    env = os.environ.copy()
    repo_root = str(Path(__file__).resolve().parent)
    env["JULIUS_PYTHON_EXE"] = sys.executable
    env["JULIUS_REPO_ROOT"] = repo_root
    # Read current PATH string and prepend node_dir if not already present (case-normalized on Windows)
    current_path = env.get("PATH", "")
    path_entries = [os.path.normcase(os.path.normpath(p)) for p in current_path.split(os.pathsep) if p]
    if os.path.normcase(os.path.normpath(node_dir)) not in path_entries:
        env["PATH"] = f"{node_dir}{os.pathsep}{current_path}" if current_path else node_dir
    # Force unbuffered UTF-8 Python stdio
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    # Enable 256-color support for Ink
    env["FORCE_COLOR"] = "2"
    # Remove COLORTERM to prevent terminal color misconfigurations
    env.pop("COLORTERM", None)

    resolved_ws = str(resolve_workspace(workspace))
    if not dist_index.exists():
        # Fall back to tsx JS entrypoint (cross-platform) or tsx CLI shim if available
        tsx_cli_mjs = tui_ts_dir / "node_modules" / "tsx" / "dist" / "cli.mjs"
        if tsx_cli_mjs.is_file():
            cmd = [node_bin, str(tsx_cli_mjs), str(src_index), "--workspace", resolved_ws]
            if model:
                cmd.extend(["--model", model])
            if accept:
                cmd.append("--accept")
            res = subprocess.run(cmd, env=env, shell=False)
            return res.returncode
        tsx_local = tui_ts_dir / "node_modules" / ".bin" / ("tsx.cmd" if os.name == "nt" else "tsx")
        tsx_cand = shutil.which("tsx") or str(tsx_local)
        if tsx_cand and os.path.isfile(tsx_cand) and (os.name == "nt" or os.access(tsx_cand, os.X_OK)):
            cmd = [tsx_cand, str(src_index), "--workspace", resolved_ws]
            if model:
                cmd.extend(["--model", model])
            if accept:
                cmd.append("--accept")
            res = subprocess.run(cmd, env=env, shell=False)
            return res.returncode
        return 1

    cmd = [node_bin, str(dist_index)]
    cmd.extend(["--workspace", resolved_ws])
    # If a specific model was requested
    if model:
        # Append --model argument and model name
        cmd.extend(["--model", model])
    if accept:
        cmd.append("--accept")

    # Run the subprocess and wait for user session termination
    res = subprocess.run(cmd, env=env, shell=False)
    # Return the process exit code
    return res.returncode


# Asynchronous function to execute a prompt on the agent instance and handle slash commands
async def execute_task_on_agent(agent: WebAgent, raw_prompt: str, verbose: bool = False):
    """Execute a task prompt on the shared agent instance."""
    # Resolve any slash command prefixes using the global mode registry
    mode_res = global_mode_registry.resolve(raw_prompt)
    # Extract the sanitized task prompt
    task_prompt = mode_res.task

    # Handle /exit slash command
    if mode_res.mode == 'exit':
        # Return EXIT signal
        return 'EXIT'

    # Handle /new slash command to start a fresh chat on the browser session
    if mode_res.mode == 'new':
        # Start new chat session on active browser tab
        await agent.start_new_chat()
        # Print confirmation message using Rich if available
        if HAS_RICH and console:
            # Print styled confirmation
            console.print("[bold green]✨ Started a new chat session.[/bold green]\n")
        # Otherwise print plain text confirmation
        else:
            # Print plain text confirmation
            print("✨ Started a new chat session.\n")
        # Return NEW signal
        return 'NEW'

    # Handle /help slash command
    if mode_res.mode == 'help':
        # Print the help message
        print_help()
        # Return HELP signal
        return 'HELP'

    # Handle /copy slash command to copy previous response to system clipboard
    if mode_res.mode == 'copy':
        from src.platform_compat import copy_to_clipboard
        # Retrieve previous assistant answer summary or fallback message
        msg = getattr(agent, 'last_summary', None) or "No output available to copy."
        # Attempt to copy string to OS clipboard
        if copy_to_clipboard(msg):
            # Print success message with character count using Rich if available
            if HAS_RICH and console:
                # Print styled success message
                console.print(f"[bold green]📋 Copied response ({len(msg)} chars) to system clipboard![/bold green]\n")
            # Otherwise print plain text success message
            else:
                # Print plain text success message
                print(f"📋 Copied response ({len(msg)} chars) to system clipboard!\n")
        # If clipboard copy failed
        else:
            # Print error message using Rich if available
            if HAS_RICH and console:
                # Print styled error message
                console.print("[bold red]❌ Failed to copy to clipboard.[/bold red]\n")
            # Otherwise print plain text error message
            else:
                # Print plain text error message
                print("❌ Failed to copy to clipboard.\n")
        # Return COPY signal
        return 'COPY'

    # Print debug information if verbose flag is set
    if verbose:
        # Print mode details
        print(f"Mode: {mode_res.mode} | Requires Plan: {mode_res.requires_plan} | High Risk: {mode_res.is_destructive}")

    # Handle /plan mode where user wants an implementation plan before execution
    if mode_res.requires_plan:
        # Compose planning prompt instruction
        plan_task = (
            # Planning mode header
            f"[PLANNING MODE] Do NOT execute file changes or shell commands yet. "
            # Instruction to analyze task
            f"Analyze the task and return a clear, step-by-step implementation plan. "
            # Instruction on closing action
            f"End with the converse or done action summarizing your proposed plan.\n\n"
            # Appended task prompt
            f"Task: {task_prompt}"
        )
        # Execute the planning prompt on the agent
        await agent.run(plan_task)

        # If running interactively, ask user for approval to execute the plan
        if bool(sys.stdin and sys.stdin.isatty()):
            # Prompt user for input
            ans = input("\nProceed to execute this plan? [a]ccept (/act) / [d]ecline: ").strip().lower()
            # If user accepted the plan
            if ans in ('a', 'accept', 'y', 'yes', '/act'):
                # Print execution notification
                print("\n▶ Executing plan...")
                # Run the actual task prompt
                await agent.run(task_prompt)
            # If user declined the plan
            else:
                # Print cancellation notice
                print("Execution cancelled.")
    # Standard task execution mode without pre-planning
    else:
        # Run prompt directly on the agent
        await agent.run(task_prompt)

    # Return OK signal
    return 'OK'


# Main asynchronous application entry point
async def main():
    # Parse CLI flags and arguments
    args = parse_args()

    boot_ctx = bootstrap_runtime(workspace=getattr(args, "workspace", None), cli_args=args, inject_environ=True, ensure_stdio=False)
    provider_explicit = bool(getattr(args, "provider_explicit", False))
    resolved_provider = (
        args.provider
        if provider_explicit
        else boot_ctx.config_manager.resolve_provider(args.provider or get_default_provider())
    )

    accept_flag = bool(getattr(args, "accept", False))
    # Determine confirm_actions setting based on mode and flags
    confirm_actions = False if (accept_flag or args.no_confirm or args.mode.lower() == "autonomous") else True

    # Build dictionary of configuration options
    config_args = {
        # Model provider name
        "provider": resolved_provider,
        # Workspace containment directory
        "allowed_directory": str(boot_ctx.workspace),
        # Maximum execution steps
        "max_steps": args.max_steps,
        # Confirmation flag
        "confirm_actions": confirm_actions,
        # Screenshot observation flag
        "screenshot_mode": args.screenshot,
        # Headless browser flag
        "headless": args.headless,
        # Verbose logging flag
        "verbose": args.verbose,
    }
    # If custom browser profile directory was supplied
    if args.profile_dir:
        # Add profile directory to configuration dictionary
        config_args["profile_dir"] = args.profile_dir

    # Instantiate AgentConfig object with configuration dictionary
    config = AgentConfig(**config_args)
    config.set_execution_mode("Autonomous" if accept_flag else args.mode)

    # Normalize task string from arguments
    task_str = " ".join(args.task).strip() if isinstance(args.task, list) else (args.task or "").strip()

    # First-run setup check
    if getattr(args, "setup", False) or (task_str and task_str.lower() in ("setup", "--setup")):
        node_bin = find_node_executable()
        tui_ts_dir = Path(__file__).resolve().parent / "src" / "tui_ts"
        dist_index = tui_ts_dir / "dist" / "index.js"
        tsx_cli_mjs = tui_ts_dir / "node_modules" / "tsx" / "dist" / "cli.mjs"
        if node_bin and (dist_index.exists() or tsx_cli_mjs.is_file()) and bool(sys.stdin and sys.stdin.isatty()):
            import subprocess
            if dist_index.exists():
                cmd = [node_bin, str(dist_index), "--setup", "--workspace", str(boot_ctx.workspace)]
            else:
                cmd = [node_bin, str(tsx_cli_mjs), str(tui_ts_dir / "src" / "index.tsx"), "--setup", "--workspace", str(boot_ctx.workspace)]
            if getattr(args, "from_installer", False):
                cmd.append("--from-installer")
            node_dir = str(Path(node_bin).parent)
            env = os.environ.copy()
            env["JULIUS_PYTHON_EXE"] = sys.executable
            env["JULIUS_REPO_ROOT"] = str(Path(__file__).resolve().parent)
            env["FORCE_COLOR"] = "2"
            env.pop("COLORTERM", None)
            cur_p = env.get("PATH", "")
            path_entries = [os.path.normcase(os.path.normpath(p)) for p in cur_p.split(os.pathsep) if p]
            if os.path.normcase(os.path.normpath(node_dir)) not in path_entries:
                env["PATH"] = f"{node_dir}{os.pathsep}{cur_p}" if cur_p else node_dir
            res = subprocess.run(cmd, env=env)
            sys.exit(res.returncode)

        from src.cli.setup_wizard import run_first_run_setup
        run_first_run_setup()
        return

    # Check for dedicated CLI utility commands
    if task_str:
        task_tokens = task_str.split()
        cmd = task_tokens[0].lower()
        subcmd = task_tokens[1].lower() if len(task_tokens) > 1 else None

        if cmd == "doctor":
            from src.cli.doctor import run_doctor
            sys.exit(run_doctor())
        elif cmd == "config":
            from src.cli.config import validate_config, show_resolved_config
            if subcmd == "validate":
                ok = validate_config()
                sys.exit(0 if ok else 1)
            else:
                show_resolved_config()
                return
        elif cmd == "audit":
            from src.cli.audit import run_audit_verify
            sys.exit(run_audit_verify())
        elif cmd == "stats":
            from src.telemetry.local_stats import print_local_stats
            print_local_stats()
            return
        elif cmd == "jobs":
            from src.cli.jobs import (
                list_jobs_cli,
                cancel_job_cli,
                show_job_logs,
                submit_job_cli,
                resume_job_cli,
                run_worker_cli,
            )
            if subcmd == "submit" and len(task_tokens) > 2:
                submit_job_cli(" ".join(task_tokens[2:]))
            elif subcmd == "resume" and len(task_tokens) > 2:
                resume_job_cli(task_tokens[2])
            elif subcmd in ("worker", "start-worker"):
                run_worker_cli()
            elif subcmd == "cancel" and len(task_tokens) > 2:
                cancel_job_cli(task_tokens[2])
            elif subcmd == "logs" and len(task_tokens) > 2:
                show_job_logs(task_tokens[2])
            else:
                list_jobs_cli()
            return
        elif cmd == "update":
            from src.updater.manifest import fetch_latest_manifest
            from src.updater.verify import verify_update_signature
            from src.updater.swap import apply_atomic_update
            print("🔍 Checking for updates (WS7)...")
            try:
                manifest = fetch_latest_manifest()
                if manifest:
                    print(f"Latest release: v{manifest.version}")
                else:
                    print("Julius is up to date.")
            except Exception as e:
                print(f"Update check completed: {e}")
            return
        elif cmd == "license":
            from src.licensing.store import get_installed_license, install_license
            from src.licensing.verify import verify_license_offline
            if subcmd == "status" or not subcmd:
                lic = get_installed_license()
                if lic:
                    ok, res = verify_license_offline(lic)
                    tier_name = res.tier.value if (ok and res) else "Invalid"
                    print(f"📋 License Status: {tier_name.upper()} (Valid: {ok})")
                else:
                    print("📋 License Status: Community Edition (No license key installed)")
            elif subcmd == "activate" and len(task_tokens) > 2:
                install_license(task_tokens[2])
                print("✅ License key installed successfully.")
            return
        elif cmd == "auth":
            from src.auth.apikeys import ApiKeyStore
            store = ApiKeyStore()
            if subcmd == "create":
                name = task_tokens[2] if len(task_tokens) > 2 else "default"
                raw, rec = store.generate_key(name=name, user_id=1)
                print(f"✅ Created API Key: {raw}")
            elif subcmd == "list":
                keys = store.list_keys(user_id=1)
                for k in keys:
                    print(f"{k.prefix}... ({k.name}) - Active: {not k.revoked}")
            return
        elif cmd == "backup":
            import time
            from src.cli.backup import perform_online_backup
            src_db = Path.cwd() / ".julius" / "memory.db"
            dst_db = Path.cwd() / ".julius" / f"backup_memory_{int(time.time())}.db"
            perform_online_backup(src_db, dst_db)
            return
        elif cmd == "restore" and subcmd:
            from src.cli.backup import perform_online_restore
            target_db = Path.cwd() / ".julius" / "memory.db"
            perform_online_restore(task_tokens[1], target_db)
            return
        elif cmd == "diagnostics":
            from src.cli.diagnostics import generate_support_bundle
            generate_support_bundle()
            return
        elif cmd == "search" and subcmd in ("status", "setup-local", "clear-cache", "query", "verify", "github"):
            import subprocess as _subproc
            repo_root = Path(__file__).resolve().parent
            dist_cli = repo_root / "src" / "tui_ts" / "dist" / "search" / "cli.js"
            src_cli = repo_root / "src" / "tui_ts" / "src" / "search" / "cli.ts"
            tsx_esm = repo_root / "src" / "tui_ts" / "node_modules" / "tsx" / "dist" / "esm" / "index.mjs"
            node_bin = find_node_executable()
            if not node_bin:
                sys.stderr.write("Node.js runtime not found.\n")
                sys.exit(1)
            if dist_cli.is_file():
                s_cmd = [node_bin, str(dist_cli), *task_tokens[1:]]
            elif src_cli.is_file() and tsx_esm.is_file():
                s_cmd = [node_bin, "--import", tsx_esm.as_uri(), str(src_cli), *task_tokens[1:]]
            else:
                sys.stderr.write("Search CLI runtime not found.\n")
                sys.exit(1)
            sys.exit(_subproc.run(s_cmd, shell=False).returncode)

    # Check if a single task prompt was provided via command line
    if task_str:
        # Create WebAgent configured to close browser upon completion
        agent = WebAgent(config, keep_browser_open=False)
        if accept_flag:
            agent.set_mode("accept")
        # Protect task execution in try-finally block
        try:
            # Execute prompt on agent
            await execute_task_on_agent(agent, lint_prompt(task_str), verbose=args.verbose)
        # Ensure agent browser is closed cleanly
        finally:
            # Close agent and browser
            await agent.close()
        # Exit main function
        return

    # Check if interactive session can launch full TUI
    if bool(sys.stdin and sys.stdin.isatty()) or args.ts:
        # Check if user forced Python Textual TUI
        force_python = args.python_tui or args.tui_engine == "python"
        # Check if user forced TypeScript TUI
        force_ts = args.ts or args.tui_engine == "ts"

        # If Python Textual TUI was not forced
        if not force_python:
            # Attempt to discover Node.js executable
            node_bin = find_node_executable()
            # If Node.js is installed
            if node_bin:
                # Launch the TypeScript React Ink TUI (pass --model only when explicitly provided on CLI)
                explicit_model = args.provider if provider_explicit else None
                ret = launch_ts_tui(node_bin, model=explicit_model, accept=accept_flag, workspace=str(boot_ctx.workspace))
                # If TUI exited cleanly or was explicitly forced
                if ret == 0 or force_ts:
                    # Return cleanly
                    return

        # Fallback to Python Textual TUI if Node is missing or failed
        try:
            from src.cli.v3_tui import launch_v3_tui_async
            # Launch Python Textual TUI asynchronously
            await launch_v3_tui_async(workspace_dir=str(boot_ctx.workspace), config=config, initial_task=args.task, ws_url=args.ws)
            # Return after Textual exits
            return
        # If Textual is not installed
        except ImportError:
            # Fall through to standard terminal REPL
            pass

    # Fallback interactive terminal REPL mode
    print_julius_banner()

    # Create long-running WebAgent with browser kept open between turns
    agent = WebAgent(config, keep_browser_open=True)
    if accept_flag:
        agent.set_mode("accept")

    # Protect interactive REPL loop in try-finally block
    try:
        # Loop indefinitely accepting user prompts
        while True:
            # Protect individual turn in try-block
            try:
                # Prompt user for input with colorful prompt string using Rich if available
                if HAS_RICH and console:
                    # Read input using Rich console
                    prompt_input = console.input("[bold red]j[/][bold yellow]u[/][bold green]l[/][bold cyan]i[/][bold blue]u[/][bold magenta]s[/]>[/] ").strip()
                # Otherwise read input using standard input
                else:
                    # Read input using standard input
                    prompt_input = input("julius> ").strip()

                # If prompt is empty
                if not prompt_input:
                    # Skip to next iteration
                    continue

                # Execute prompt on agent
                res = await execute_task_on_agent(agent, lint_prompt(prompt_input), verbose=args.verbose)
                # If user entered /exit command
                if res == 'EXIT':
                    # Print farewell message
                    print("👋 Goodbye!")
                    # Break loop to exit
                    break

            # Handle Ctrl+C interrupt gracefully
            except KeyboardInterrupt:
                # Print hint on how to exit
                print("\n(Use /exit or Ctrl+D to exit Julius CLI)")
                # Continue loop
                continue
            # Handle Ctrl+D / EOF interrupt gracefully
            except EOFError:
                # Print farewell message
                print("\n👋 Goodbye!")
                # Break loop to exit
                break
            # Handle unexpected runtime exceptions
            except Exception as e:
                # Log diagnostic path if available
                diag_path = getattr(agent, 'diag', None) and getattr(agent.diag, 'path', None)
                # If verbose mode is enabled, print full error
                if args.verbose:
                    # Print error details
                    print(f"\n❌ Task failed: {e}")
                    if diag_path:
                        print(f"   Diagnostic log: {diag_path}")
                # Otherwise render clean error notification
                else:
                    # Render error notification
                    render_error(str(e))
                    if diag_path:
                        render_error(f"Diagnostic log: {diag_path}")

    # Ensure agent is closed when exiting REPL loop
    finally:
        # Close agent and browser resources cleanly
        await agent.close()


# Check if script is run as main module
if __name__ == "__main__":
    # Protect asyncio run in try-block
    try:
        # Run main async coroutine until completion
        asyncio.run(main())
    # Catch keyboard interrupt
    except KeyboardInterrupt:
        # Print exit notice
        print("\nCLI exited.")
