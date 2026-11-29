"""Shell, git, pytest/test runner, Python, and checkpoint tool implementations."""
from __future__ import annotations

import asyncio
import concurrent.futures
import json
import logging
import os
import re as _re
import shlex
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from src.action_executor import ActionExecutor, ActionResult

logger = logging.getLogger(__name__)


def _result(executor: "ActionExecutor", **kwargs: Any) -> "ActionResult":
    from src.action_executor import ActionResult

    return ActionResult(**kwargs)


def normalize_command_unicode_filenames(executor: "ActionExecutor", command: str) -> str:
    """Resolve ASCII space references in bash commands to macOS Screenshot narrow no-break spaces."""
    dirs_to_check: set[str] = set()
    if executor._last_working_dir and os.path.isdir(executor._last_working_dir):
        dirs_to_check.add(executor._last_working_dir)
    if executor.workspace_root and os.path.isdir(executor.workspace_root):
        dirs_to_check.add(executor.workspace_root)

    for m in _re.finditer(
        r'(?:(?:[a-zA-Z]:[/\\][^\s"\';|><&]+)|(?:/[^\s"\';|><&]+)|(?:~[/\\][^\s"\';|><&]+))',
        command,
    ):
        p = os.path.expanduser(m.group(0))
        if os.path.isdir(p):
            dirs_to_check.add(p)
        elif os.path.isdir(os.path.dirname(p)):
            dirs_to_check.add(os.path.dirname(p))

    if "Desktop" in command:
        dt = os.path.expanduser("~/Desktop")
        if os.path.isdir(dt):
            dirs_to_check.add(dt)

    for d in dirs_to_check:
        try:
            for fname in os.listdir(d):
                if "\u202f" in fname or "\u00a0" in fname:
                    norm_fname = fname.replace("\u202f", " ").replace("\u00a0", " ")
                    if norm_fname in command:
                        command = command.replace(norm_fname, fname)
        except OSError:
            pass
    return command


