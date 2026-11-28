"""
Persistent stateful terminal shell manager using pseudo-terminals (PTYs).
Keeps a single shell session alive across agent steps to preserve directory,
environment variable, and virtual environment state.
"""

from __future__ import annotations

import codecs
import collections
import json
import logging
import os
import re
import select
import signal
import subprocess
import threading
import time
import uuid
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# Constants for terminal streaming and process detachment
COMMAND_PROGRESS_FLUSH_INTERVAL_MS = 48
MAX_DETACHED_LOG_SIZE = 10 * 1024 * 1024  # 10MB

# Check if pseudo-terminals (PTY) are supported (Unix only)
try:
    import pty
    _PTY_AVAILABLE = True
except ImportError:
    _PTY_AVAILABLE = False


class RollingCollector:
    """
    Rolling output collector capping maximum characters at max_chars (default 5000, max 6000),
    preserving the initial head (startup logs, command banners) and rolling the newest tail
    (test results, assertion errors, stack traces).
    """

    def __init__(self, max_chars: int = 5000) -> None:
        self.max_chars = min(max(100, max_chars), 6000)
        self.head_limit = self.max_chars // 2
        self.tail_limit = self.max_chars - self.head_limit
        self.head: list[str] = []
        self.head_len: int = 0
        self.tail: collections.deque[str] = collections.deque()
        self.tail_len: int = 0
        self.total_chars_seen: int = 0

    def append(self, text: str) -> None:
        if not text:
            return
        self.total_chars_seen += len(text)
        if self.head_len < self.head_limit:
            needed = self.head_limit - self.head_len
            head_piece = text[:needed]
            self.head.append(head_piece)
            self.head_len += len(head_piece)
            remaining = text[needed:]
        else:
            remaining = text

        if remaining:
            self.tail.append(remaining)
            self.tail_len += len(remaining)
            while self.tail and self.tail_len - len(self.tail[0]) >= self.tail_limit:
                popped = self.tail.popleft()
                self.tail_len -= len(popped)
            if self.tail and self.tail_len > self.tail_limit:
                excess = self.tail_len - self.tail_limit
                first = self.tail.popleft()
                self.tail.appendleft(first[excess:])
                self.tail_len -= excess

    def get_output(self) -> str:
        head_str = "".join(self.head)
        tail_str = "".join(self.tail)
        if self.total_chars_seen <= self.max_chars:
            return head_str + tail_str
        omitted = self.total_chars_seen - len(head_str) - len(tail_str)
        marker = f"\n\n... [output truncated: {omitted} characters omitted] ...\n\n"
        total_len = len(head_str) + len(marker) + len(tail_str)
        if total_len > 6000:
            excess = total_len - 6000
            if len(tail_str) > excess:
                tail_str = tail_str[excess:]
        return f"{head_str}{marker}{tail_str}"


