"""Single-source ConnectorManager for linked providers/tools, integrity checks, worker host, MCP, and live model discovery."""
from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import ipaddress
import json
import logging
import os
import subprocess
import sys
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import aiohttp

from src.constants.defaults import (
    BUILTIN_DEFAULT_MODELS,
    BUILTIN_LEGACY_MODELS,
    DEFAULT_HEALTH_PROBE_TIMEOUT_S,
    DEFAULT_OLLAMA_HOST,
)

logger = logging.getLogger(__name__)

_CONNECTOR_JSON_CACHE: dict[str, dict[str, Any]] = {}

_BUILTIN_PROVIDER_ALIASES: frozenset[str] = frozenset({
    "nvidia", "nvidia-nim", "nemotron", "openai", "chatgpt", "anthropic", "claude",
    "gemini", "google", "grok", "xai", "moonshot", "kimi", "deepseek",
    "perplexity", "ollama", "llama", "openai_compat", "default",
})


def has_builtin_model_api_key(model_id: str) -> bool:
    """Return True if *model_id* has an active API key in the environment."""
    mid = model_id.lower()
    if (
        mid.startswith("nvidia")
        or mid.startswith("moonshotai/")
        or mid.startswith("google/gemma")
        or mid.startswith("minimaxai/")
        or "nemotron" in mid
        or "kimi-k3" in mid
        or "gemma-4" in mid
        or "minimax" in mid
    ):
        return bool(os.getenv("NVIDIA_API_KEY") or os.getenv("NVIDIA_NIM_API_KEY"))
    if mid in ("openai", "chatgpt") or mid.startswith("gpt-") or mid.startswith("o3-"):
        return bool(os.getenv("OPENAI_API_KEY") or os.getenv("CHATGPT_API_KEY"))
    if mid in ("anthropic",) or mid.startswith("anthropic-"):
        return bool(os.getenv("ANTHROPIC_API_KEY"))
    if mid.startswith("gemini"):
        return bool(os.getenv("GEMINI_API_KEY"))
    if mid.startswith("deepseek"):
        return bool(os.getenv("DEEPSEEK_API_KEY"))
    if mid in ("xai", "grok") or mid.startswith("grok-"):
        return bool(os.getenv("GROK_API_KEY") or os.getenv("XAI_API_KEY"))
    if mid in ("moonshot", "kimi"):
        return bool(os.getenv("MOONSHOT_API_KEY") or os.getenv("KIMI_API_KEY"))
    if mid.startswith("perplexity"):
        return bool(os.getenv("PERPLEXITY_API_KEY"))
    return False