def run_bash(
    executor: "ActionExecutor",
    command: str,
    timeout: int | None = None,
    run_in_background: bool = False,
) -> "ActionResult":
    """Execute a shell command through policy, sandbox, and stateful shell guards."""
    from src.action_executor import DockerSandbox, NativeSandbox

    cmd_safe, cmd_reason = executor._command_policy.validate_command(command)
    if not cmd_safe:
        logger.warning("Command blocked by command policy: %s", cmd_reason)
        return _result(executor, success=False, output=cmd_reason, action="run_bash", error="security_violation")

    is_safe, reason = executor._policy.is_command_safe(command)
    if not is_safe:
        logger.warning("Command blocked by security policy: %s", reason)
        return _result(executor, success=False, output=reason, action="run_bash", error="security_violation")

    if run_in_background:
        if hasattr(executor._shell, "execute_detached"):
            try:
                detached_res = executor._shell.execute_detached(command)
                task_id = detached_res["execution_id"]
                bg_info = {
                    "task_id": task_id,
                    "execution_id": task_id,
                    "command": command,
                    "status": "running",
                    "start_time": time.time(),
                    "pid": detached_res.get("pid"),
                    "output": "",
                    "success": None,
                }
                executor._background_tasks[task_id] = bg_info
                lifecycle_cb = getattr(executor, "_on_process_lifecycle", None)
                if lifecycle_cb:
                    lifecycle_cb({"type": "process_detached", **detached_res})
                return _result(
                    executor,
                    success=True,
                    output=f"Command running detached in background with task_id '{task_id}': {command}",
                    action="run_bash",
                    data={"task_id": task_id, "execution_id": task_id, "is_background": True, "pid": detached_res.get("pid")},
                )
            except Exception as det_err:
                logger.warning("execute_detached failed, falling back to thread: %s", det_err)

        task_id = f"bg_{uuid.uuid4().hex[:8]}"
        cancel_event = threading.Event()
        bg_timeout = timeout or 3600
        bg_info: dict[str, Any] = {
            "task_id": task_id,
            "command": command,
            "status": "running",
            "start_time": time.time(),
            "output": "",
            "success": None,
            "thread": None,
            "cancel_event": cancel_event,
            "timeout": bg_timeout,
        }
        executor._background_tasks[task_id] = bg_info

        def _bg_runner() -> None:
            try:
                s, o = executor._shell.execute_command(command, timeout=bg_timeout)
                if bg_info.get("status") != "timed_out":
                    bg_info["status"] = "completed" if s else "failed"
                    bg_info["success"] = s
                else:
                    bg_info["success"] = False
                bg_info["output"] = o
            except Exception as bg_err:
                if bg_info.get("status") != "timed_out":
                    bg_info["status"] = "failed"
                bg_info["error"] = str(bg_err)
            finally:
                cancel_event.set()
                bg_info["end_time"] = time.time()

        t = threading.Thread(target=_bg_runner, daemon=True, name=f"julius-bg-{task_id}")
        bg_info["thread"] = t
        t.start()

        def _bg_watchdog() -> None:
            if not cancel_event.wait(bg_timeout + 5):
                if bg_info.get("status") == "running":
                    bg_info["status"] = "timed_out"
                    cancel_event.set()
                    try:
                        executor._shell.cancel_current_command()
                        exec_id = bg_info.get("execution_id")
                        if exec_id and hasattr(executor._shell, "terminate_detached"):
                            executor._shell.terminate_detached(exec_id)
                    except Exception as exc:
                        logger.debug("Background watchdog cleanup error: %s", exc)
                    logger.warning("Background task '%s' timed out and terminated after %ss", task_id, bg_timeout)

        threading.Thread(target=_bg_watchdog, daemon=True, name=f"julius-bg-wd-{task_id}").start()
        return _result(
            executor,
            success=True,
            output=f"Command running detached in background with task_id '{task_id}': {command}",
            action="run_bash",
            data={"task_id": task_id, "is_background": True},
        )

    effective_timeout = timeout or executor.bash_timeout
    if timeout is None and ("find ~" in command or "du -sh ~/*" in command or "find $HOME" in command):
        if "-prune" not in command and "-maxdepth" not in command:
            effective_timeout = min(effective_timeout, 15)
            logger.info("Capping unconstrained search command timeout to %ss", effective_timeout)
    if timeout is None and any(
        srv in command.lower()
        for srv in ("npm start", "npm run dev", "yarn start", "yarn dev", "node server", "python -m http.server", "uvicorn ", "flask run")
    ):
        effective_timeout = min(effective_timeout, 15)
        logger.info("Capping foreground server command to %ss: %s", effective_timeout, command[:60])

    command = executor._normalize_command_unicode_filenames(command)
    logger.info("Executing bash: %s", command)

    mkdir_match = _re.search(r'mkdir\s+(?:-p\s+)?["\']?([^\s"\';|><&<]+)', command)
    if mkdir_match:
        new_dir = os.path.expanduser(mkdir_match.group(1))
        executor._last_working_dir = (
            str(Path(new_dir).resolve()) if os.path.isabs(new_dir) else str((Path(executor.workspace_root) / new_dir).resolve())
        )

    cd_match = _re.search(r'cd\s+(?:/[dD]\s+)?["\']?([^\s"\';|><&<]+)', command)
    if cd_match:
        cd_dir = os.path.expanduser(cd_match.group(1))
        executor._last_working_dir = (
            str(Path(cd_dir).resolve()) if os.path.isabs(cd_dir) else str((Path(executor.workspace_root) / cd_dir).resolve())
        )

    if executor.cluster_executor and getattr(executor.cluster_executor, "is_remote_available", False):
        patterns = getattr(executor.cluster_executor.config, "offload_patterns", [])
        if any(p in command for p in patterns):
            logger.info("Transparently offloading heavy command to cluster: %s", command[:60])
            return executor.run_remote(command, timeout=effective_timeout)

    use_isolated_sandbox = False
    if not executor._host_access_allowed and executor._sandbox is not None:
        is_docker_sandbox = DockerSandbox is not None and isinstance(executor._sandbox, DockerSandbox) and executor._sandbox.is_available()
        is_custom_sandbox = (
            NativeSandbox is not None
            and not isinstance(executor._sandbox, NativeSandbox)
            and not (DockerSandbox is not None and isinstance(executor._sandbox, DockerSandbox))
            and hasattr(executor._sandbox, "run")
        )
        use_isolated_sandbox = bool(is_docker_sandbox or is_custom_sandbox)
        if not use_isolated_sandbox:
            logger.debug(
                "Docker sandbox unavailable (%s active); running policy-checked command via sanitized StatefulShell.",
                type(executor._sandbox).__name__,
            )

    if use_isolated_sandbox:
        logger.info("Executing bash inside %s", type(executor._sandbox).__name__)
        success, output = executor._sandbox.run(command, timeout=effective_timeout)
    else:
        chunk_cb = getattr(executor, "_on_terminal_chunk", None)
        if hasattr(executor._shell, "execute_command_streaming") and chunk_cb:
            success, output = executor._shell.execute_command_streaming(
                command,
                on_chunk=chunk_cb,
                timeout=effective_timeout,
                max_chars=executor.max_bash_output_chars or 5000,
            )
        else:
            success, output = executor._shell.execute_command(command, timeout=effective_timeout)

    cmd_stripped = command.strip()
    cmd_lower = cmd_stripped.lower()
    is_removal_cmd = bool(
        cmd_stripped.startswith(("rm ", "rm\t", "rm -", "trash ", "/bin/rm ", "/usr/bin/rm "))
        or cmd_lower.startswith(("del ", "del\t", "erase ", "rmdir ", "rd ", "remove-item "))
        or " -delete" in cmd_stripped
    )
    if not success and is_removal_cmd:
        lower_out = output.lower()
        if any(
            term in lower_out
            for term in (
                "no such file or directory",
                "no matches found",
                "cannot remove",
                "not found",
                "does not exist",
                "could not find",
                "cannot find the path",
                "cannot find the file",
                "cannot find path",
            )
        ):
            success = True
            output = f"No matching files found to remove (already absent / clean).\n{output.strip()}".strip()

    if len(output) > executor.max_bash_output_chars:
        output = output[: executor.max_bash_output_chars] + f"\n\n... (output truncated at {executor.max_bash_output_chars} chars)"

    return _result(executor, success=success, output=output, action="run_bash", error=None if success else "non-zero exit")