class StatefulShell:
    """
    Manages a persistent, stateful terminal process via openpty().
    Allows executing a sequence of commands while preserving state (cd, env, etc.).
    """

    def __init__(self, workspace_root: str, env: dict[str, str] | None = None) -> None:
        self.workspace_root = str(os.path.abspath(workspace_root))
        self.env = env
        self.master_fd = None
        self.process = None
        self._pty_active = False
        self._lock = threading.Lock()  # Finding #14: serialize concurrent command execution
        self.current_command: Optional[str] = None
        self.command_start_time: float = 0.0
        self.partial_output: str = ""
        self.cancel_requested: bool = False
        self.last_command: Optional[str] = None
        self.last_output: str = ""
        self.last_duration: float = 0.0
        self.last_exit_code: Optional[int] = None
        self._detached_processes: dict[str, dict] = {}
        
        self._start_shell()

    def _start_shell(self) -> None:
        """Spawn the background shell process."""
        shell_env = dict(self.env if self.env is not None else os.environ)
        shell_env['TERM'] = 'dumb'
        shell_env['PAGER'] = 'cat'
        shell_env['GIT_PAGER'] = 'cat'
        shell_env['CI'] = '1'
        shell_env['DEBIAN_FRONTEND'] = 'noninteractive'
        shell_env['PYTHONUNBUFFERED'] = '1'
        shell_env['npm_config_yes'] = 'true'
        # Ensure project virtual environment and standard system paths are present in PATH using os.pathsep
        current_path = shell_env.get('PATH', '')
        venv_sub = "Scripts" if os.name == "nt" else "bin"
        venv_bin = os.path.join(self.workspace_root, ".venv", venv_sub)
        path_entries = [os.path.normcase(os.path.normpath(p)) for p in current_path.split(os.pathsep) if p]
        if os.path.isdir(venv_bin) and os.path.normcase(os.path.normpath(venv_bin)) not in path_entries:
            current_path = f"{venv_bin}{os.pathsep}{current_path}" if current_path else venv_bin
        if os.name != "nt":
            for extra_bin in ('/opt/homebrew/bin', '/opt/homebrew/sbin', '/usr/local/bin'):
                if os.path.exists(extra_bin) and extra_bin not in current_path.split(os.pathsep):
                    current_path = f"{extra_bin}{os.pathsep}{current_path}" if current_path else extra_bin
        shell_env['PATH'] = current_path
        if _PTY_AVAILABLE:
            try:
                self.master_fd, slave_fd = pty.openpty()
                # Disable ECHO on slave so input is never reflected back to master
                try:
                    import termios
                    attrs = termios.tcgetattr(slave_fd)
                    attrs[3] = attrs[3] & ~termios.ECHO
                    termios.tcsetattr(slave_fd, termios.TCSANOW, attrs)
                except Exception as te:
                    logger.debug(f"StatefulShell: Could not disable slave ECHO: {te}")

                # Configure slave PTY as controlling terminal session for bash
                def _setup_controlling_pty():
                    try:
                        os.setsid()
                    except Exception:
                        pass
                    try:
                        import fcntl, sys
                        # macOS: 0x20007461 (TIOCSCTTY), Linux: 0x540E (TIOCSCTTY)
                        cmd = 0x20007461 if sys.platform == "darwin" else 0x540E
                        try:
                            fcntl.ioctl(slave_fd, cmd, 0)
                        except Exception:
                            fcntl.ioctl(0, cmd, 0)
                    except Exception:
                        pass

                # Run bash in non-profile, non-rc mode to be clean and fast
                self.process = subprocess.Popen(
                    ['/bin/bash', '--noprofile', '--norc'],
                    stdin=slave_fd,
                    stdout=slave_fd,
                    stderr=slave_fd,
                    cwd=self.workspace_root,
                    close_fds=True,
                    env=shell_env,
                    preexec_fn=_setup_controlling_pty if os.name == 'posix' else None,
                )
                os.close(slave_fd)

                try:
                    os.set_blocking(self.master_fd, False)
                except Exception as be:
                    logger.debug(f"StatefulShell: Could not set non-blocking on master_fd: {be}")

                self._pty_active = True

                # Initialize shell environment: set +H to disable history expansion, PS1='' to avoid prompt clutter
                self._write_init_sequence()
                # Consume initial bash startup text (welcome banners, default shell warnings)
                self._read_raw_output(timeout=0.3)
                logger.info("StatefulShell: Persistent PTY bash shell successfully started.")
                return
            except Exception as e:
                logger.warning(f"StatefulShell: Failed to initialize PTY shell: {e}. Falling back to stateless execution.")

        # If PTY is not available or failed to start, we flag it so we can fall back
        self._pty_active = False
        logger.info("StatefulShell: Running in stateless mode (PTY not available or failed).")

    def _write_init_sequence(self) -> None:
        """Initialize bash with clean environment settings (disable history expansion, clear PS1 & PS2 prompts)."""
        if self.master_fd is not None:
            try:
                os.write(self.master_fd, b"set +H; PS1=''; PS2=''\n")
            except Exception:
                pass

    def execute_command(self, command: str, timeout: int = 60) -> tuple[bool, str]:
        """
        Execute a shell command in the stateful shell and return (success, output).
        
        If PTY is inactive, falls back to stateless subprocess execution.
        Thread-safe: concurrent callers are serialized.
        """
        with self._lock:  # Finding #14: prevent interleaved PTY I/O
            # For multiline scripts, heredocs, or large payloads, dispatch via sourced temporary
            # script to avoid BSD TTYHOG/MAX_CANON buffer drops and ensure 100% input fidelity.
            trimmed = command.strip()
            if self._pty_active and ('\n' in trimmed or '<<' in trimmed or len(command) > 512):
                return self._execute_script_wrapped_locked(command, timeout)
            return self._execute_command_locked(command, timeout)

    def _execute_script_wrapped_locked(self, script_content: str, timeout: int) -> tuple[bool, str]:
        """Execute multiline or heredoc script by writing to a temporary file and sourcing it."""
        tmp_dir = os.path.join(self.workspace_root, ".julius")
        os.makedirs(tmp_dir, exist_ok=True)
        tmp_file = os.path.join(tmp_dir, f"_cmd_{os.getpid()}_{int(time.time() * 1000)}.sh")
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                f.write(script_content + "\n")

            # Source script so directory changes and environment variables persist
            wrapper_cmd = f'. "{tmp_file}"'
            success, output = self._execute_command_locked(wrapper_cmd, timeout)
            # Remove wrapper reference from output if present
            if wrapper_cmd in output:
                output = output.replace(wrapper_cmd, "").strip()
            return success, output
        finally:
            try:
                if os.path.exists(tmp_file):
                    os.remove(tmp_file)
            except Exception:
                pass

    def _sanitize_and_close_command(self, command: str) -> str:
        """
        Ensure the command does not leave unclosed here-documents, unclosed quotes,
        or unbalanced syntax that would cause bash to hang waiting on stdin/secondary prompt.
        """
        clean_cmd = command.rstrip()

        # 1. Detect unclosed here-documents: << 'EOF', << "EOF", << EOF, << 'PYEOF'
        here_matches = list(re.finditer(r'<<-?\s*[\'"]?([A-Za-z0-9_]+)[\'"]?', clean_cmd))
        for m in here_matches:
            delimiter = m.group(1)
            # Check if delimiter appears as a standalone line after the << declaration
            post_match = clean_cmd[m.end():]
            lines_after = [l.strip() for l in post_match.splitlines()]
            if delimiter not in lines_after:
                logger.warning(f"StatefulShell: Auto-closing unclosed here-doc delimiter '{delimiter}' to prevent PTY hang")
                clean_cmd += f"\n{delimiter}\n"

        # 2. Check for unbalanced single quotes
        single_quotes = len(re.findall(r"(?<!\\)'", clean_cmd))
        if single_quotes % 2 != 0:
            logger.warning("StatefulShell: Auto-closing unclosed single quote to prevent PTY hang")
            clean_cmd += "'\n"

        # 3. Check for unbalanced double quotes
        double_quotes = len(re.findall(r'(?<!\\)"', clean_cmd))
        if double_quotes % 2 != 0:
            logger.warning("StatefulShell: Auto-closing unclosed double quote to prevent PTY hang")
            clean_cmd += '"\n'

        return clean_cmd

    def _execute_command_locked(self, command: str, timeout: int) -> tuple[bool, str]:
        """Internal: execute a command while holding the lock."""
        if not self._pty_active:
            return self._execute_stateless(command, timeout)

        sentinel = "JULIUS_DONE"
        clean_cmd = self._sanitize_and_close_command(command.rstrip())
        full_cmd = f"{clean_cmd}\necho {sentinel}_$?_\n"
        payload = full_cmd.encode('utf-8')

        output = ""
        start_time = time.time()
        exit_code = None
        self.current_command = command
        self.command_start_time = start_time
        self.partial_output = ""
        self.cancel_requested = False

        offset = 0
        total_bytes = len(payload)

        # ── Phase 1: Non-blocking interleaved write and read ──────────────────
        # Write payload in chunks while simultaneously draining readable bytes
        # from master_fd so kernel PTY buffers NEVER saturate or deadlock.
        while offset < total_bytes and (time.time() - start_time < timeout):
            if self.cancel_requested:
                break

            r, w, _ = select.select([self.master_fd], [self.master_fd], [], 0.05)

            # Drain any pending output first
            if self.master_fd in r:
                try:
                    chunk = os.read(self.master_fd, 4096).decode('utf-8', errors='ignore')
                    if chunk:
                        output += chunk
                        self.partial_output = output
                        match = re.search(r'JULIUS_DONE_(\d+)_', output)
                        if match:
                            exit_code = int(match.group(1))
                            break
                except (OSError, BlockingIOError):
                    pass

            # Write next chunk if space available
            if self.master_fd in w and offset < total_bytes:
                try:
                    chunk_to_write = payload[offset:offset + 1024]
                    written = os.write(self.master_fd, chunk_to_write)
                    offset += written
                except (BlockingIOError, OSError) as e:
                    # Write failed (e.g. process died)
                    if isinstance(e, OSError) and e.errno not in (11, 35):  # EAGAIN / EWOULDBLOCK
                        logger.error(f"StatefulShell: PTY write error: {e}")
                        break

        # Handle cancellation or timeout during write phase
        if self.cancel_requested:
            self.cancel_requested = False
            try:
                os.write(self.master_fd, b"\x03\x03")
            except OSError:
                pass
            self._recover_after_cancellation()
            self.current_command = None
            return False, f"[Command cancelled by user after {time.time() - start_time:.1f}s]\n{self._clean_output(output, command)}"

        if offset < total_bytes and (time.time() - start_time >= timeout):
            logger.warning(f"StatefulShell: Timed out during write after {timeout}s: {command[:60]}")
            try:
                os.write(self.master_fd, b"\x03\x03")
            except OSError:
                pass
            self.current_command = None
            return False, f"Command timed out after {timeout}s during dispatch: {command[:60]}"

        # ── Phase 2: Read output until sentinel or timeout ────────────────────
        while exit_code is None and (time.time() - start_time < timeout):
            if self.cancel_requested:
                self.cancel_requested = False
                try:
                    os.write(self.master_fd, b"\x03\x03")
                except OSError:
                    pass
                self._recover_after_cancellation()
                self.current_command = None
                return False, f"[Command cancelled by user after {time.time() - start_time:.1f}s]\n{self._clean_output(output, command)}"

            r, _, _ = select.select([self.master_fd], [], [], 0.05)
            if self.master_fd in r:
                try:
                    chunk = os.read(self.master_fd, 4096).decode('utf-8', errors='ignore')
                    if chunk:
                        output += chunk
                        self.partial_output = output

                        match = re.search(r'JULIUS_DONE_(\d+)_', output)
                        if match:
                            exit_code = int(match.group(1))
                            break
                    else:
                        break
                except (BlockingIOError, InterruptedError):
                    pass
                except OSError as e:
                    if getattr(e, "errno", None) in (11, 35, 4):  # EAGAIN, EWOULDBLOCK, EINTR
                        pass
                    else:
                        break

        self.current_command = None

        if exit_code is None:
            # Command timed out
            logger.warning(f"StatefulShell: Command timed out after {timeout}s: {command}")
            # Send Ctrl+C twice to break loops or hanging commands
            try:
                os.write(self.master_fd, b"\x03")
                time.sleep(0.1)
                os.write(self.master_fd, b"\x03")
            except OSError:
                pass
            # Read any trailing output produced before timeout
            trailing = ""
            try:
                r, _, _ = select.select([self.master_fd], [], [], 0.2)
                if self.master_fd in r:
                    trailing = os.read(self.master_fd, 4096).decode('utf-8', errors='ignore')
            except OSError:
                pass
            total_out = self._clean_output(output + trailing, command)
            preview = f"\nOutput before timeout:\n{total_out}" if total_out else ""
            # Recycle and restart the background shell so future commands are not blocked
            self.restart()
            return False, f"Command timed out after {timeout}s and was terminated: {command}{preview}"

        cleaned_output = self._clean_output(output, command)
        success = (exit_code == 0)

        if not success:
            cleaned_output = f"[exit code {exit_code}]\n{cleaned_output}"

        self.last_command = command
        self.last_output = cleaned_output
        self.last_duration = max(0.1, time.time() - start_time)
        self.last_exit_code = exit_code

        return success, cleaned_output

    def cancel_current_command(self) -> bool:
        """Cancel currently executing command in shell."""
        if not self.current_command and not self.cancel_requested:
            return False
        self.cancel_requested = True
        if self._pty_active and self.master_fd:
            try:
                os.write(self.master_fd, b"\x03\x03")
                return True
            except OSError:
                pass
        return bool(self.current_command or self.cancel_requested)

    def _recover_after_cancellation(self) -> None:
        """
        Ensure the shell returns to idle prompt after sending SIGINT (\\x03\\x03).
        If the shell does not return to idle within grace period, call self.restart()
        as a clean fallback to prevent orphaned processes from blocking subsequent commands.
        """
        if not self._pty_active or self.master_fd is None:
            return

        if self.process is not None and self.process.poll() is not None:
            logger.info("StatefulShell: Process exited during cancellation; restarting shell.")
            self.restart()
            return

        # Give foreground process group a moment to handle SIGINT
        time.sleep(0.02)

        # Probe if bash returned to idle prompt
        probe_id = f"__JULIUS_IDLE_{uuid.uuid4().hex[:8]}__"
        probe_cmd = f"echo {probe_id}\n".encode('utf-8')
        try:
            os.write(self.master_fd, probe_cmd)
        except OSError:
            self.restart()
            return

        deadline = time.time() + 0.15
        idle_confirmed = False
        buf = b""
        while time.time() < deadline:
            r, _, _ = select.select([self.master_fd], [], [], 0.02)
            if self.master_fd in r:
                try:
                    chunk = os.read(self.master_fd, 1024)
                    if not chunk:
                        break
                    buf += chunk
                    if probe_id.encode('utf-8') in buf:
                        idle_confirmed = True
                        break
                except (OSError, BlockingIOError):
                    break

        if not idle_confirmed:
            logger.warning("StatefulShell: Shell did not return to idle after cancel; restarting shell.")
            self.restart()
        else:
            # Drain any residual bytes (e.g. trailing newline) from probe
            try:
                time.sleep(0.01)
                while True:
                    chunk = os.read(self.master_fd, 1024)
                    if not chunk:
                        break
            except (OSError, BlockingIOError):
                pass

    def _read_raw_output(self, timeout: float) -> str:
        """Helper to read any pending bytes from master fd."""
        buffer = b""
        start = time.time()
        while time.time() - start < timeout:
            r, _, _ = select.select([self.master_fd], [], [], 0.02)
            if self.master_fd in r:
                try:
                    chunk = os.read(self.master_fd, 4096)
                    if not chunk:
                        break
                    buffer += chunk
                except OSError:
                    break
        return buffer.decode('utf-8', errors='ignore')

    def _clean_output(self, full_output: str, cmd_str: str) -> str:
        """Cleans terminal echo, sentinel outputs, and shell prompts from output."""
        # Standardise line endings
        full_output = full_output.replace('\r\n', '\n').replace('\r', '\n')
        lines = full_output.split('\n')

        cleaned_lines = []
        for line in lines:
            if "JULIUS_DONE_" in line:
                continue
            # Strip secondary multiline bash prompts like "> > > " if present
            cleaned_line = re.sub(r'^(?:>\s*)+', '', line)
            cleaned_lines.append(cleaned_line)

        # Strip command echo line if it exists at the top
        if len(cleaned_lines) > 0:
            first_line = cleaned_lines[0]
            # Match if line contains the command or is prompt + command
            if cmd_str in first_line or first_line.endswith(cmd_str) or cmd_str.split(';')[0] in first_line:
                cleaned_lines = cleaned_lines[1:]

        result = "\n".join(cleaned_lines)

        # Clean trailing prompts like "bash-3.2$ " or "bash-3.2# "
        result = re.sub(r'bash-\d+\.\d+[\$\#]\s*$', '', result)
        return result.strip()

    def _execute_stateless(self, command: str, timeout: int) -> tuple[bool, str]:
        """Stateless command execution fallback using subprocess."""
        shell_env = dict(self.env if self.env is not None else os.environ)
        shell_env['TERM'] = 'dumb'
        shell_env['PAGER'] = 'cat'
        try:
            result = subprocess.run(
                command,
                shell=True,
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=timeout,
                cwd=self.workspace_root,
                env=shell_env,
            )
            parts = []
            if result.stdout:
                parts.append(result.stdout)
            if result.stderr:
                parts.append(f'[STDERR]\n{result.stderr}')
            output = '\n'.join(parts) if parts else '(no output)'
            if result.returncode != 0:
                output = f'[exit code {result.returncode}]\n{output}'
            self.last_command = command
            self.last_output = output
            self.last_duration = 0.5
            self.last_exit_code = result.returncode
            return (result.returncode == 0), output
        except Exception as e:
            return False, f"Stateless execution error: {e}"

    def close(self) -> None:
        """Terminate the shell process and close descriptors."""
        for entry in list(self._detached_processes.values()):
            if entry.get("log_file") and not entry["log_file"].closed:
                try:
                    entry["log_file"].close()
                except Exception:
                    pass
        if self.process:
            try:
                if os.name == 'posix':
                    try:
                        os.killpg(os.getpgid(self.process.pid), signal.SIGTERM)
                    except Exception:
                        pass
                self.process.terminate()
                self.process.wait(timeout=0.2)
            except Exception:
                try:
                    if os.name == 'posix':
                        try:
                            os.killpg(os.getpgid(self.process.pid), signal.SIGKILL)
                        except Exception:
                            pass
                    self.process.kill()
                    self.process.wait(timeout=0.2)
                except Exception:
                    pass
        if self.master_fd is not None:
            try:
                os.close(self.master_fd)
            except OSError:
                pass
            self.master_fd = None
        self._pty_active = False

    def restart(self) -> None:
        """Safely close and restart the background shell process after timeouts or corruption."""
        try:
            self.close()
        except Exception:
            pass
        try:
            self._start_shell()
            logger.info("StatefulShell: Background shell successfully recycled and restarted.")
        except Exception as e:
            logger.error(f"StatefulShell: Failed to restart shell: {e}")

    # ── Terminal Streaming Execution ──────────────────────────────────────────

    def execute_command_streaming(
        self,
        command: str,
        on_chunk: Optional[Callable[[str], None]] = None,
        timeout: float = 60,
        max_chars: int = 5000,
    ) -> tuple[bool, str]:
        """
        Execute command with 48ms chunked streaming, UTF-8 boundary preservation,
        and rolling head/tail collector.
        Returns (success: bool, output: str).
        """
        with self._lock:
            trimmed = command.strip()
            if self._pty_active and ('\n' in trimmed or '<<' in trimmed or len(command) > 512):
                return self._execute_script_wrapped_streaming_locked(command, on_chunk, timeout, max_chars)
            return self._execute_command_streaming_locked(command, on_chunk, timeout, max_chars)

    def _execute_script_wrapped_streaming_locked(
        self,
        script_content: str,
        on_chunk: Optional[Callable[[str], None]],
        timeout: float,
        max_chars: int,
    ) -> tuple[bool, str]:
        tmp_dir = os.path.join(self.workspace_root, ".julius")
        os.makedirs(tmp_dir, exist_ok=True)
        tmp_file = os.path.join(tmp_dir, f"_cmd_{os.getpid()}_{int(time.time() * 1000)}.sh")
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                f.write(script_content + "\n")
            wrapper_cmd = f'. "{tmp_file}"'
            success, output = self._execute_command_streaming_locked(wrapper_cmd, on_chunk, timeout, max_chars)
            if wrapper_cmd in output:
                output = output.replace(wrapper_cmd, "").strip()
            return success, output
        finally:
            try:
                if os.path.exists(tmp_file):
                    os.remove(tmp_file)
            except Exception:
                pass

    def _execute_command_streaming_locked(
        self,
        command: str,
        on_chunk: Optional[Callable[[str], None]],
        timeout: float,
        max_chars: int,
    ) -> tuple[bool, str]:
        if not self._pty_active:
            return self._execute_stateless_streaming(command, on_chunk, timeout, max_chars)

        sentinel = "JULIUS_DONE"
        clean_cmd = self._sanitize_and_close_command(command.rstrip())
        full_cmd = f"{clean_cmd}\necho {sentinel}_$?_\n"
        payload = full_cmd.encode('utf-8')

        start_time = time.time()
        exit_code: Optional[int] = None
        self.current_command = command
        self.command_start_time = start_time
        self.partial_output = ""
        self.cancel_requested = False

        decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        collector = RollingCollector(max_chars=max_chars)
        flush_interval = COMMAND_PROGRESS_FLUSH_INTERVAL_MS / 1000.0  # 0.048s
        last_flush_time = time.time()
        emit_buffer: list[str] = []
        accumulated_raw = ""
        processed_index = 0

        def _flush_emitter(force: bool = False):
            nonlocal last_flush_time
            now = time.time()
            if emit_buffer and (force or (now - last_flush_time >= flush_interval)):
                chunk_str = "".join(emit_buffer)
                emit_buffer.clear()
                last_flush_time = now
                if on_chunk and chunk_str:
                    try:
                        on_chunk(chunk_str)
                    except Exception as ce:
                        logger.debug(f"StatefulShell: on_chunk error: {ce}")

        offset = 0
        total_bytes = len(payload)

        # ── Phase 1: Non-blocking interleaved write and read ──────────────────
        while offset < total_bytes and (time.time() - start_time < timeout):
            if self.cancel_requested:
                break

            r, w, _ = select.select([self.master_fd], [self.master_fd], [], 0.02)

            if self.master_fd in r:
                try:
                    raw_bytes = os.read(self.master_fd, 4096)
                    if raw_bytes:
                        chunk_text = decoder.decode(raw_bytes)
                        accumulated_raw += chunk_text
                        match = re.search(r'JULIUS_DONE_(\d+)_', accumulated_raw)
                        if match:
                            exit_code = int(match.group(1))
                            before_sentinel = accumulated_raw[:match.start()]
                            new_text = before_sentinel[processed_index:]
                            if new_text:
                                collector.append(new_text)
                                emit_buffer.append(new_text)
                            _flush_emitter(force=True)
                            break
                        else:
                            sentinel_prefix_len = 0
                            for i in range(len("JULIUS_DONE"), 0, -1):
                                if accumulated_raw.endswith("JULIUS_DONE"[:i]):
                                    sentinel_prefix_len = i
                                    break
                            safe_end = len(accumulated_raw) - sentinel_prefix_len
                            if safe_end > processed_index:
                                new_text = accumulated_raw[processed_index:safe_end]
                                processed_index = safe_end
                                if new_text:
                                    collector.append(new_text)
                                    emit_buffer.append(new_text)
                                _flush_emitter(force=False)
                except (OSError, BlockingIOError):
                    pass

            _flush_emitter(force=False)

            if self.master_fd in w and offset < total_bytes:
                try:
                    chunk_to_write = payload[offset:offset + 1024]
                    written = os.write(self.master_fd, chunk_to_write)
                    offset += written
                except (BlockingIOError, OSError) as e:
                    if isinstance(e, OSError) and e.errno not in (11, 35):
                        logger.error(f"StatefulShell: PTY write error: {e}")
                        break

        # Handle cancellation or timeout during write phase
        if self.cancel_requested:
            self.cancel_requested = False
            _flush_emitter(force=True)
            try:
                os.write(self.master_fd, b"\x03\x03")
            except OSError:
                pass
            self._recover_after_cancellation()
            self.current_command = None
            out = self._clean_output(collector.get_output(), command)
            return False, f"[Command cancelled by user after {time.time() - start_time:.1f}s]\n{out}"

        if offset < total_bytes and (time.time() - start_time >= timeout):
            logger.warning(f"StatefulShell: Timed out during write after {timeout}s: {command[:60]}")
            try:
                os.write(self.master_fd, b"\x03\x03")
            except OSError:
                pass
            _flush_emitter(force=True)
            self.current_command = None
            return False, f"Command timed out after {timeout}s during dispatch: {command[:60]}"

        # ── Phase 2: Read output until sentinel or timeout ────────────────────
        while exit_code is None and (time.time() - start_time < timeout):
            if self.cancel_requested:
                self.cancel_requested = False
                _flush_emitter(force=True)
                try:
                    os.write(self.master_fd, b"\x03\x03")
                except OSError:
                    pass
                self._recover_after_cancellation()
                self.current_command = None
                out = self._clean_output(collector.get_output(), command)
                return False, f"[Command cancelled by user after {time.time() - start_time:.1f}s]\n{out}"

            r, _, _ = select.select([self.master_fd], [], [], 0.02)
            if self.master_fd in r:
                try:
                    raw_bytes = os.read(self.master_fd, 4096)
                    if raw_bytes:
                        chunk_text = decoder.decode(raw_bytes)
                        accumulated_raw += chunk_text
                        match = re.search(r'JULIUS_DONE_(\d+)_', accumulated_raw)
                        if match:
                            exit_code = int(match.group(1))
                            before_sentinel = accumulated_raw[:match.start()]
                            new_text = before_sentinel[processed_index:]
                            if new_text:
                                collector.append(new_text)
                                emit_buffer.append(new_text)
                            _flush_emitter(force=True)
                            break
                        else:
                            sentinel_prefix_len = 0
                            for i in range(len("JULIUS_DONE"), 0, -1):
                                if accumulated_raw.endswith("JULIUS_DONE"[:i]):
                                    sentinel_prefix_len = i
                                    break
                            safe_end = len(accumulated_raw) - sentinel_prefix_len
                            if safe_end > processed_index:
                                new_text = accumulated_raw[processed_index:safe_end]
                                processed_index = safe_end
                                if new_text:
                                    collector.append(new_text)
                                    emit_buffer.append(new_text)
                                _flush_emitter(force=False)
                    else:
                        break
                except (BlockingIOError, InterruptedError):
                    pass
                except OSError as e:
                    if getattr(e, "errno", None) in (11, 35, 4):
                        pass
                    else:
                        break

            _flush_emitter(force=False)

        trailing_text = decoder.decode(b"", final=True)
        if trailing_text:
            accumulated_raw += trailing_text
            match = re.search(r'JULIUS_DONE_(\d+)_', accumulated_raw)
            if match and exit_code is None:
                exit_code = int(match.group(1))
                before_sentinel = accumulated_raw[:match.start()]
                new_text = before_sentinel[processed_index:]
                if new_text:
                    collector.append(new_text)
                    emit_buffer.append(new_text)
            elif not match:
                new_text = accumulated_raw[processed_index:]
                if new_text:
                    collector.append(new_text)
                    emit_buffer.append(new_text)
        _flush_emitter(force=True)

        self.current_command = None

        if exit_code is None:
            logger.warning(f"StatefulShell: Command timed out after {timeout}s: {command}")
            try:
                os.write(self.master_fd, b"\x03")
                time.sleep(0.1)
                os.write(self.master_fd, b"\x03")
            except OSError:
                pass
            self.restart()
            cleaned_total = self._clean_output(collector.get_output(), command)
            preview = f"\nOutput before timeout:\n{cleaned_total}" if cleaned_total else ""
            return False, f"Command timed out after {timeout}s and was terminated: {command}{preview}"

        raw_collector_output = collector.get_output()
        cleaned_output = self._clean_output(raw_collector_output, command)
        success = (exit_code == 0)

        if not success:
            cleaned_output = f"[exit code {exit_code}]\n{cleaned_output}"

        self.last_command = command
        self.last_output = cleaned_output
        self.last_duration = max(0.01, time.time() - start_time)
        self.last_exit_code = exit_code

        return success, cleaned_output

    def _execute_stateless_streaming(
        self,
        command: str,
        on_chunk: Optional[Callable[[str], None]],
        timeout: float,
        max_chars: int,
    ) -> tuple[bool, str]:
        shell_env = dict(self.env if self.env is not None else os.environ)
        shell_env['TERM'] = 'dumb'
        shell_env['PYTHONUNBUFFERED'] = '1'
        shell_env['PAGER'] = 'cat'
        collector = RollingCollector(max_chars=max_chars)
        decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        flush_interval = COMMAND_PROGRESS_FLUSH_INTERVAL_MS / 1000.0
        last_flush_time = time.time()
        emit_buffer: list[str] = []

        def _flush_emitter(force: bool = False):
            nonlocal last_flush_time
            now = time.time()
            if emit_buffer and (force or (now - last_flush_time >= flush_interval)):
                chunk_str = "".join(emit_buffer)
                emit_buffer.clear()
                last_flush_time = now
                if on_chunk and chunk_str:
                    try:
                        on_chunk(chunk_str)
                    except Exception:
                        pass

        import queue as _queue

        start_time = time.time()
        self.current_command = command
        self.command_start_time = start_time
        self.cancel_requested = False
        try:
            proc_kwargs: dict = {
                "shell": True,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT,
                "stdin": subprocess.DEVNULL,
                "cwd": self.workspace_root,
                "env": shell_env,
            }
            if os.name == 'posix':
                proc_kwargs["preexec_fn"] = os.setsid
            else:
                proc_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            proc = subprocess.Popen(command, **proc_kwargs)
        except Exception as e:
            self.current_command = None
            return False, f"Stateless execution error: {e}"

        # Cross-platform non-blocking pipe reader using a daemon thread + queue
        # (avoids select.select() on Windows pipes, which raises WinError 10038).
        chunk_queue: _queue.Queue[Optional[bytes]] = _queue.Queue()

        def _pump_stdout() -> None:
            try:
                while proc.stdout is not None:
                    data = os.read(proc.stdout.fileno(), 4096)
                    if not data:
                        break
                    chunk_queue.put(data)
            except Exception:
                pass
            finally:
                chunk_queue.put(None)

        reader_thread = threading.Thread(target=_pump_stdout, name="shell-stream-reader", daemon=True)
        reader_thread.start()

        stream_eof = False
        while (not stream_eof or proc.poll() is None) and (time.time() - start_time < timeout):
            if self.cancel_requested:
                self.cancel_requested = False
                self.current_command = None
                try:
                    if os.name == 'posix':
                        os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
                    else:
                        proc.terminate()
                    proc.wait(timeout=0.2)
                except Exception:
                    try:
                        if os.name == 'posix':
                            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                        else:
                            proc.kill()
                    except Exception:
                        pass
                _flush_emitter(force=True)
                return False, f"[Command cancelled by user after {time.time() - start_time:.1f}s]\n{collector.get_output()}"

            try:
                raw_bytes = chunk_queue.get(timeout=0.02)
                if raw_bytes is None:
                    stream_eof = True
                elif raw_bytes:
                    chunk_text = decoder.decode(raw_bytes)
                    if chunk_text:
                        collector.append(chunk_text)
                        emit_buffer.append(chunk_text)
            except _queue.Empty:
                pass
            _flush_emitter(force=False)

        # Drain any remaining queued bytes after reader sees EOF
        while True:
            try:
                raw_bytes = chunk_queue.get_nowait()
                if raw_bytes:
                    chunk_text = decoder.decode(raw_bytes)
                    if chunk_text:
                        collector.append(chunk_text)
                        emit_buffer.append(chunk_text)
            except _queue.Empty:
                break
        trailing = decoder.decode(b"", final=True)
        if trailing:
            collector.append(trailing)
            emit_buffer.append(trailing)
        _flush_emitter(force=True)

        self.current_command = None

        if proc.poll() is None:
            try:
                if os.name == 'posix':
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                else:
                    subprocess.run(
                        ["taskkill", "/pid", str(proc.pid), "/T", "/F"],
                        capture_output=True,
                        timeout=3,
                    )
                    proc.kill()
            except Exception:
                pass
            return False, f"Command timed out after {timeout}s"

        exit_code = proc.returncode
        success = (exit_code == 0)
        output = collector.get_output()
        if not success:
            output = f"[exit code {exit_code}]\n{output}"
        return success, output

    # ── Background Process Detachment ─────────────────────────────────────────

    def execute_detached(self, command: str) -> dict:
        """
        Launches a detached background process, freeing the shell immediately.
        Returns {"execution_id": str, "status": "running", "pid": int}.
        """
        execution_id = f"exec_{uuid.uuid4().hex[:12]}"
        log_dir = os.path.join(self.workspace_root, ".julius", "logs")
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, f"detached_{execution_id}.log")
        meta_path = os.path.join(log_dir, f"detached_{execution_id}.json")

        shell_env = dict(self.env if self.env is not None else os.environ)
        shell_env['TERM'] = 'dumb'
        shell_env['PYTHONUNBUFFERED'] = '1'
        shell_env['CI'] = '1'
        current_path = shell_env.get('PATH', '')
        venv_sub = "Scripts" if os.name == "nt" else "bin"
        venv_bin = os.path.join(self.workspace_root, ".venv", venv_sub)
        path_entries = [os.path.normcase(os.path.normpath(p)) for p in current_path.split(os.pathsep) if p]
        if os.path.isdir(venv_bin) and os.path.normcase(os.path.normpath(venv_bin)) not in path_entries:
            current_path = f"{venv_bin}{os.pathsep}{current_path}" if current_path else venv_bin
        if os.name != "nt":
            for extra_bin in ('/opt/homebrew/bin', '/opt/homebrew/sbin', '/usr/local/bin'):
                if os.path.exists(extra_bin) and extra_bin not in current_path.split(os.pathsep):
                    current_path = f"{extra_bin}{os.pathsep}{current_path}" if current_path else extra_bin
        shell_env['PATH'] = current_path

        log_file = open(log_path, "wb")
        try:
            popen_kwargs: dict = {
                "shell": True,
                "stdout": log_file,
                "stderr": subprocess.STDOUT,
                "stdin": subprocess.DEVNULL,
                "cwd": self.workspace_root,
                "env": shell_env,
            }
            if os.name == "nt":
                popen_kwargs["creationflags"] = (
                    getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                    | getattr(subprocess, "DETACHED_PROCESS", 0)
                    | getattr(subprocess, "CREATE_NO_WINDOW", 0)
                )
            else:
                popen_kwargs["start_new_session"] = True
            proc = subprocess.Popen(command, **popen_kwargs)
        except Exception as e:
            log_file.close()
            logger.error(f"StatefulShell: Failed to execute detached command: {e}")
            raise

        start_time_ms = int(time.time() * 1000)
        start_token = f"{proc.pid}_{start_time_ms}_{uuid.uuid4().hex[:6]}"

        meta = {
            "execution_id": execution_id,
            "command": command,
            "pid": proc.pid,
            "status": "running",
            "start_token": start_token,
            "created_at_ms": start_time_ms,
            "log_path": log_path,
            "exit_code": None,
        }

        self._persist_meta(meta_path, meta)

        self._detached_processes[execution_id] = {
            "proc": proc,
            "log_file": log_file,
            "meta": meta,
            "meta_path": meta_path,
        }

        return {
            "execution_id": execution_id,
            "status": "running",
            "pid": proc.pid,
        }

    def get_detached_status(self, execution_id: str) -> dict:
        """
        Checks process vitality via PID and start-token.
        Returns {"status": "running" | "terminated" | "completed", "pid": int, "exit_code": int | None}.
        """
        entry = self._detached_processes.get(execution_id)
        meta = None
        log_dir = os.path.join(self.workspace_root, ".julius", "logs")
        meta_path = os.path.join(log_dir, f"detached_{execution_id}.json")

        if entry:
            meta = entry.get("meta")
        elif os.path.exists(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
            except Exception:
                pass

        if not meta:
            return {"status": "terminated", "pid": None, "exit_code": None}

        pid = meta.get("pid")
        current_status = meta.get("status", "running")

        if current_status in ("terminated", "completed"):
            return {
                "status": current_status,
                "pid": pid,
                "exit_code": meta.get("exit_code"),
            }

        # Check in-memory proc
        proc = entry.get("proc") if entry else None
        if proc:
            poll_code = proc.poll()
            if poll_code is not None:
                new_status = "completed"
                meta["status"] = new_status
                meta["exit_code"] = poll_code
                self._persist_meta(meta_path, meta)
                if entry and entry.get("log_file") and not entry["log_file"].closed:
                    try:
                        entry["log_file"].close()
                    except Exception:
                        pass
                return {
                    "status": new_status,
                    "pid": pid,
                    "exit_code": poll_code,
                }

        # Check OS vitality without calling os.kill(pid, 0) on Windows (which terminates the target in CPython!)
        if pid:
            alive = False
            if os.name == "nt":
                try:
                    import ctypes
                    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
                    STILL_ACTIVE = 259
                    handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
                    if handle:
                        try:
                            exit_code_win = ctypes.c_ulong()
                            if ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code_win)):
                                alive = (exit_code_win.value == STILL_ACTIVE)
                        finally:
                            ctypes.windll.kernel32.CloseHandle(handle)
                except Exception:
                    alive = False
            else:
                try:
                    os.kill(pid, 0)
                    alive = True
                except OSError:
                    alive = False

            if alive:
                return {
                    "status": "running",
                    "pid": pid,
                    "exit_code": None,
                }
            meta["status"] = "completed"
            meta["exit_code"] = 0
            self._persist_meta(meta_path, meta)
            if entry and entry.get("log_file") and not entry["log_file"].closed:
                try:
                    entry["log_file"].close()
                except Exception:
                    pass
            return {
                "status": "completed",
                "pid": pid,
                "exit_code": 0,
            }

        return {"status": "terminated", "pid": pid, "exit_code": None}

    def read_detached_output(self, execution_id: str, tail_lines: int = 50) -> str:
        """
        Reads and returns the trailing N lines from the background process log.
        """
        entry = self._detached_processes.get(execution_id)
        if entry and entry.get("log_file") and not entry["log_file"].closed:
            try:
                entry["log_file"].flush()
            except Exception:
                pass

        log_path = None
        if entry and "meta" in entry:
            log_path = entry["meta"].get("log_path")
        if not log_path:
            log_dir = os.path.join(self.workspace_root, ".julius", "logs")
            log_path = os.path.join(log_dir, f"detached_{execution_id}.log")

        if not os.path.exists(log_path):
            return ""

        # Enforce 10MB cap
        try:
            size = os.path.getsize(log_path)
            if size > MAX_DETACHED_LOG_SIZE:
                with open(log_path, "rb") as f:
                    f.seek(size - (5 * 1024 * 1024))
                    tail_bytes = f.read()
                with open(log_path, "wb") as f:
                    f.write(tail_bytes)
        except Exception as e:
            logger.debug(f"StatefulShell: Error capping log size: {e}")

        try:
            with open(log_path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
            if tail_lines > 0:
                selected_lines = lines[-tail_lines:]
            else:
                selected_lines = lines
            return "".join(selected_lines)
        except Exception as e:
            logger.warning(f"StatefulShell: Failed to read detached output for {execution_id}: {e}")
            return ""

    def terminate_detached(self, execution_id: str) -> bool:
        """
        Cleanly terminates the background process (SIGTERM with fallback to SIGKILL)
        and closes file handles.
        """
        entry = self._detached_processes.get(execution_id)
        meta = None
        log_dir = os.path.join(self.workspace_root, ".julius", "logs")
        meta_path = os.path.join(log_dir, f"detached_{execution_id}.json")

        if entry:
            meta = entry.get("meta")
        elif os.path.exists(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
            except Exception:
                pass

        if not meta:
            return False

        pid = meta.get("pid")
        proc = entry.get("proc") if entry else None

        if entry and entry.get("log_file") and not entry["log_file"].closed:
            try:
                entry["log_file"].flush()
                entry["log_file"].close()
            except Exception:
                pass

        if pid:
            if os.name == "nt":
                try:
                    if proc and proc.poll() is None:
                        proc.terminate()
                        proc.wait(timeout=0.5)
                except Exception:
                    pass
                try:
                    subprocess.run(
                        ["taskkill", "/pid", str(pid), "/T", "/F"],
                        capture_output=True,
                        timeout=3,
                    )
                except Exception:
                    pass
                if proc:
                    try:
                        proc.kill()
                        proc.wait(timeout=0.2)
                    except Exception:
                        pass
            else:
                try:
                    os.killpg(os.getpgid(pid), signal.SIGTERM)
                except Exception:
                    try:
                        os.kill(pid, signal.SIGTERM)
                    except Exception:
                        pass

                if proc:
                    try:
                        proc.wait(timeout=0.5)
                    except Exception:
                        try:
                            os.killpg(os.getpgid(pid), signal.SIGKILL)
                        except Exception:
                            try:
                                os.kill(pid, signal.SIGKILL)
                            except Exception:
                                pass
                        try:
                            proc.wait(timeout=0.2)
                        except Exception:
                            pass
                else:
                    time.sleep(0.1)
                    try:
                        os.kill(pid, 0)
                        try:
                            os.killpg(os.getpgid(pid), signal.SIGKILL)
                        except Exception:
                            try:
                                os.kill(pid, signal.SIGKILL)
                            except Exception:
                                pass
                    except OSError:
                        pass

        meta["status"] = "terminated"
        meta["exit_code"] = -15
        self._persist_meta(meta_path, meta)
        return True

    def reap_stale_detached(self, max_age_ms: int = 86400000) -> int:
        """
        Cleans up completed/terminated detached logs and metadata older than max_age_ms.
        Returns count of reaped records.
        """
        reaped_count = 0
        now_ms = int(time.time() * 1000)
        log_dir = os.path.join(self.workspace_root, ".julius", "logs")
        if not os.path.isdir(log_dir):
            return 0

        try:
            meta_files = [f for f in os.listdir(log_dir) if f.startswith("detached_") and f.endswith(".json")]
        except Exception:
            return 0

        for mf in meta_files:
            meta_path = os.path.join(log_dir, mf)
            try:
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
            except Exception:
                continue

            exec_id = meta.get("execution_id")
            if not exec_id:
                continue

            status_data = self.get_detached_status(exec_id)
            if status_data.get("status") in ("terminated", "completed"):
                created_at = meta.get("created_at_ms", 0)
                age = now_ms - created_at
                if age >= max_age_ms:
                    log_path = meta.get("log_path") or os.path.join(log_dir, f"detached_{exec_id}.log")
                    try:
                        if os.path.exists(log_path):
                            os.remove(log_path)
                    except Exception:
                        pass
                    try:
                        if os.path.exists(meta_path):
                            os.remove(meta_path)
                    except Exception:
                        pass
                    self._detached_processes.pop(exec_id, None)
                    reaped_count += 1

        return reaped_count

    def _persist_meta(self, meta_path: str, meta: dict) -> None:
        try:
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(meta, f)
        except Exception:
            pass