def get_connectors_root() -> Path:
    """Return user connector installation root (overridable via JULIUS_CONNECTORS_DIR)."""
    override = os.getenv("JULIUS_CONNECTORS_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return (Path.home() / ".julius" / "connectors").resolve()


def read_dotenv_value(key: str) -> str:
    """Read a key from ~/.julius/.env without requiring a process restart."""
    if not key:
        return ""
    julius_home = Path(os.getenv("JULIUS_HOME", "").strip() or (Path.home() / ".julius")).expanduser()
    env_file = julius_home / ".env"
    if not env_file.is_file():
        return ""
    try:
        for raw_line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                val = v.strip()
                if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
                    val = val[1:-1]
                return val
    except OSError:
        return ""
    return ""


def is_loopback_endpoint(endpoint: str) -> bool:
    """Return True when endpoint points strictly to loopback (localhost/127.0.0.0/8/::1/::ffff:127.x)."""
    try:
        host = (urlparse(str(endpoint)).hostname or "").lower().strip("[]").split("%", 1)[0]
        if host == "localhost":
            return True
        ip_obj = ipaddress.ip_address(host)
        if getattr(ip_obj, "ipv4_mapped", None) is not None:
            return ip_obj.ipv4_mapped.is_loopback
        return ip_obj.is_loopback
    except (ValueError, TypeError):
        return False


def _is_safe_rel_path(rel_path: str) -> bool:
    if not rel_path or rel_path.startswith(("/", "\\")) or (len(rel_path) >= 2 and rel_path[1] == ":"):
        return False
    parts = rel_path.replace("\\", "/").split("/")
    return not any(p in ("", "..") for p in parts)


def _load_connector_json_cached(path: Path) -> dict[str, Any]:
    cache_key_str = str(path)
    try:
        st = path.stat()
        stat_sig = (st.st_mtime_ns, st.st_size, getattr(st, "st_ino", 0))
    except OSError:
        _CONNECTOR_JSON_CACHE.pop(cache_key_str, None)
        return {}
    cached = _CONNECTOR_JSON_CACHE.get(cache_key_str)
    if cached and cached.get("sig") == stat_sig:
        return cached["data"]
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        data = parsed if isinstance(parsed, dict) else {}
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        logger.debug("Could not load connector JSON %s: %s", path, exc)
        data = {}
    _CONNECTOR_JSON_CACHE[cache_key_str] = {"sig": stat_sig, "data": data}
    return data


def _resolve_manifest_and_dir(
    root: Path,
    cid: str,
    rec: dict[str, Any],
) -> tuple[Optional[Path], dict[str, Any]]:
    """Resolve install directory and connector manifest across nested or flat layouts."""
    inline_manifest = rec.get("manifest") if isinstance(rec.get("manifest"), dict) else None

    candidate_paths: list[Path] = []
    explicit_install_dir = rec.get("install_dir")
    if explicit_install_dir:
        candidate_paths.append(Path(str(explicit_install_dir)) / "connector.json")
    raw_path = rec.get("path")
    if raw_path:
        p_obj = Path(str(raw_path)).expanduser()
        candidate_paths.append((p_obj / "connector.json") if p_obj.is_dir() or not str(raw_path).endswith(".json") else p_obj)
    raw_mpath = rec.get("manifest_path")
    if raw_mpath and _is_safe_rel_path(str(raw_mpath)):
        candidate_paths.append(root / str(raw_mpath))
    candidate_paths.append(root / "packages" / cid / "connector.json")
    candidate_paths.append(root / cid / "connector.json")

    resolved_file: Optional[Path] = None
    for cand in candidate_paths:
        try:
            if cand.is_file():
                resolved_file = cand.resolve()
                break
        except OSError:
            continue

    manifest_data: dict[str, Any] = {}
    if inline_manifest:
        manifest_data = inline_manifest
    elif resolved_file is not None:
        manifest_data = _load_connector_json_cached(resolved_file)

    install_dir: Optional[Path] = None
    if explicit_install_dir and Path(str(explicit_install_dir)).is_dir():
        install_dir = Path(str(explicit_install_dir)).resolve()
    elif resolved_file is not None:
        install_dir = resolved_file.parent
    elif (root / "packages" / cid).is_dir():
        install_dir = (root / "packages" / cid).resolve()
    elif (root / cid).is_dir():
        install_dir = (root / cid).resolve()

    return install_dir, manifest_data


def normalize_provider_spec(manifest: dict[str, Any]) -> Optional[dict[str, Any]]:
    """Normalize both nested (capabilities.provider) and top-level provider manifest schemas."""
    if not isinstance(manifest, dict):
        return None
    caps = manifest.get("capabilities") or {}
    nested = caps.get("provider") if isinstance(caps, dict) else None
    raw_spec: dict[str, Any] = dict(nested) if isinstance(nested, dict) else {}

    if not raw_spec and any(k in manifest for k in ("endpoint", "protocol", "models")):
        raw_spec = dict(manifest)

    if not raw_spec:
        return None

    raw_ep = raw_spec.get("endpoint") or manifest.get("endpoint")
    models_path = (
        raw_spec.get("models_endpoint")
        or raw_spec.get("models_path")
        or manifest.get("models_endpoint")
        or manifest.get("models_path")
        or ""
    )
    if isinstance(raw_ep, dict):
        endpoint_url = str(raw_ep.get("base_url") or raw_ep.get("url") or "").strip()
        if not models_path:
            models_path = str(raw_ep.get("models_path") or raw_ep.get("models_endpoint") or "").strip()
    else:
        endpoint_url = str(raw_ep or raw_spec.get("base_url") or "").strip()

    if not endpoint_url:
        return None

    models_list = raw_spec.get("models")
    if not isinstance(models_list, list):
        models_list = manifest.get("models") if isinstance(manifest.get("models"), list) else []

    raw_lifecycle = raw_spec.get("lifecycle")
    if not isinstance(raw_lifecycle, dict):
        raw_lifecycle = manifest.get("lifecycle")
    lifecycle: dict[str, Any] | None = None
    if isinstance(raw_lifecycle, dict):
        lc_out: dict[str, Any] = {}
        start_cmd = raw_lifecycle.get("start_command")
        if isinstance(start_cmd, list) and start_cmd:
            lc_out["start_command"] = [str(x) for x in start_cmd]
        stop_cmd = raw_lifecycle.get("stop_command")
        if isinstance(stop_cmd, list) and stop_cmd:
            lc_out["stop_command"] = [str(x) for x in stop_cmd]
        health_ms = raw_lifecycle.get("health_timeout_ms")
        if isinstance(health_ms, (int, float)) and health_ms > 0:
            lc_out["health_timeout_ms"] = int(health_ms)
        if lc_out:
            lifecycle = lc_out

    return {
        "protocol": str(raw_spec.get("protocol") or manifest.get("protocol") or "openai-compat").strip().lower(),
        "endpoint": endpoint_url,
        "models_endpoint": str(models_path or "").strip(),
        "default_model": str(raw_spec.get("default_model") or manifest.get("default_model") or "").strip(),
        "api_key_env": str(raw_spec.get("api_key_env") or manifest.get("api_key_env") or "").strip(),
        "models": models_list,
        "lifecycle": lifecycle,
    }


def load_installed_connectors(enabled_only: bool = True) -> dict[str, dict[str, Any]]:
    """Load installed connector records from ~/.julius/connectors/installed.json across nested or flat dirs."""
    root = get_connectors_root()
    raw = _load_connector_json_cached(root / "installed.json")
    connectors = raw.get("connectors", {})
    if not isinstance(connectors, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for cid, rec in connectors.items():
        if not isinstance(rec, dict):
            continue
        if enabled_only and not rec.get("enabled", True):
            continue
        norm_cid = str(cid).strip()
        entry = dict(rec)
        install_dir, manifest_data = _resolve_manifest_and_dir(root, norm_cid, entry)
        if manifest_data and not entry.get("manifest"):
            entry["manifest"] = manifest_data
        if install_dir is not None and not entry.get("install_dir"):
            entry["install_dir"] = str(install_dir)
        out[norm_cid] = entry
    return out


def _get_effective_installed_connectors(enabled_only: bool = True) -> dict[str, dict[str, Any]]:
    """Resolve installed connectors while honoring test mocks patched onto src.agent_config without importing it."""
    ac_mod = sys.modules.get("src.agent_config")
    if ac_mod is not None:
        patched_fn = getattr(ac_mod, "load_installed_connectors", None)
        if patched_fn is not None and patched_fn is not load_installed_connectors:
            return patched_fn(enabled_only=enabled_only)
    return load_installed_connectors(enabled_only=enabled_only)


def resolve_connector_model(
    model_or_provider: str,
    extra_models: Optional[dict[str, list[dict[str, Any]]]] = None,
) -> Optional[tuple[str, Optional[str]]]:
    """Resolve link:<id>/<model>, connector:<id>/<model>, or any bare model ID belonging to an enabled connector."""
    text = str(model_or_provider or "").strip()
    if not text:
        return None
    low = text.lower()
    if low.startswith("link:") or low.startswith("connector:"):
        prefix_len = 5 if low.startswith("link:") else 10
        body = text[prefix_len:].strip()
        if not body:
            return None
        if "/" in body:
            cid, model_id = body.split("/", 1)
            return cid.lower().strip(), (model_id.strip() or None)
        return body.lower().strip(), None

    if low in _BUILTIN_PROVIDER_ALIASES:
        return None

    installed = _get_effective_installed_connectors(enabled_only=True)
    for cid, rec in installed.items():
        manifest = rec.get("manifest") or {}
        prov_spec = normalize_provider_spec(manifest)
        if not prov_spec:
            continue
        cand_items: list[dict[str, Any]] = []
        if extra_models and cid in extra_models:
            cand_items.extend(extra_models[cid])
        cand_items.extend([m for m in prov_spec.get("models", []) if isinstance(m, dict)])
        for m in cand_items:
            mid = str(m.get("id") or "").strip()
            if mid and mid.lower() == low:
                return cid.lower(), mid
        def_m = str(prov_spec.get("default_model") or "").strip()
        if def_m and def_m.lower() == low:
            return cid.lower(), def_m
    return None


def verify_connector_lock(connector_id: str) -> tuple[bool, str]:
    """Verify locked file SHA-256 digests; allow unsealed declarative HTTP providers when unpinned in lock.json."""
    root = get_connectors_root()
    installed = _get_effective_installed_connectors(enabled_only=False)
    rec = installed.get(connector_id)
    if not rec:
        return False, f"Connector '{connector_id}' is not installed."
    lock_raw = _load_connector_json_cached(root / "lock.json")
    lock_connectors = lock_raw.get("connectors", {})
    expected_map = lock_connectors.get(connector_id) if isinstance(lock_connectors, dict) else None

    if not isinstance(expected_map, dict) or not expected_map:
        inline_files = rec.get("files") if isinstance(rec.get("files"), dict) else {}
        non_empty_hashes = {
            str(k): str(v) for k, v in inline_files.items()
            if isinstance(v, str) and len(v.strip()) == 64 and all(c in "0123456789abcdefABCDEF" for c in v.strip())
        }
        if non_empty_hashes:
            expected_map = non_empty_hashes
        else:
            manifest = rec.get("manifest") or {}
            kind = str(manifest.get("kind") or rec.get("kind") or "").lower()
            caps = manifest.get("capabilities") or {}
            has_code_exec = bool(caps.get("worker") or caps.get("mcp"))
            if (kind == "provider" or normalize_provider_spec(manifest) is not None) and not has_code_exec:
                install_dir = Path(str(rec.get("install_dir") or ""))
                if (install_dir / "connector.json").is_file() or bool(rec.get("manifest")):
                    return True, "OK (unsealed provider manifest)"
            return False, f"Missing lock.json digest entries for '{connector_id}'."

    install_dir = Path(str(rec.get("install_dir", "")))
    if not install_dir.is_dir():
        return False, f"Install directory missing for '{connector_id}'."
    resolved_root = install_dir.resolve()
    for rel_path, expected_hex in expected_map.items():
        if not _is_safe_rel_path(str(rel_path)):
            return False, f"Unsafe path '{rel_path}' in lock.json for '{connector_id}'."
        target = (install_dir / str(rel_path)).resolve()
        try:
            target.relative_to(resolved_root)
        except ValueError:
            return False, f"Path escape detected for '{rel_path}' in '{connector_id}'."
        if not target.is_file():
            return False, f"Missing locked file '{rel_path}' for '{connector_id}'."
        actual_hex = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual_hex.lower() != str(expected_hex).lower():
            return False, f"SHA-256 checksum mismatch on '{connector_id}/{rel_path}'."
    return True, "OK"


class ConnectorManager:
    """Manages `~/.julius/connectors/`, live endpoint probing, worker host, MCP bridges, and model enumeration."""

    def __init__(self, workspace: str | Path = ".") -> None:
        self.workspace = str(Path(workspace or ".").resolve())
        self.probed_models: Dict[str, List[Dict[str, str]]] = {}
        self.live_status: Dict[str, bool] = {}
        self.ollama_models: List[Dict[str, str]] = []
        self._last_mtime_sig: tuple[Any, ...] = self.get_mtime_signature()
        self._reload_lock: asyncio.Lock = asyncio.Lock()
        self._worker_lock: threading.Lock = threading.Lock()
        self._worker_proc: Optional[subprocess.Popen[str]] = None
        self._worker_env_dir: str = os.getenv("JULIUS_CONNECTORS_DIR", "")
        self._mcp_lock: threading.Lock = threading.Lock()
        self._mcp_bridges: Dict[str, Any] = {}

    @staticmethod
    def _load_installed(enabled_only: bool = True) -> Dict[str, Any]:
        return _get_effective_installed_connectors(enabled_only=enabled_only)

    def get_mtime_signature(self) -> tuple[Any, ...]:
        """Lightweight signature capturing installs, edits, removals, or toggles in `~/.julius/connectors/`."""
        root = get_connectors_root()
        sig: list[tuple[str, int, int]] = []
        try:
            state_path = root / "state.json"
            if state_path.is_file():
                st = state_path.stat()
                sig.append(("state.json", st.st_mtime_ns, st.st_size))
            if root.is_dir():
                for child in sorted(root.iterdir()):
                    if not child.is_dir():
                        continue
                    manifest = child / "connector.json"
                    if manifest.is_file():
                        st = manifest.stat()
                        sig.append((child.name, st.st_mtime_ns, st.st_size))
        except OSError as exc:
            logger.debug("Connector mtime scan skipped: %s", exc)
        return tuple(sig)

    def has_changed(self) -> bool:
        curr = self.get_mtime_signature()
        if curr != self._last_mtime_sig:
            self._last_mtime_sig = curr
            return True
        return False

    def clear_cache(self) -> None:
        self.probed_models.clear()
        self.live_status.clear()
        self.ollama_models.clear()

    def resolve_model(self, identifier: str) -> Optional[tuple[str, Optional[str]]]:
        return resolve_connector_model(identifier, extra_models=self.probed_models)

    @staticmethod
    def _resolve_connector_host_cmd() -> list[str]:
        """Resolve Node command for out-of-process NDJSON connector worker host."""
        repo_root = Path(__file__).resolve().parent.parent.parent
        dist_host = repo_root / "src" / "tui_ts" / "dist" / "connectors" / "host.js"
        if dist_host.is_file():
            return ["node", str(dist_host), "--serve"]
        src_host = repo_root / "src" / "tui_ts" / "src" / "connectors" / "host.ts"
        tsx_esm = repo_root / "src" / "tui_ts" / "node_modules" / "tsx" / "dist" / "esm" / "index.mjs"
        if src_host.is_file() and tsx_esm.is_file():
            return ["node", "--import", tsx_esm.as_uri(), str(src_host), "--serve"]
        if src_host.is_file():
            return ["node", str(src_host), "--serve"]
        raise RuntimeError("Connector worker host not found. Run 'npm run build' in src/tui_ts.")

    def close_workers(self) -> None:
        """Gracefully shut down persistent connector worker host and MCP bridges."""
        with self._worker_lock:
            proc = self._worker_proc
            self._worker_proc = None
        if proc is not None:
            try:
                if proc.poll() is None and proc.stdin:
                    proc.stdin.write(json.dumps({"id": "shutdown", "action": "shutdown"}) + "\n")
                    proc.stdin.flush()
                    proc.wait(timeout=1.5)
            except (OSError, subprocess.SubprocessError) as exc:
                logger.debug("Graceful worker host shutdown signal failed: %s", exc)
            try:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=1.0)
            except (OSError, subprocess.SubprocessError):
                try:
                    proc.kill()
                except OSError:
                    pass

        with self._mcp_lock:
            bridges = list(self._mcp_bridges.values())
            self._mcp_bridges.clear()
        for bridge in bridges:
            try:
                asyncio.run(bridge.disconnect())
            except Exception as exc:
                logger.debug("MCP bridge disconnect error: %s", exc)

    async def close(self) -> None:
        """Async shutdown for ConnectorManager workers and MCP bridges."""
        await asyncio.to_thread(self.close_workers)

    def call_worker(
        self,
        connector_id: str,
        tool_name: str,
        args: dict[str, Any],
        timeout_s: float = 35.0,
    ) -> dict[str, Any]:
        """Send a single NDJSON call_tool frame to the persistent Node worker host."""
        req_id = uuid.uuid4().hex[:12]
        payload = json.dumps({
            "id": req_id,
            "action": "call_tool",
            "connector_id": connector_id,
            "tool": tool_name,
            "args": args,
        }) + "\n"
        current_env_dir = os.getenv("JULIUS_CONNECTORS_DIR", "")

        with self._worker_lock:
            if (
                self._worker_proc is not None
                and (self._worker_proc.poll() is not None or self._worker_env_dir != current_env_dir)
            ):
                old_proc = self._worker_proc
                self._worker_proc = None
                try:
                    old_proc.terminate()
                except OSError:
                    pass

            if self._worker_proc is None:
                cmd = self._resolve_connector_host_cmd()
                popen_kwargs: dict[str, Any] = {
                    "stdin": subprocess.PIPE,
                    "stdout": subprocess.PIPE,
                    "stderr": subprocess.PIPE,
                    "text": True,
                    "encoding": "utf-8",
                    "errors": "replace",
                    "bufsize": 1,
                    "env": os.environ.copy(),
                }
                if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
                    popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
                self._worker_proc = subprocess.Popen(cmd, **popen_kwargs)
                self._worker_env_dir = current_env_dir

            proc = self._worker_proc
            assert proc.stdin is not None and proc.stdout is not None
            try:
                proc.stdin.write(payload)
                proc.stdin.flush()
            except OSError as write_exc:
                try:
                    proc.kill()
                except OSError:
                    pass
                self._worker_proc = None
                raise RuntimeError(f"Failed writing to connector host: {write_exc}") from write_exc

            line_box: list[str] = []
            read_err: list[Exception] = []

            def _read_resp() -> None:
                try:
                    while True:
                        line = proc.stdout.readline()  # type: ignore[union-attr]
                        if not line:
                            break
                        stripped = line.strip()
                        if not stripped:
                            continue
                        try:
                            parsed = json.loads(stripped)
                        except json.JSONDecodeError:
                            continue
                        if isinstance(parsed, dict) and parsed.get("id") == req_id:
                            line_box.append(stripped)
                            return
                except Exception as exc:
                    read_err.append(exc)

            reader = threading.Thread(target=_read_resp, daemon=True)
            reader.start()
            reader.join(timeout=timeout_s)
            if reader.is_alive():
                try:
                    proc.kill()
                except OSError:
                    pass
                self._worker_proc = None
                raise TimeoutError(f"Connector tool '{connector_id}.{tool_name}' timed out after {timeout_s:.1f}s")
            if read_err:
                raise read_err[0]
            if not line_box:
                stderr_tail = ""
                try:
                    if proc.stderr and proc.poll() is not None:
                        stderr_tail = proc.stderr.read()[:400]
                except OSError:
                    pass
                try:
                    proc.kill()
                except OSError:
                    pass
                self._worker_proc = None
                raise RuntimeError(f"Connector host exited unexpectedly. {stderr_tail}".strip())
            return json.loads(line_box[0])

    @staticmethod
    def is_mcp_tool_allowlisted(server_name: str, tool_name: str) -> bool:
        """Check mcp_allowlist.json glob patterns for non-interactive auto-approval."""
        allowlist_path = Path(__file__).resolve().parent.parent.parent / "mcp_allowlist.json"
        if not allowlist_path.is_file():
            return False
        try:
            entries = json.loads(allowlist_path.read_text(encoding="utf-8")).get("allowlist", [])
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            logger.debug("Failed loading mcp_allowlist.json: %s", exc)
            return False
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            pat = str(entry.get("pattern") or "")
            srv_pat = str(entry.get("server_pattern") or "*")
            if fnmatch.fnmatch(tool_name, pat) and fnmatch.fnmatch(server_name, srv_pat):
                return True
        return False

    def call_mcp_tool(
        self,
        *,
        server_name: str,
        resolved_cmd: list[str],
        tool_name: str,
        args: dict[str, Any],
        timeout_s: float = 45.0,
    ) -> tuple[bool, str, Optional[str]]:
        """Execute an MCP connector tool call via MCPBridge in a bounded worker thread."""
        from src.mcp.bridge import MCPBridge

        async def _run_call():
            bridge = MCPBridge(server_name=server_name, command=resolved_cmd)
            try:
                await bridge.connect()
                return await bridge.call_tool(tool_name, args or {})
            finally:
                await bridge.disconnect()

        res_box: list[Any] = []
        err_box: list[Exception] = []

        def _thread_runner() -> None:
            try:
                res_box.append(asyncio.run(_run_call()))
            except Exception as exc:
                err_box.append(exc)

        t = threading.Thread(target=_thread_runner, daemon=True)
        t.start()
        t.join(timeout=timeout_s)
        if err_box:
            return False, f"MCP error: {err_box[0]}", str(err_box[0])
        if not res_box:
            return False, f"MCP call '{server_name}.{tool_name}' timed out.", "timeout"

        mcp_res = res_box[0]
        raw_out = str(getattr(mcp_res, "output", "") or "")
        return bool(getattr(mcp_res, "success", False)), raw_out, getattr(mcp_res, "error", None)

    async def probe_live_models(self, timeout: float = 2.5) -> bool:
        """Concurrently probe Ollama and enabled linked provider endpoints for live models (lock-guarded)."""
        async with self._reload_lock:
            changed = False
            installed = self._load_installed(enabled_only=True)

            # Drop cached status/models for connectors that were disabled or unlinked
            for stale_cid in list(self.probed_models.keys()):
                if stale_cid not in installed:
                    self.probed_models.pop(stale_cid, None)
                    self.live_status.pop(stale_cid, None)
                    changed = True

            tasks = []

            async def _probe_connector(
                cid: str,
                prov_spec: Dict[str, Any],
                candidate_urls: List[str],
                display_name: str,
                is_local: bool,
            ) -> None:
                nonlocal changed
                headers: Dict[str, str] = {}
                api_key_env = str(prov_spec.get("api_key_env") or "").strip()
                if api_key_env:
                    key = os.getenv(api_key_env, "") or read_dotenv_value(api_key_env)
                    if key:
                        headers["x-api-key"] = key
                        headers["authorization"] = f"Bearer {key}"
                loc_tag = "local" if is_local else "remote"
                try:
                    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
                        for probe_url in candidate_urls:
                            try:
                                async with session.get(probe_url, headers=headers) as resp:
                                    if resp.status != 200:
                                        continue
                                    self.live_status[cid] = True
                                    try:
                                        data = await resp.json()
                                    except (aiohttp.ClientError, json.JSONDecodeError, ValueError):
                                        data = {}
                                    discovered: List[Dict[str, str]] = []
                                    raw_items = []
                                    if isinstance(data, dict):
                                        if isinstance(data.get("data"), list):
                                            raw_items = data["data"]
                                        elif isinstance(data.get("models"), list):
                                            raw_items = data["models"]
                                    elif isinstance(data, list):
                                        raw_items = data
                                    seen: set[str] = set()
                                    for item in raw_items:
                                        if not isinstance(item, dict):
                                            continue
                                        mid = str(item.get("id") or item.get("name") or item.get("model") or "").strip()
                                        if not mid or mid in seen:
                                            continue
                                        seen.add(mid)
                                        m_label = str(item.get("name") or item.get("description") or mid)
                                        discovered.append(
                                            {
                                                "id": mid,
                                                "name": m_label,
                                                "desc": f"{display_name} · Linked ({loc_tag})",
                                            }
                                        )
                                    if not discovered:
                                        for item in prov_spec.get("models") or []:
                                            if not isinstance(item, dict):
                                                continue
                                            mid = str(item.get("id") or "").strip()
                                            if not mid or mid in seen:
                                                continue
                                            seen.add(mid)
                                            m_label = str(item.get("name") or item.get("description") or mid)
                                            discovered.append(
                                                {
                                                    "id": mid,
                                                    "name": m_label,
                                                    "desc": f"{display_name} · Linked ({loc_tag})",
                                                }
                                            )
                                    if self.probed_models.get(cid) != discovered:
                                        self.probed_models[cid] = discovered
                                        changed = True
                                    return
                            except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as probe_exc:
                                logger.debug("Connector probe %s failed: %s", probe_url, probe_exc)
                                continue
                    self.live_status[cid] = False
                    if self.probed_models.get(cid):
                        self.probed_models[cid] = []
                        changed = True
                except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as conn_exc:
                    logger.debug("Connector %s probe error: %s", cid, conn_exc)
                    self.live_status[cid] = False
                    if self.probed_models.get(cid):
                        self.probed_models[cid] = []
                        changed = True

            async def _probe_ollama() -> None:
                nonlocal changed
                try:
                    base_url = (os.getenv("OLLAMA_BASE_URL") or os.getenv("OLLAMA_HOST") or DEFAULT_OLLAMA_HOST).rstrip("/")
                    fresh_ollama: List[Dict[str, str]] = []
                    async with aiohttp.ClientSession(
                        timeout=aiohttp.ClientTimeout(total=min(timeout, DEFAULT_HEALTH_PROBE_TIMEOUT_S + 0.3))
                    ) as session:
                        async with session.get(f"{base_url}/api/tags") as resp:
                            if resp.status == 200:
                                data = await resp.json()
                                for m in data.get("models", []):
                                    raw_name = m.get("name", "")
                                    if not raw_name:
                                        continue
                                    lower_name = raw_name.lower()
                                    if "lexi" in lower_name:
                                        fresh_ollama.append({"id": "lexi", "name": "Llama 3.1 8B Lexi", "desc": "Local LAN (Ollama 8.0B)"})
                                    elif "qwen" in lower_name:
                                        fresh_ollama.append({"id": "qwen", "name": "Qwen 3.5 9B", "desc": "Local LAN (Ollama 8.95B)"})
                                    elif "70b" in lower_name:
                                        fresh_ollama.append({"id": "llama70b", "name": "Llama 3 70B", "desc": "Local LAN (Ollama 70B)"})
                                    else:
                                        clean = raw_name.split("/")[-1].split(":")[0]
                                        fresh_ollama.append({"id": clean.lower(), "name": clean, "desc": "Local LAN (Ollama)"})
                    if fresh_ollama != self.ollama_models:
                        self.ollama_models = fresh_ollama
                        changed = True
                except (aiohttp.ClientError, asyncio.TimeoutError, OSError, json.JSONDecodeError, ValueError) as exc:
                    logger.debug("Ollama probe skipped: %s", exc)
                    if self.ollama_models:
                        self.ollama_models = []
                        changed = True

            tasks.append(_probe_ollama())
            for cid, rec in installed.items():
                manifest = rec.get("manifest") or {}
                prov_spec = normalize_provider_spec(manifest)
                if not prov_spec:
                    continue
                models_ep = str(prov_spec.get("models_endpoint") or "/models").strip()
                endpoint = str(prov_spec.get("endpoint") or "").rstrip("/")
                if models_ep.startswith(("http://", "https://")):
                    models_url = models_ep
                elif endpoint:
                    if endpoint.endswith("/v1") and models_ep.startswith("/v1/"):
                        models_url = f"{endpoint}{models_ep[3:]}"
                    else:
                        models_url = f"{endpoint}/{models_ep.lstrip('/')}"
                else:
                    continue
                parsed_ep = urlparse(models_url)
                origin = f"{parsed_ep.scheme}://{parsed_ep.netloc}" if parsed_ep.scheme and parsed_ep.netloc else ""
                candidate_urls = [models_url]
                if origin:
                    for extra_ep in (f"{origin}/v1/models", f"{origin}/health"):
                        if extra_ep not in candidate_urls:
                            candidate_urls.append(extra_ep)
                display_name = str(manifest.get("display_name") or cid)
                is_local = is_loopback_endpoint(models_url)
                tasks.append(_probe_connector(cid, prov_spec, candidate_urls, display_name, is_local))

            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            return changed

    async def reload(self, probe_local: bool = False) -> List[Dict[str, str]]:
        """Close workers/bridges, invalidate connector cache, and return updated models cleanly."""
        async with self._reload_lock:
            await self.close()
            self.clear_cache()
        return await self.get_available_models(probe_local=probe_local)

    async def get_available_models(self, probe_local: bool = True) -> List[Dict[str, str]]:
        """List canonical models, linked connector models (only live models when live), and local Ollama models."""
        if probe_local:
            await self.probe_live_models(timeout=2.5)

        models_list: List[Dict[str, str]] = []
        try:
            installed = self._load_installed(enabled_only=True)
            for cid, rec in sorted(installed.items()):
                manifest = rec.get("manifest") or {}
                prov_spec = normalize_provider_spec(manifest)
                if not prov_spec:
                    continue
                endpoint = str(prov_spec.get("endpoint") or "").strip()
                display_name = str(manifest.get("display_name") or rec.get("display_name") or cid)
                location = "local" if is_loopback_endpoint(endpoint) else "remote"
                is_live = self.live_status.get(cid)
                lifecycle = prov_spec.get("lifecycle")
                has_lifecycle = bool(isinstance(lifecycle, dict) and lifecycle.get("start_command"))

                # If live probe explicitly reported offline and connector is not auto-startable, omit its models.
                if is_live is False and not has_lifecycle:
                    continue

                status_note = location if is_live is True else (f"{location}, auto-start" if has_lifecycle else location)
                live_models = list(self.probed_models.get(cid, []))
                declared_models = [m for m in (prov_spec.get("models") or []) if isinstance(m, dict)]
                default_mid = str(prov_spec.get("default_model") or "").strip()

                # When live probe returned >=1 models, return ONLY deduplicated live models (never append static declared_models).
                if live_models:
                    combined_items: List[Dict[str, Any]] = live_models
                else:
                    combined_items = list(declared_models)
                    if default_mid and not any(str(m.get("id") or "").strip() == default_mid for m in combined_items):
                        combined_items.append({"id": default_mid, "name": default_mid})

                seen_ids: set[str] = set()
                for m_item in combined_items:
                    if not isinstance(m_item, dict):
                        continue
                    raw_id = str(m_item.get("id") or "").strip()
                    if not raw_id or raw_id in seen_ids:
                        continue
                    seen_ids.add(raw_id)
                    m_name = str(m_item.get("name") or raw_id)
                    full_id = raw_id if raw_id.startswith("link:") else f"link:{cid}/{raw_id}"
                    models_list.append(
                        {
                            "id": full_id,
                            "name": m_name,
                            "desc": f"{display_name} · Linked ({status_note})",
                            "source": "connector",
                            "location": location,
                            "connector_id": cid,
                        }
                    )
        except Exception as exc:
            logger.debug("Could not enumerate linked connector models: %s", exc)

        for om in self.ollama_models:
            if not any(m["id"] == om["id"] for m in models_list):
                models_list.append(om)

        builtin_candidates = list(BUILTIN_DEFAULT_MODELS)
        if "src.bridge.agent_ipc" in sys.modules:
            builtin_candidates.extend(BUILTIN_LEGACY_MODELS)
        for m_id, name, desc in builtin_candidates:
            if not has_builtin_model_api_key(m_id):
                continue
            if m_id == "ollama" and any(m["id"] in ("lexi", "qwen", "llama70b") for m in models_list):
                continue
            if not any(m["id"] == m_id for m in models_list):
                models_list.append({"id": m_id, "name": name, "desc": desc, "source": "builtin"})

        return models_list