def run_remote(executor: "ActionExecutor", command: str, timeout: int | None = None) -> "ActionResult":
    """Offload CPU-heavy workload to cluster or fall back to local bash."""
    effective_timeout = timeout or executor.bash_timeout
    if not executor.cluster_executor or not getattr(executor.cluster_executor, "is_remote_available", False):
        logger.info("Remote cluster unavailable, executing locally")
        return executor.run_bash(command, timeout=effective_timeout)
    try:
        def _runner():
            return asyncio.run(executor.cluster_executor.run_remote(command, timeout=float(effective_timeout)))

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            res = pool.submit(_runner).result(timeout=effective_timeout + 15)

        return _result(
            executor,
            success=res.success,
            output=res.output,
            action="run_remote",
            error=res.error if not res.success else None,
            data={"executed_remotely": res.executed_remotely, "duration_ms": res.duration_ms},
        )
    except Exception as exc:
        logger.warning("Remote execution failed with exception: %s, falling back to local", exc)
        return executor.run_bash(command, timeout=effective_timeout)


def git_operation(executor: "ActionExecutor", subcommand: str) -> "ActionResult":
    """Execute a git subcommand safely with shell=False and token validation."""
    raw = str(subcommand or "").strip()
    if not raw:
        return _result(executor, success=False, output="Empty git subcommand.", action="git", error="invalid_args")
    forbidden_meta = (";", "&&", "||", "|", "`", "$(", ">", "<", "\n", "\r")
    if any(tok in raw for tok in forbidden_meta):
        return _result(executor, success=False, output="Blocked potentially unsafe shell control characters in git subcommand.", action="git", error="security_violation")
    try:
        argv = [a.strip("\"'") for a in shlex.split(raw, posix=False)] if os.name == "nt" else shlex.split(raw)
    except ValueError as exc:
        return _result(executor, success=False, output=f"Malformed git subcommand arguments: {exc}", action="git", error="security_violation")
    if not argv:
        return _result(executor, success=False, output="Empty git subcommand.", action="git", error="invalid_args")

    full_cmd = f"git {raw}"
    cmd_safe, cmd_reason = executor._command_policy.validate_command(full_cmd)
    if not cmd_safe:
        return _result(executor, success=False, output=cmd_reason, action="git", error="security_violation")
    is_safe, reason = executor._policy.is_command_safe(full_cmd)
    if not is_safe:
        return _result(executor, success=False, output=reason, action="git", error="security_violation")

    try:
        proc = subprocess.run(
            ["git", *argv],
            cwd=executor.workspace_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=executor.bash_timeout,
            env=executor._command_policy.get_sanitized_env(),
            shell=False,
        )
        parts = []
        if proc.stdout:
            parts.append(proc.stdout)
        if proc.stderr:
            parts.append(f"[STDERR]\n{proc.stderr}" if parts else proc.stderr)
        out = "\n".join(parts).strip() or "(no output)"
        if len(out) > executor.max_bash_output_chars:
            out = out[: executor.max_bash_output_chars] + f"\n\n... (output truncated at {executor.max_bash_output_chars} chars)"
        return _result(
            executor,
            success=(proc.returncode == 0),
            output=out,
            action="git",
            error=None if proc.returncode == 0 else f"exit_code_{proc.returncode}",
        )
    except subprocess.TimeoutExpired:
        return _result(executor, success=False, output=f"git command timed out after {executor.bash_timeout}s.", action="git", error="timeout")
    except Exception as exc:
        return _result(executor, success=False, output=f"git error: {exc}", action="git", error=str(exc))


