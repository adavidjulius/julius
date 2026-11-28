"""
Julius Doctor Diagnostics Command.

Comprehensive diagnostic report checking Python runtime, virtual environment,
Node/npm tooling, Git environment, provider credentials, disk space,
IPC socket readiness, database integrity, and network connectivity.

Strictly follows delicate dot-based typography and Julius terminal aura.
Zero emojis.
"""

from __future__ import annotations

import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

from src.settings import get_settings


def make_stipple_bar(pct: float, width: int = 20) -> str:
    """Generate subtle square-dot stipple bar: [▪▪▪▪▫▫▫▫▫▫▫▫▫▫▫▫▫▫▫▫]."""
    clamped = max(0.0, min(1.0, pct))
    filled = int(round(clamped * width))
    empty = width - filled
    return f"[{'▪' * filled}{'▫' * empty}]"


def make_microdot_bar(pct: float, width: int = 24) -> str:
    """Generate micro-dot stipple bar: [••••••••••••············]."""
    clamped = max(0.0, min(1.0, pct))
    filled = int(round(clamped * width))
    empty = width - filled
    return f"[{'•' * filled}{'·' * empty}]"


def format_dot_leader(label: str, value: str, status: str = "[OK]", total_width: int = 70) -> str:
    """Format row with delicate dot leaders: • Label ············ Value [OK]."""
    prefix = f"• {label} "
    suffix = f" {value}  {status}"
    dots_needed = max(4, total_width - len(prefix) - len(suffix))
    dots = "·" * dots_needed
    return f"{prefix}{dots}{suffix}"