def run_tests(executor: "ActionExecutor", command: str | None = None, target: str | None = None) -> "ActionResult":
    """Run project tests using custom or auto-detected test runner command."""
    try:
        safe_target = ""
        if target:
            target_str = str(target).strip()
            if any(ch in target_str for ch in (";", "&", "|", "`", "$", ">", "<", "\n", "\r")):
                return _result(executor, success=False, output="Blocked shell metacharacters in test target.", action="run_tests", error="security_violation")
            use_posix_quote = (os.name != "nt") or (getattr(executor, "_sandbox", None).__class__.__name__ == "DockerSandbox")
            safe_target = shlex.quote(target_str) if use_posix_quote else subprocess.list2cmdline([target_str])

        if command:
            test_cmd = f"{command} {safe_target}".strip() if safe_target else command
        else:
            ws = Path(executor.workspace_root)
            if (ws / "pytest.ini").exists() or (ws / "tests").exists() or (ws / "pyproject.toml").exists():
                test_cmd = f"pytest -q {safe_target}".strip()
            elif (ws / "package.json").exists():
                test_cmd = f"npm test -- {safe_target}".strip() if safe_target else "npm test"
            elif (ws / "Cargo.toml").exists():
                test_cmd = f"cargo test {safe_target}".strip()
            elif (ws / "go.mod").exists():
                test_cmd = f"go test {safe_target}".strip() if safe_target else "go test ./..."
            else:
                test_cmd = f"pytest -q {safe_target}".strip()

        res = executor.run_bash(test_cmd)
        return _result(executor, success=res.success, output=res.output, action="run_tests", error=res.error)
    except Exception as exc:
        return _result(executor, success=False, output=f"Error running tests: {exc}", action="run_tests", error=str(exc))


def run_python(executor: "ActionExecutor", code: str, timeout: int | None = 30) -> "ActionResult":
    """Execute a Python snippet with security policy and sandbox enforcement."""
    from src.action_executor import DockerSandbox

    t = timeout or 30
    try:
        if not executor._host_access_allowed:
            sec_warnings = executor._policy.scan_code_security("run_python.py", code)
            if sec_warnings:
                return _result(executor, success=False, output="\n".join(sec_warnings), action="run_python", error="security_violation")
            dangerous_py = _re.search(
                r"\b(?:os\.system|os\.popen|ctypes)\b|open\s*\(\s*['\"](?:/etc/|~[/\\]\.ssh|~[/\\]\.aws|[a-zA-Z]:[/\\]Windows)",
                code,
            )
            if dangerous_py:
                return _result(
                    executor,
                    success=False,
                    output=f"Blocked unsafe primitive '{dangerous_py.group(0)}' in run_python under sandboxed mode.",
                    action="run_python",
                    error="security_violation",
                )

            if DockerSandbox is not None and isinstance(executor._sandbox, DockerSandbox) and executor._sandbox.is_available():
                py_cmd = f"python3 -c {shlex.quote(code)}"
                s_ok, s_out = executor._sandbox.run(py_cmd, timeout=t)
                return _result(executor, success=s_ok, output=s_out.strip(), action="run_python", error=None if s_ok else "sandbox_execution_error")

        proc = subprocess.run(
            [sys.executable, "-c", code],
            cwd=executor.workspace_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=t,
            env=executor._command_policy.get_sanitized_env(),
        )
        output = proc.stdout
        if proc.stderr:
            output = f"{output}\n[stderr]\n{proc.stderr}" if output else proc.stderr
        if not output.strip():
            output = "(script completed with no output)"
        return _result(executor, success=(proc.returncode == 0), output=output.strip(), action="run_python", error=None if proc.returncode == 0 else f"exit_code_{proc.returncode}")
    except subprocess.TimeoutExpired:
        return _result(executor, success=False, output=f"Python execution timed out after {t}s.", action="run_python", error="timeout")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error executing Python code: {exc}", action="run_python", error=str(exc))


def checkpoint_tool(executor: "ActionExecutor", action: str = "create", name: str = "") -> "ActionResult":
    """Create, restore, or list workspace checkpoints."""
    try:
        chk_dir = Path(executor.workspace_root) / ".julius" / "checkpoints"
        chk_dir.mkdir(parents=True, exist_ok=True)

        if action == "create":
            chk_name = name or f"checkpoint_{int(time.time())}"
            target = chk_dir / chk_name
            if target.exists():
                shutil.rmtree(target)
            target.mkdir(parents=True)
            git_res = executor.git_operation("stash create")
            stash_sha = git_res.output.strip() if git_res.success else ""
            meta = {"name": chk_name, "timestamp": time.time(), "stash_sha": stash_sha}
            (target / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
            return _result(executor, success=True, output=f"Created checkpoint '{chk_name}' successfully.", action="checkpoint", data=meta)

        if action == "restore":
            if not name:
                available = sorted(d.name for d in chk_dir.iterdir() if d.is_dir())
                if not available:
                    return _result(executor, success=False, output="No checkpoints available to restore.", action="checkpoint")
                name = available[-1]
            target = chk_dir / name
            if not target.exists():
                return _result(executor, success=False, output=f"Checkpoint '{name}' not found.", action="checkpoint", error="not_found")
            meta_file = target / "meta.json"
            if meta_file.exists():
                meta = json.loads(meta_file.read_text(encoding="utf-8", errors="replace"))
                stash_sha = meta.get("stash_sha")
                if stash_sha:
                    executor.git_operation(f"stash apply {stash_sha}")
            return _result(executor, success=True, output=f"Restored workspace state from checkpoint '{name}'.", action="checkpoint")

        if action == "list":
            available = sorted(d.name for d in chk_dir.iterdir() if d.is_dir())
            if not available:
                return _result(executor, success=True, output="No checkpoints found.", action="checkpoint", data=[])
            lines = ["Available Checkpoints:"] + [f"  • {c}" for c in available]
            return _result(executor, success=True, output="\n".join(lines), action="checkpoint", data=available)

        return _result(executor, success=False, output=f"Unknown checkpoint action '{action}'. Valid actions: create, restore, list.", action="checkpoint", error="invalid_action")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error in checkpoint: {exc}", action="checkpoint", error=str(exc))