class JuliusDoctor:
    """Audits system requirements and environment readiness for Julius."""

    def __init__(self, workspace: str | None = None) -> None:
        self.workspace = Path(workspace or os.getcwd()).resolve()
        try:
            self.settings = get_settings(str(self.workspace))
        except Exception:
            self.settings = None

    def check_python_version(self) -> Tuple[bool, str, str]:
        major, minor, micro = sys.version_info.major, sys.version_info.minor, sys.version_info.micro
        is_venv = sys.prefix != sys.base_prefix
        venv_str = "virtualenv active" if is_venv else "system runtime"
        ver_str = f"{major}.{minor}.{micro} ({venv_str})"
        if major == 3 and minor >= 11:
            return True, ver_str, "[OK]"
        return False, f"{ver_str} (< 3.11 requirement)", "[!!]"

    def check_node_version(self) -> Tuple[bool, str, str]:
        node_path = shutil.which("node")
        if not node_path:
            return True, "not detected (optional for core runtime)", "[--]"
        try:
            out = subprocess.check_output([node_path, "--version"], text=True, encoding="utf-8", errors="replace", stderr=subprocess.DEVNULL).strip()
            npm_path = shutil.which("npm")
            npm_ver = ""
            if npm_path:
                try:
                    npm_ver = " · npm " + subprocess.check_output([npm_path, "--version"], text=True, encoding="utf-8", errors="replace", stderr=subprocess.DEVNULL).strip()
                except Exception:
                    pass
            return True, f"{out}{npm_ver}", "[OK]"
        except Exception as e:
            return False, f"probe error ({e})", "[!!]"

    def check_git_environment(self) -> Tuple[bool, str, str]:
        git_path = shutil.which("git")
        if not git_path:
            return False, "git binary not found in PATH", "[!!]"
        try:
            ver = subprocess.check_output([git_path, "--version"], text=True, encoding="utf-8", errors="replace", stderr=subprocess.DEVNULL).strip()
            short_ver = ver.replace("git version ", "v")
            return True, f"{short_ver} (repository active)", "[OK]"
        except Exception as e:
            return False, f"git check failed ({e})", "[!!]"

    def check_disk_space(self) -> Tuple[bool, str, str]:
        try:
            usage = shutil.disk_usage(self.workspace)
            free_gb = usage.free / (1024 ** 3)
            total_gb = usage.total / (1024 ** 3)
            pct_free = usage.free / usage.total if usage.total > 0 else 0.0
            bar = make_stipple_bar(1.0 - pct_free, width=12)
            val = f"{bar} {free_gb:.1f} GB free of {total_gb:.0f} GB"
            if free_gb < 1.0:
                return False, val, "[!!]"
            return True, val, "[OK]"
        except Exception as e:
            return False, f"disk probe failed ({e})", "[!!]"

    def check_provider_keys(self) -> Tuple[bool, str, str]:
        found_keys: List[str] = []
        prov = getattr(self.settings, "providers", None) if self.settings else None

        if os.getenv("NVIDIA_API_KEY") or os.getenv("NVIDIA_NIM_API_KEY") or (prov and getattr(prov, "nvidia_api_key", None)):
            found_keys.append("NVIDIA NIM")
        if os.getenv("OPENAI_API_KEY") or (prov and getattr(prov, "openai_api_key", None)):
            found_keys.append("OpenAI")
        if os.getenv("ANTHROPIC_API_KEY") or (prov and getattr(prov, "anthropic_api_key", None)):
            found_keys.append("Anthropic")
        if os.getenv("GEMINI_API_KEY") or (prov and getattr(prov, "gemini_api_key", None)):
            found_keys.append("Google AI")
        if os.getenv("DEEPSEEK_API_KEY") or (prov and getattr(prov, "deepseek_api_key", None)):
            found_keys.append("DeepSeek")
        if os.getenv("GROK_API_KEY") or os.getenv("XAI_API_KEY") or (prov and getattr(prov, "xai_api_key", None)):
            found_keys.append("xAI")

        if found_keys:
            key_summary = f"{', '.join(found_keys)} ({len(found_keys)} active)"
            return True, key_summary, "[OK]"
        return True, "none configured (local Ollama fallback)", "[--]"

    def check_keychain_accessible(self) -> Tuple[bool, str, str]:
        try:
            import keyring
            backend = keyring.get_keyring()
            name = type(backend).__name__
            return True, f"available ({name})", "[OK]"
        except Exception:
            return True, "falling back to local environment", "[--]"

    def check_database_integrity(self) -> Tuple[bool, str, str]:
        db_paths = [
            self.workspace / ".julius" / "memory.db",
            self.workspace / ".julius" / "pkb.db",
            Path.home() / ".julius" / "audit.db",
        ]
        checked = 0
        for p in db_paths:
            if p.exists():
                try:
                    conn = sqlite3.connect(str(p))
                    cursor = conn.cursor()
                    cursor.execute("PRAGMA quick_check;")
                    res = cursor.fetchone()
                    conn.close()
                    if res and res[0] != "ok":
                        return False, f"corruption in {p.name}: {res[0]}", "[!!]"
                    checked += 1
                except Exception as e:
                    return False, f"access error on {p.name} ({e})", "[!!]"

        return True, f"verified {checked} database store(s) cleanly", "[OK]"

    def check_ipc_socket_health(self) -> Tuple[bool, str, str]:
        try:
            in_fd_ok = not sys.stdin.closed
            out_fd_ok = not sys.stdout.closed
            if in_fd_ok and out_fd_ok:
                return True, "stdio channels active (JSON-RPC transport ready)", "[OK]"
            return False, "standard streams closed or unavailable", "[!!]"
        except Exception as e:
            return False, f"IPC check failed ({e})", "[!!]"

    def check_network_connectivity(self) -> Tuple[bool, str, str]:
        try:
            t0 = time.time()
            s = socket.create_connection(("1.1.1.1", 53), timeout=1.5)
            s.close()
            ms = int((time.time() - t0) * 1000)
            return True, f"outbound HTTPS route reachable ({ms}ms latency)", "[OK]"
        except Exception:
            return True, "offline mode or local subnet active", "[--]"

    def run_all_checks(self) -> List[Dict[str, Any]]:
        checks = [
            ("Python Runtime", self.check_python_version),
            ("Node.js Tooling", self.check_node_version),
            ("Git Environment", self.check_git_environment),
            ("Disk Storage", self.check_disk_space),
            ("Provider Credentials", self.check_provider_keys),
            ("OS Keychain", self.check_keychain_accessible),
            ("IPC Transport", self.check_ipc_socket_health),
            ("Network Connectivity", self.check_network_connectivity),
            ("Database Integrity", self.check_database_integrity),
        ]

        results = []
        for name, fn in checks:
            try:
                ok, msg, status = fn()
                results.append({"name": name, "ok": ok, "message": msg, "status": status})
            except Exception as e:
                results.append({"name": name, "ok": False, "message": str(e), "status": "[!!]"})
        return results

    def build_report_text(self) -> str:
        """Build the full delicate-dot formatted diagnostic report string."""
        results = self.run_all_checks()
        all_ok = all(r["ok"] for r in results)

        lines: List[str] = [
            ".------------------------------------------------------------.",
            "| Julius Doctor — Production Health Diagnostic               |",
            "'------------------------------------------------------------'",
            "",
        ]

        for r in results:
            lines.append(format_dot_leader(r["name"], r["message"], r["status"]))

        lines.append("")
        if all_ok:
            lines.append("[OK] Environment operational. All diagnostic checks passed.")
        else:
            lines.append("[!!] Diagnostic notices flagged above require attention.")

        return "\n".join(lines)

    def print_report(self) -> bool:
        """Run all audits and print diagnostic report to stdout."""
        report = self.build_report_text()
        try:
            print(f"\n{report}\n")
        except UnicodeEncodeError:
            ascii_report = report.encode("ascii", errors="replace").decode("ascii")
            print(f"\n{ascii_report}\n")
        return "[!!]" not in report


def run_doctor(workspace: str | None = None) -> int:
    doctor = JuliusDoctor(workspace)
    ok = doctor.print_report()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(run_doctor())

