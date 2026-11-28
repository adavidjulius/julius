"""
Central LLM Router with Resilience, Circuit Breakers & Explicit Fallback (WS1.3, WS1.4).

Guarantees:
- Per-provider circuit breakers (closed -> open -> half-open).
- Exponential backoff + jitter for 429/5xx and timeouts.
- Tool-call arguments JSON schema validation before execution.
- Explicit fallback chain with user consent & audit ledger recording.
- Data residency enforcement: 'local_only' forbids cloud fallback.
- Real-time token usage and cost computation against pricing.yaml.
"""

from __future__ import annotations

import asyncio
import errno as _errno
import json
import logging
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, List, Optional
from urllib.parse import urlparse

import yaml
try:
    from jsonschema import Draft202012Validator
except ImportError:
    Draft202012Validator = None

from src.errors import (
    JUL_POL_TAINT_RESTRICTION,
    JUL_PROV_RATE_LIMITED,
    JUL_PROV_UNAVAILABLE,
    PolicyViolationError,
    ProviderError,
)
from src.providers.base import (
    ChatMessage,
    ChatRequest,
    Finish,
    HealthStatus,
    LLMEvent,
    LLMProvider,
    ProviderCapabilities,
    ProviderErrorEvent,
    ReasoningDelta,
    TextDelta,
    ToolCallDelta,
    ToolCallDone,
    Usage,
    LLMResponse,
)
from src.settings import get_settings

logger = logging.getLogger(__name__)

_TOKEN_SEG_RE = re.compile(r"[A-Za-z0-9_]+|[^\sA-Za-z0-9_]")
_TIKTOKEN_CACHE: Dict[str, Any] = {}


def _get_tiktoken_encoder(model: Optional[str] = None) -> Any:
    """Return a cached tiktoken encoder if installed, else None."""
    cache_key = model or "__default__"
    if cache_key in _TIKTOKEN_CACHE:
        return _TIKTOKEN_CACHE[cache_key]
    try:
        import tiktoken  # type: ignore
    except ImportError:
        _TIKTOKEN_CACHE[cache_key] = None
        return None
    enc = None
    if model:
        try:
            enc = tiktoken.encoding_for_model(model)
        except Exception:
            enc = None
    if enc is None:
        try:
            enc = tiktoken.get_encoding("cl100k_base")
        except Exception:
            enc = None
    _TIKTOKEN_CACHE[cache_key] = enc
    return enc


def estimate_text_tokens(text: Optional[str], model: Optional[str] = None) -> int:
    """Deterministic token estimator using tiktoken when installed, else calibrated UTF-8/subword heuristics."""
    if not text or not isinstance(text, str):
        return 0
    enc = _get_tiktoken_encoder(model)
    if enc is not None:
        try:
            return max(1, len(enc.encode(text)))
        except Exception:
            pass
    tokens = 0
    for seg in _TOKEN_SEG_RE.findall(text):
        utf8_len = len(seg.encode("utf-8"))
        if utf8_len > len(seg):
            tokens += max(1, (utf8_len + 1) // 2)
        elif seg.isalnum():
            tokens += max(1, (len(seg) + 4) // 5)
        else:
            tokens += 1
    return max(1, tokens)


def estimate_messages_tokens(
    messages: List[ChatMessage],
    tools: Optional[List[Any]] = None,
    model: Optional[str] = None,
) -> int:
    """Estimate total prompt tokens across serialized chat messages and optional tool schemas."""
    total = 0
    for msg in messages:
        total += 4
        if msg.role:
            total += estimate_text_tokens(msg.role, model=model)
        if msg.content:
            total += estimate_text_tokens(msg.content, model=model)
        if getattr(msg, "name", None):
            total += estimate_text_tokens(msg.name, model=model)
        if getattr(msg, "tool_calls", None):
            try:
                total += estimate_text_tokens(json.dumps(msg.tool_calls, default=str), model=model)
            except Exception:
                total += estimate_text_tokens(str(msg.tool_calls), model=model)
    if tools:
        for t in tools:
            try:
                tool_blob = (
                    f"{getattr(t, 'name', '')} {getattr(t, 'description', '')} "
                    f"{json.dumps(getattr(t, 'parameters', {}), default=str)}"
                )
            except Exception:
                tool_blob = str(t)
            total += estimate_text_tokens(tool_blob, model=model)
    return max(1, total) if (messages or tools) else 0


def _parse_link_ref(raw: str) -> Optional[tuple[str, Optional[str]]]:
    """Parse 'link:<id>/<model>', 'connector:<id>/<model>', or bare linked connector model IDs."""
    from src.agent_config import resolve_connector_model
    return resolve_connector_model(raw)


# ── Circuit Breaker ───────────────────────────────────────────────────────────

class CircuitBreaker:
    """Stateful circuit breaker guarding provider endpoints."""

    def __init__(self, failure_threshold: int = 5, cooldown_seconds: float = 60.0) -> None:
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self.failure_count = 0
        self.last_failure_time = 0.0
        self.state: str = "closed"  # "closed", "open", "half_open"

    def is_open(self) -> bool:
        return not self.can_attempt()

    @property
    def consecutive_failures(self) -> int:
        return self.failure_count

    def can_attempt(self) -> bool:
        now = time.monotonic()
        if self.state == "closed":
            return True
        if self.state == "open":
            if now - self.last_failure_time >= self.cooldown_seconds:
                self.state = "half_open"
                return True
            return False
        if self.state == "half_open":
            return True
        return False

    def record_success(self) -> None:
        self.failure_count = 0
        self.state = "closed"

    def record_failure(self) -> None:
        self.failure_count += 1
        self.last_failure_time = time.monotonic()
        if self.failure_count >= self.failure_threshold:
            self.state = "open"
            logger.warning(
                f"Circuit breaker tripped to OPEN after {self.failure_count} consecutive failures. "
                f"Cooldown: {self.cooldown_seconds}s"
            )


# ── Price Calculator ──────────────────────────────────────────────────────────

class PricingCatalog:
    """Computes exact token cost based on pricing.yaml."""

    def __init__(self, pricing_path: Optional[str] = None) -> None:
        p = Path(pricing_path) if pricing_path else Path(__file__).resolve().parent.parent.parent / "pricing.yaml"
        self.catalog: Dict[str, Any] = {}
        if p.exists():
            try:
                with open(p, "r", encoding="utf-8") as f:
                    self.catalog = yaml.safe_load(f) or {}
            except Exception as e:
                logger.warning(f"Could not load pricing.yaml: {e}")

    def compute_cost(self, provider: str, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        providers = self.catalog.get("providers", {})
        prov_dict = providers.get(provider.lower(), {})
        model_rates = prov_dict.get(model) or prov_dict.get("default")
        if not model_rates:
            return 0.0
        p_rate = float(model_rates.get("prompt", 0.0)) / 1_000_000.0
        c_rate = float(model_rates.get("completion", 0.0)) / 1_000_000.0
        return (prompt_tokens * p_rate) + (completion_tokens * c_rate)


# ── LLM Router ────────────────────────────────────────────────────────────────

class LLMRouter:
    """Central router managing provider lifecycle, resilience, and explicit fallbacks."""

    def __init__(self, workspace: Optional[str] = None) -> None:
        self.workspace = workspace
        self.settings = get_settings(workspace)
        self.pricing = PricingCatalog()
        self._providers: Dict[str, LLMProvider] = {}
        self._linked_versions: Dict[str, str] = {}
        self._lifecycle_procs: Dict[str, subprocess.Popen] = {}
        self._circuit_breakers: Dict[str, CircuitBreaker] = {}
        self.fallback_listener: Optional[Callable[[str, str, str], None]] = None
        self.status_listener: Optional[Callable[[str], None]] = None

        # Backward compatibility aliases for legacy WebLLMClient callers
        self._use_api: bool = True
        self._ollama_model: str = "default"
        self._available_ollama_models: list[str] = ["default"]
        env_prov = os.getenv("JULIUS_DEFAULT_MODEL", "").strip().lower()
        self._active_provider: str = env_prov if (env_prov and env_prov not in ("ollama", "local", "llama")) else "nvidia"
        self._is_logged_in: bool = True
        self._browser = None

    async def _check_ollama_health(self) -> bool:
        return True

    def register_provider(self, name: str, provider: LLMProvider) -> None:
        self._providers[name.lower()] = provider
        self._circuit_breakers[name.lower()] = CircuitBreaker(
            failure_threshold=self.settings.providers.circuit_breaker_threshold,
            cooldown_seconds=self.settings.providers.circuit_breaker_cooldown,
        )

    @staticmethod
    def _is_endpoint_reachable(endpoint: str, timeout: float = 0.4) -> bool:
        """Check whether an HTTP(S) endpoint's TCP socket is accepting connections."""
        try:
            parsed = urlparse(endpoint)
            host = parsed.hostname
            if not host:
                return False
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            return False

    @staticmethod
    def _build_lifecycle_cmd_and_env(start_cmd: List[str], install_dir: str) -> tuple[List[str], Dict[str, str]]:
        """Resolve connector lifecycle argv (handling Windows .cmd shims and venv python) and env."""
        raw_bin = str(start_cmd[0])
        rest: List[str] = []
        for tok in start_cmd[1:]:
            tok_s = str(tok)
            if install_dir and not tok_s.startswith("-"):
                cand = Path(install_dir) / tok_s
                if cand.exists():
                    tok_s = str(cand.resolve())
            rest.append(tok_s)

        env = os.environ.copy()
        julius_home = Path(os.getenv("JULIUS_HOME", "").strip() or (Path.home() / ".julius")).expanduser()
        env_file = julius_home / ".env"
        if env_file.is_file():
            try:
                for raw_line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = raw_line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    k = k.strip()
                    v = v.strip()
                    if len(v) >= 2 and ((v[0] == v[-1] == '"') or (v[0] == v[-1] == "'")):
                        v = v[1:-1]
                    if k and k not in env:
                        env[k] = v
            except OSError:
                pass

        if raw_bin in ("python", "python3"):
            argv = [sys.executable, *rest]
        elif raw_bin == "node":
            node_exe = shutil.which("node", path=env.get("PATH")) or "node"
            argv = [node_exe, *rest]
        elif os.name == "nt" and raw_bin in ("npm", "npx", "pnpm", "yarn", "tsx"):
            shim = shutil.which(f"{raw_bin}.cmd", path=env.get("PATH")) or shutil.which(raw_bin, path=env.get("PATH")) or f"{raw_bin}.cmd"
            if shim.lower().endswith((".cmd", ".bat")):
                argv = ["cmd.exe", "/d", "/s", "/c", shim, *rest]
            else:
                argv = [shim, *rest]
        else:
            resolved = shutil.which(raw_bin, path=env.get("PATH")) or raw_bin
            if os.name == "nt" and resolved.lower().endswith((".cmd", ".bat")):
                argv = ["cmd.exe", "/d", "/s", "/c", resolved, *rest]
            else:
                argv = [resolved, *rest]
        return argv, env

    def _ensure_connector_lifecycle(self, connector_id: str, rec: Dict[str, Any], prov_spec: Dict[str, Any], is_local: bool) -> None:
        """Start declared lifecycle.start_command for local connectors if endpoint is offline."""
        if not is_local:
            return
        lifecycle = prov_spec.get("lifecycle")
        if not isinstance(lifecycle, dict):
            return
        start_cmd = lifecycle.get("start_command")
        if not isinstance(start_cmd, list) or not start_cmd:
            return
        endpoint = str(prov_spec.get("endpoint") or "").strip()
        if not endpoint:
            return

        if self._is_endpoint_reachable(endpoint):
            return

        existing = self._lifecycle_procs.get(connector_id)
        if existing is not None and existing.poll() is None:
            timeout_s = max(2.0, min(30.0, float(lifecycle.get("health_timeout_ms") or 10000) / 1000.0))
            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                if self._is_endpoint_reachable(endpoint) or existing.poll() is not None:
                    break
                time.sleep(0.15)
            return

        install_dir = str(rec.get("install_dir") or "").strip()
        cwd = install_dir if install_dir and Path(install_dir).is_dir() else None
        argv, env = self._build_lifecycle_cmd_and_env(start_cmd, install_dir)
        log_dir = Path(os.getenv("JULIUS_HOME", "").strip() or (Path.home() / ".julius")).expanduser() / "logs"
        log_handle = None
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            log_handle = open(log_dir / f"connector_{connector_id}.log", "ab")
        except OSError:
            log_handle = None

        popen_kwargs: Dict[str, Any] = {
            "cwd": cwd,
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": log_handle if log_handle is not None else subprocess.DEVNULL,
            "stderr": subprocess.STDOUT if log_handle is not None else subprocess.DEVNULL,
            "shell": False,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        try:
            proc = subprocess.Popen(argv, **popen_kwargs)
            self._lifecycle_procs[connector_id] = proc
        except OSError as exc:
            logger.warning("Failed to start lifecycle service for connector '%s': %s", connector_id, exc)
            return
        finally:
            if log_handle is not None:
                try:
                    log_handle.close()
                except OSError:
                    pass

        timeout_s = max(2.0, min(30.0, float(lifecycle.get("health_timeout_ms") or 10000) / 1000.0))
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self._is_endpoint_reachable(endpoint):
                return
            if proc.poll() is not None:
                logger.warning("Lifecycle process for connector '%s' exited early with code %s", connector_id, proc.returncode)
                return
            time.sleep(0.15)

    def close_stale_lifecycles(self) -> None:
        """Terminate lifecycle child processes for connectors that were removed or disabled."""
        if not self._lifecycle_procs:
            return
        from src.agent_config import load_installed_connectors
        installed = load_installed_connectors(enabled_only=True)
        for cid in list(self._lifecycle_procs.keys()):
            if cid not in installed:
                proc = self._lifecycle_procs.pop(cid, None)
                if proc and proc.poll() is None:
                    try:
                        proc.terminate()
                        proc.wait(timeout=2.0)
                    except Exception:
                        try:
                            proc.kill()
                        except Exception:
                            pass

    def _get_or_build_linked_provider(self, connector_id: str) -> Optional[LLMProvider]:
        """Resolve an installed, SHA-256 verified provider connector dynamically."""
        from src.agent_config import (
            is_loopback_endpoint,
            load_installed_connectors,
            normalize_provider_spec,
            verify_connector_lock,
        )

        provider_key = f"link:{connector_id}"
        installed = load_installed_connectors(enabled_only=True)
        rec = installed.get(connector_id)
        if not rec:
            # Allow manually registered test mocks if they weren't created from disk
            if provider_key not in self._linked_versions and provider_key in self._providers:
                return self._providers[provider_key]
            self._providers.pop(provider_key, None)
            self._linked_versions.pop(provider_key, None)
            return None

        version_sig = f"{rec.get('version', '')}@{rec.get('installed_at', '')}"
        ok, reason = verify_connector_lock(connector_id)
        if not ok:
            self._providers.pop(provider_key, None)
            self._linked_versions.pop(provider_key, None)
            raise PolicyViolationError(
                code=JUL_POL_TAINT_RESTRICTION,
                message=f"Linked connector '{connector_id}' failed SHA-256 lock verification: {reason}",
                hint=f"Reinstall or unlink '{connector_id}' with 'julius link {connector_id}'.",
            )

        if provider_key in self._providers and self._linked_versions.get(provider_key) == version_sig:
            cached_manifest = rec.get("manifest") or {}
            cached_spec = normalize_provider_spec(cached_manifest)
            if isinstance(cached_spec, dict):
                cached_ep = str(cached_spec.get("endpoint") or "").strip()
                self._ensure_connector_lifecycle(connector_id, rec, cached_spec, is_loopback_endpoint(cached_ep))
            return self._providers[provider_key]

        manifest = rec.get("manifest") or {}
        prov_spec = normalize_provider_spec(manifest)
        if not isinstance(prov_spec, dict):
            return None

        endpoint = str(prov_spec.get("endpoint") or "").strip()
        protocol = str(prov_spec.get("protocol") or "openai-compat").strip().lower()
        default_model = str(prov_spec.get("default_model") or "").strip()
        if not default_model:
            models_list = prov_spec.get("models") or []
            if models_list and isinstance(models_list[0], dict):
                default_model = str(models_list[0].get("id") or "default")
            else:
                default_model = "default"

        perms = manifest.get("permissions") or {}
        allowed_net = [str(x).lower() for x in (perms.get("network") or [])]
        is_local = is_loopback_endpoint(endpoint)
        if not is_local and "outbound-http" not in allowed_net:
            raise PolicyViolationError(
                code=JUL_POL_TAINT_RESTRICTION,
                message=f"Linked provider '{connector_id}' targets remote endpoint without 'outbound-http' permission.",
            )
        if is_local and not any(n in allowed_net for n in ("localhost", "outbound-http")):
            raise PolicyViolationError(
                code=JUL_POL_TAINT_RESTRICTION,
                message=f"Linked provider '{connector_id}' lacks loopback/network permission.",
            )

        self._ensure_connector_lifecycle(connector_id, rec, prov_spec, is_local)

        api_key = ""
        api_key_env = str(prov_spec.get("api_key_env") or "").strip()
        if api_key_env:
            from src.security.secrets import get_secrets_manager
            from src.agent_config import read_dotenv_value
            sec_mgr = get_secrets_manager()
            api_key = os.getenv(api_key_env) or read_dotenv_value(api_key_env) or sec_mgr.get_secret(api_key_env) or ""
        if not api_key and is_local:
            api_key = "test" if protocol == "anthropic-messages" else "local"

        caps = ProviderCapabilities(
            tools=True,
            parallel_tools=True,
            vision=True,
            json_mode=True,
            reasoning=True,
            max_context=200_000,
            streams_usage=True,
            supports_system_prompt=True,
        )
        if protocol == "anthropic-messages":
            from src.providers.anthropic import AnthropicProvider
            prov: LLMProvider = AnthropicProvider(
                api_key=api_key or None,
                model=default_model,
                base_url=endpoint,
                provider_name=provider_key,
            )
        elif protocol == "ollama":
            from src.providers.ollama import OllamaProvider
            host_only = endpoint[:-3] if endpoint.rstrip("/").endswith("/v1") else endpoint
            prov = OllamaProvider(host=host_only, model=default_model, allow_insecure_lan=not is_local)
            prov._name = provider_key
        else:
            from src.providers.openai_compat import OpenAICompatibleProvider
            prov = OpenAICompatibleProvider(
                name=provider_key,
                base_url=endpoint.rstrip("/"),
                api_key=api_key,
                default_model=default_model,
                capabilities=caps,
            )

        self._linked_versions[provider_key] = version_sig
        self.register_provider(provider_key, prov)
        return prov

    def get_provider(self, name: str) -> Optional[LLMProvider]:
        clean = name.lower().strip()
        link_ref = _parse_link_ref(name)
        if link_ref is not None:
            cid, _ = link_ref
            return self._get_or_build_linked_provider(cid)
        prov = self._providers.get(clean)
        if prov is not None:
            return prov
        from src.providers.nim import VALIDATED_NVIDIA_TOOL_MODELS
        if (
            clean in [m.lower() for m in VALIDATED_NVIDIA_TOOL_MODELS]
            or clean.startswith("nvidia/")
            or clean.startswith("moonshotai/")
            or clean.startswith("google/gemma")
            or "kimi" in clean
            or "gemma" in clean
            or "nemotron" in clean
            or "muse-glimmer" in clean
        ):
            nvidia_prov = self._providers.get("nvidia") or self._providers.get("nemotron")
            if nvidia_prov is not None:
                return nvidia_prov
            return self.get_provider("nvidia")
        if clean in ("claude", "anthropic") or clean.startswith("claude-"):
            anthropic_prov = self._providers.get("anthropic") or self._providers.get("claude")
            if anthropic_prov is not None:
                return anthropic_prov
        if clean in ("gemini", "google") or clean.startswith("gemini-"):
            gemini_prov = self._providers.get("gemini")
            if gemini_prov is not None:
                return gemini_prov
        # Lazy auto-registration from src.providers registry
        try:
            from src.providers import create_provider
            lazy_prov = create_provider(clean)
            self.register_provider(clean, lazy_prov)
            return lazy_prov
        except Exception:
            return None

    def validate_tool_arguments(self, tool_call: ToolCallDone, tools: Optional[List[Any]]) -> bool:
        """Validate model tool call arguments against declared JSON schema."""
        if not tools:
            return True
        for t in tools:
            if t.name == tool_call.name:
                schema = t.parameters
                if Draft202012Validator is None:
                    return True
                try:
                    validator = Draft202012Validator(schema)
                    validator.validate(tool_call.arguments)
                    return True
                except Exception as e:
                    logger.warning(f"Tool call schema validation failed for '{tool_call.name}': {e}")
                    return False
        return True

    async def stream_with_resilience(
        self,
        req: ChatRequest,
        provider_name: Optional[str] = None,
        cancel: Optional[asyncio.Event] = None,
        idle_timeout: float = 120.0,
        status_listener: Optional[Callable[[str], None]] = None,
    ) -> AsyncIterator[LLMEvent]:
        """
        Dispatches request to requested provider or default.
        On failure, checks circuit breakers, retries, and executes explicit consent-based fallback.
        """
        active_status_listener = status_listener or getattr(self, "status_listener", None)
        prov_settings = self.settings.providers
        raw_primary = (
            provider_name
            or getattr(self, "_active_provider", None)
            or prov_settings.default_provider
        ).strip()

        link_primary = _parse_link_ref(raw_primary)
        if link_primary is not None:
            l_cid, l_model = link_primary
            primary_name = f"link:{l_cid}"
            if l_model:
                req.model = l_model
            else:
                req_link = _parse_link_ref(req.model)
                if req_link is not None and req_link[1]:
                    req.model = req_link[1]
        else:
            from src.providers.nim import VALIDATED_NVIDIA_TOOL_MODELS
            if (
                raw_primary in VALIDATED_NVIDIA_TOOL_MODELS
                or raw_primary.lower().startswith("nvidia/")
                or raw_primary.lower().startswith("moonshotai/")
                or raw_primary.lower().startswith("google/gemma")
                or "kimi" in raw_primary.lower()
                or "gemma" in raw_primary.lower()
                or "nemotron" in raw_primary.lower()
                or "muse-glimmer" in raw_primary.lower()
            ):
                primary_name = "nvidia"
                if not req.model or req.model in ("nvidia", "nemotron", "default"):
                    req.model = raw_primary if raw_primary not in ("nvidia", "nemotron", "default") else "nvidia/nemotron-3-ultra-550b-a55b"
            elif raw_primary.lower().startswith("gemini-") or raw_primary.lower() in ("gemini", "gemini-flash", "gemini-pro"):
                primary_name = "gemini"
                if not req.model or req.model in ("gemini", "default"):
                    req.model = raw_primary
            elif raw_primary.lower().startswith("claude-") or raw_primary.lower() in ("claude", "anthropic"):
                primary_name = "anthropic"
                if not req.model or req.model in ("claude", "anthropic", "default"):
                    req.model = raw_primary
            else:
                primary_name = raw_primary.lower()

        # Build candidate fallback order
        candidates = [primary_name]
        for f in prov_settings.fallback:
            f_norm = f.lower().strip()
            if f_norm not in candidates:
                candidates.append(f_norm)

        # Explicit opt-in expansion: only add all registered providers if residency & consent permit
        if prov_settings.data_residency != "local_only" and getattr(prov_settings, "allow_auto_fallback", False):
            for reg_name in sorted(self._providers.keys()):
                r_norm = reg_name.lower().strip()
                if r_norm not in candidates:
                    candidates.append(r_norm)

        last_error: Optional[Exception] = None

        from src.agent_config import is_loopback_endpoint

        for candidate_name in candidates:
            provider = self.get_provider(candidate_name)
            if not provider:
                continue

            _b_url = str(getattr(provider, "base_url", "")).lower()
            _is_local = is_loopback_endpoint(_b_url)
            # Check data residency restriction (permit loopback local connectors + ollama)
            if prov_settings.data_residency == "local_only" and candidate_name != "ollama" and not _is_local:
                logger.info(f"Skipping cloud provider '{candidate_name}' under data_residency=local_only")
                continue

            # Skip providers with no API key configured (avoid leaking auth errors for unconfigured providers)
            _provider_api_key = getattr(provider, "api_key", None)
            _placeholder_patterns = ("YOUR_", "_API_KEY_HERE", "sk-placeholder", "nvapi-YOUR")
            if (
                candidate_name not in ("ollama", "openai_compat")
                and not candidate_name.startswith("link:")
                and not _is_local
                and _provider_api_key is not None
                and (
                    not str(_provider_api_key).strip()
                    or any(pat in str(_provider_api_key) for pat in _placeholder_patterns)
                )
            ):
                logger.debug(f"Skipping provider '{candidate_name}': no valid API key configured.")
                continue

            breaker = self._circuit_breakers.get(candidate_name)
            if breaker and not breaker.can_attempt():
                logger.warning(f"Circuit breaker for provider '{candidate_name}' is OPEN. Trying next candidate.")
                continue

            # If falling back from primary, announce explicit banner and log audit event
            if candidate_name != primary_name:
                banner_msg = f"⚠️ Switched provider from '{primary_name}' to '{candidate_name}' (Data sent to {candidate_name})"
                try:
                    print(f"\n{banner_msg}\n")
                except UnicodeEncodeError:
                    print(f"\n[!] Switched provider from '{primary_name}' to '{candidate_name}' (Data sent to {candidate_name})\n")
                if self.fallback_listener:
                    self.fallback_listener(primary_name, candidate_name, banner_msg)

            # Adapt model for fallback candidate if needed
            cand_model = getattr(provider, "default_model", None) or req.model
            base_cand_req = ChatRequest(
                messages=req.messages,
                model=cand_model if candidate_name != primary_name else req.model,
                tools=req.tools,
                temperature=req.temperature,
                max_tokens=req.max_tokens,
                stream=req.stream,
                json_mode=req.json_mode,
                metadata=dict(req.metadata),
            )

            # Determine candidate models to attempt (supports fast-model fallback on stalled/queued NIM endpoints)
            models_to_try = [base_cand_req.model]
            if candidate_name == "nvidia":
                req_m_low = str(base_cand_req.model).lower()
                if "kimi" in req_m_low:
                    models_to_try = [
                        base_cand_req.model,
                        "nvidia/nemotron-3-ultra-550b-a55b",
                        "nvidia/nemotron-3.5-lightning-30b-a3b",
                    ]
                elif "550b" in req_m_low or base_cand_req.model == "nvidia/nemotron-3-ultra-550b-a55b":
                    models_to_try = [base_cand_req.model, "nvidia/nemotron-3.5-lightning-30b-a3b"]
            # Deduplicate while preserving order
            models_to_try = list(dict.fromkeys(models_to_try))

            candidate_success = False

            for m_idx, target_model in enumerate(models_to_try):
                if m_idx > 0:
                    fallback_msg = f"⚡ {models_to_try[m_idx - 1]} stalled/timed out; falling back to '{target_model}' on nvidia"
                    if active_status_listener:
                        active_status_listener(fallback_msg)
                    if self.fallback_listener:
                        self.fallback_listener(f"nvidia ({models_to_try[m_idx - 1]})", f"nvidia ({target_model})", fallback_msg)
                    logger.info(fallback_msg)

                cand_req = ChatRequest(
                    messages=base_cand_req.messages,
                    model=target_model,
                    tools=base_cand_req.tools,
                    temperature=base_cand_req.temperature,
                    max_tokens=base_cand_req.max_tokens,
                    stream=base_cand_req.stream,
                    json_mode=base_cand_req.json_mode,
                    metadata=dict(base_cand_req.metadata),
                )

                # Attempt stream with retries and per-chunk idle timeout
                has_next_model = m_idx < len(models_to_try) - 1
                retries = 1 if has_next_model else prov_settings.max_retries
                attempt = 0

                while attempt <= retries:
                    attempt += 1
                    try:
                        prompt_tok = 0
                        comp_tok = 0
                        stream_iter = provider.stream(cand_req, cancel=cancel).__aiter__()
                        got_first_event = False
                        got_content_output = False
                        first_token_cap = float(os.getenv("JULIUS_FIRST_TOKEN_TIMEOUT", "25")) if has_next_model else idle_timeout

                        while True:
                            step_wait = min(idle_timeout, first_token_cap) if not got_first_event else idle_timeout
                            try:
                                event = await asyncio.wait_for(stream_iter.__anext__(), timeout=step_wait)
                                got_first_event = True
                            except StopAsyncIteration:
                                break
                            except asyncio.TimeoutError:
                                raise asyncio.TimeoutError(
                                    f"No response chunk from '{candidate_name}' ({target_model}) for {step_wait:.0f}s"
                                )

                            if isinstance(event, (TextDelta, ReasoningDelta, ToolCallDelta, ToolCallDone, Finish)):
                                got_content_output = True

                            if isinstance(event, ProviderErrorEvent) and not got_content_output:
                                raise ProviderError(
                                    code=event.code or JUL_PROV_UNAVAILABLE,
                                    message=event.message or f"Provider error: {event.code}",
                                    retryable=event.retryable,
                                    provider=candidate_name,
                                )
                            elif isinstance(event, Usage):
                                prompt_tok = event.prompt_tokens
                                comp_tok = event.completion_tokens
                                if getattr(event, "cost_usd", 0.0) == 0.0:
                                    event.cost_usd = self.pricing.compute_cost(
                                        candidate_name, target_model, prompt_tok, comp_tok
                                    )
                            elif isinstance(event, ToolCallDone):
                                valid = self.validate_tool_arguments(event, req.tools)
                                if not valid:
                                    event.arguments["_schema_invalid"] = True

                            yield event

                        # Record success
                        if breaker:
                            breaker.record_success()
                        candidate_success = True
                        return

                    except Exception as exc:
                        last_error = exc
                        exc_str = str(exc).lower()
                        exc_type = type(exc).__name__.lower()
                        _cause = getattr(exc, "__cause__", None)

                        is_port_refused = (
                            isinstance(exc, ConnectionRefusedError)
                            or isinstance(_cause, ConnectionRefusedError)
                            or getattr(exc, "errno", None) in (_errno.ECONNREFUSED, 61, 111, 10061)
                            or getattr(_cause, "errno", None) in (_errno.ECONNREFUSED, 61, 111, 10061)
                            or "connection refused" in exc_str
                            or "actively refused" in exc_str
                            or "errno 61" in exc_str
                            or "errno 111" in exc_str
                            or "10061" in exc_str
                            or "cannot connect to host" in exc_str
                            or "clientconnectorerror" in exc_type
                        )
                        is_auth_error = "auth" in exc_str or "401" in exc_str or "403" in exc_str or "unauthorized" in exc_str
                        is_timeout = (
                            isinstance(exc, (asyncio.TimeoutError, TimeoutError))
                            or "timeout" in exc_str
                            or "timeout" in str(getattr(exc, "code", "")).lower()
                        )

                        is_retryable = getattr(exc, "retryable", False) or is_timeout or isinstance(exc, ConnectionError)

                        # On local port connection refused, failover immediately without wasting retry sleep
                        if is_port_refused:
                            logger.warning(
                                f"Port connection failed for '{candidate_name}' ({exc}). "
                                f"Instantly failing over to next candidate in cascade."
                            )
                            break

                        # On authentication error, failover immediately (retrying invalid key will never succeed)
                        if is_auth_error:
                            logger.warning(
                                f"Authentication failed for '{candidate_name}' ({exc}). "
                                f"Failing over to next candidate in cascade."
                            )
                            break

                        logger.warning(
                            f"Attempt {attempt}/{retries} on provider '{candidate_name}' ({target_model}) failed: {exc} "
                            f"(retryable={is_retryable})"
                        )
                        if active_status_listener and is_timeout and attempt <= retries:
                            active_status_listener(
                                f"No response from '{candidate_name}' for {idle_timeout:.0f}s — retrying ({attempt}/{retries})..."
                            )

                        if is_timeout and has_next_model:
                            logger.info(
                                f"Timeout on '{candidate_name}' ({target_model}); cascading to fallback model."
                            )
                            break

                        if attempt <= retries and is_retryable and (not cancel or not cancel.is_set()):
                            delay = min(2.0, (2 ** (attempt - 1)) * 0.5 + random.uniform(0.1, 0.3))
                            await asyncio.sleep(delay)
                        else:
                            break

                if candidate_success:
                    return

            # If all attempts for this candidate failed, trip breaker and move to next fallback
            if not candidate_success and breaker:
                breaker.record_failure()

        # If all candidates exhausted, raise provider error
        _last_err_clean = ""
        if last_error:
            _raw = str(last_error)
            import re as _re
            _last_err_clean = _re.sub(r'\{[^}]{0,300}\}', '', _raw).strip(' .:,')
            if not _last_err_clean:
                _last_err_clean = type(last_error).__name__
        _setup_cmd = "setup.bat" if os.name == "nt" else "./install.sh"
        _hint_msg = (
            f"No API keys are configured. Run {_setup_cmd} to set up your provider keys, "
            "or edit .env with your NVIDIA_API_KEY."
            if not _last_err_clean
            else f"Check your API key in .env, network connectivity, or run {_setup_cmd} to reconfigure."
        )
        raise ProviderError(
            code=JUL_PROV_UNAVAILABLE,
            message=(
                f"Unable to reach any configured AI provider. "
                + (f"Last attempt failed: {_last_err_clean}" if _last_err_clean else "No providers are configured with valid API keys.")
            ),
            hint=_hint_msg,
        )

    @property
    def is_initialized(self) -> bool:
        return True

    @property
    def is_logged_in(self) -> bool:
        return getattr(self, "_is_logged_in", True)

    @property
    def provider_name(self) -> str:
        if hasattr(self, "_active_provider") and self._active_provider:
            return self._active_provider
        settings = get_settings(self.workspace)
        if hasattr(settings, "active_provider") and settings.active_provider:
            return settings.active_provider
        return "nvidia"

    @property
    def active_provider(self) -> str:
        return self.provider_name

    @active_provider.setter
    def active_provider(self, val: str) -> None:
        self._active_provider = str(val).lower().strip()

    @property
    def provider_key(self) -> str:
        if hasattr(self, "_provider_key") and self._provider_key:
            return self._provider_key
        name = self.provider_name
        if "ollama" in name:
            return "ollama"
        return name

    @provider_key.setter
    def provider_key(self, val: str) -> None:
        self._provider_key = str(val).lower().strip()
        self.active_provider = val

    async def _call_cloud_api(
        self,
        prompt: str,
        timeout: Optional[float] = None,
        on_chunk: Optional[Callable[[str], None]] = None,
        **kwargs,
    ) -> Optional[LLMResponse]:
        return None

    async def _call_ollama_api(
        self,
        prompt: str,
        timeout: Optional[float] = None,
        on_chunk: Optional[Callable[[str], None]] = None,
        **kwargs,
    ) -> Optional[LLMResponse]:
        return None

    async def start_new_conversation(self) -> None:
        """Reset conversation context if applicable."""
        pass

    async def close(self) -> None:
        """Close provider sessions and terminate managed connector lifecycle processes."""
        for provider in self._providers.values():
            try:
                await provider.close()
            except Exception:
                pass
        for cid, proc in list(self._lifecycle_procs.items()):
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            self._lifecycle_procs.pop(cid, None)

    def save_session_log(self, path: str) -> None:
        """Compatibility no-op for session logging."""
        pass

    async def initialize(self, *args, **kwargs) -> None:
        """Compatibility for client initialization."""
        prov = None
        if args and isinstance(args[0], str):
            prov = args[0]
        elif "provider_name" in kwargs and kwargs["provider_name"]:
            prov = kwargs["provider_name"]
        elif "provider" in kwargs and kwargs["provider"]:
            prov = kwargs["provider"]

        if prov:
            prov_clean = str(prov).lower().strip()
            link_init = _parse_link_ref(str(prov))
            if link_init is not None:
                l_cid, l_model = link_init
                linked_prov = self._get_or_build_linked_provider(l_cid)
                if linked_prov is not None:
                    self._provider_key = f"link:{l_cid}"
                    self._active_provider = f"link:{l_cid}"
                    self._active_model = l_model or getattr(linked_prov, "default_model", "default")
                    self._is_logged_in = True
                    return
            if prov_clean == "lexi" or prov_clean.startswith("lexi"):
                self._ollama_model = "lexi"
                self._provider_key = "ollama"
                self._active_provider = f"ollama ({self._ollama_model})"
            elif prov_clean == "ollama" or prov_clean.startswith("ollama"):
                self._ollama_model = "default"
                self._provider_key = "ollama"
                self._active_provider = "ollama"
            elif (
                prov_clean.startswith("nvidia/")
                or prov_clean.startswith("moonshotai/")
                or prov_clean.startswith("google/")
                or ("kimi" in prov_clean and prov_clean.startswith("moonshotai/"))
                or "gemma" in prov_clean
                or "nemotron" in prov_clean
                or prov_clean in ("nvidia", "nemotron")
            ):
                self._provider_key = "nvidia"
                self._active_provider = "nvidia"
                self._active_model = prov
            else:
                cloud_keys = {
                    "nvidia": ["NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY"],
                    "nemotron": ["NVIDIA_API_KEY", "NVIDIA_NIM_API_KEY"],
                    "anthropic": ["ANTHROPIC_API_KEY"],
                    "claude": ["ANTHROPIC_API_KEY"],
                    "deepseek": ["DEEPSEEK_API_KEY"],
                    "chatgpt": ["OPENAI_API_KEY", "CHATGPT_API_KEY"],
                    "openai": ["OPENAI_API_KEY"],
                    "gemini": ["GEMINI_API_KEY"],
                    "grok": ["GROK_API_KEY", "XAI_API_KEY"],
                    "xai": ["XAI_API_KEY", "GROK_API_KEY"],
                    "kimi": ["KIMI_API_KEY", "MOONSHOT_API_KEY"],
                    "perplexity": ["PERPLEXITY_API_KEY"],
                }
                from src.security.secrets import get_secrets_manager
                sec_mgr = get_secrets_manager()
                has_key = True
                if prov_clean in cloud_keys:
                    has_key = any(os.getenv(k) or sec_mgr.get_secret(k) for k in cloud_keys[prov_clean])
                if not has_key and prov_clean != "nvidia":
                    self._provider_key = "nvidia"
                    self._active_provider = "nvidia"
                else:
                    self._provider_key = prov_clean
                    self._active_provider = prov_clean
        self._is_logged_in = True

    async def send_message(
        self,
        prompt: str,
        timeout: Optional[float] = None,
        retry_limit: int = 3,
        retry_backoff: float = 1.0,
        on_chunk: Optional[Callable[[str], None]] = None,
        on_thought: Optional[Callable[[str], None]] = None,
        image_path: Optional[str] = None,
        system_prompt: Optional[str] = None,
        cancel: Optional[asyncio.Event] = None,
        provider_name: Optional[str] = None,
        on_usage: Optional[Callable[[Usage], None]] = None,
        messages: Optional[List[ChatMessage]] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> LLMResponse:
        """
        High-level completion bridge method routing prompts through ProviderRouter.
        Collects streaming events and returns a structured LLMResponse.
        """
        if hasattr(self, "_call_cloud_api"):
            try:
                res = await self._call_cloud_api(prompt, timeout=timeout, on_chunk=on_chunk)
                if res is not None:
                    return res
            except Exception:
                raise
        if hasattr(self, "_call_ollama_api"):
            try:
                res = await self._call_ollama_api(prompt, timeout=timeout, on_chunk=on_chunk)
                if res is not None:
                    return res
            except Exception:
                raise
        settings = get_settings(self.workspace)
        raw_prov = (
            provider_name
            or getattr(self, "_active_provider", None)
            or getattr(settings, "active_provider", None)
            or getattr(settings.providers, "default_provider", "nvidia")
        ).strip()
        active_prov = "nvidia" if (not raw_prov or raw_prov.lower() == "default") else raw_prov

        link_active = _parse_link_ref(active_prov)
        if link_active is not None:
            l_cid, l_model = link_active
            active_prov = f"link:{l_cid}"
            target_provider = self.get_provider(active_prov)
            raw_m = l_model or getattr(self, "_active_model", None) or getattr(target_provider, "default_model", "default")
            raw_link_m = _parse_link_ref(str(raw_m))
            model_name = (raw_link_m[1] if raw_link_m and raw_link_m[1] else raw_m) or getattr(target_provider, "default_model", "default")
        else:
            from src.providers.nim import VALIDATED_NVIDIA_TOOL_MODELS
            is_nvidia_model = (
                active_prov in VALIDATED_NVIDIA_TOOL_MODELS
                or active_prov.lower().startswith("nvidia/")
                or active_prov.lower().startswith("moonshotai/")
                or active_prov.lower().startswith("google/gemma")
                or "kimi" in active_prov.lower()
                or "gemma" in active_prov.lower()
                or "nemotron" in active_prov.lower()
                or "muse-glimmer" in active_prov.lower()
                or active_prov.lower() in ("nvidia", "nemotron")
            )
            if is_nvidia_model:
                model_name = getattr(self, "_active_model", None) or active_prov
                if model_name.lower() in ("nvidia", "nemotron", "default"):
                    model_name = "moonshotai/kimi-k3.1-pro"
                active_prov = "nvidia"
                target_provider = self.get_provider("nvidia")
            elif active_prov.lower().startswith("gemini-"):
                model_name = getattr(self, "_active_model", None) or active_prov
                target_provider = self.get_provider("gemini")
                active_prov = "gemini"
            elif active_prov.lower().startswith("claude-"):
                model_name = getattr(self, "_active_model", None) or active_prov
                target_provider = self.get_provider("anthropic")
                active_prov = "anthropic"
            else:
                target_provider = self.get_provider(active_prov.lower())
                model_name = getattr(self, "_active_model", None) or getattr(target_provider, "default_model", "default")

        outbound_messages: List[ChatMessage] = []
        if messages:
            has_sys = any(m.role == "system" for m in messages)
            if system_prompt and not has_sys:
                outbound_messages.append(ChatMessage(role="system", content=system_prompt))
            for idx, m in enumerate(messages):
                meta = dict(m.metadata or {})
                if image_path and m.role == "user" and idx == len(messages) - 1 and "image_path" not in meta:
                    meta["image_path"] = str(image_path)
                outbound_messages.append(
                    ChatMessage(
                        role=m.role,
                        content=m.content,
                        name=m.name,
                        tool_calls=m.tool_calls,
                        tool_call_id=m.tool_call_id,
                        metadata=meta,
                    )
                )
        else:
            if system_prompt:
                outbound_messages.append(ChatMessage(role="system", content=system_prompt))

            msg_meta: Dict[str, Any] = {}
            if image_path:
                msg_meta["image_path"] = str(image_path)
            outbound_messages.append(ChatMessage(role="user", content=prompt, metadata=msg_meta))

        req = ChatRequest(
            messages=outbound_messages,
            model=model_name,
            stream=True,
            metadata=dict(metadata or {}),
        )

        full_text: List[str] = []
        reasoning_text: List[str] = []
        collected_tool_calls: List[ToolCallDone] = []
        last_provider = active_prov
        last_usage: Optional[Usage] = None

        async def _stream_collector() -> None:
            nonlocal last_provider, last_usage
            # Provide generous idle timeout for cold-start / queued / heavy-thinking models
            if active_prov in ("gemini", "anthropic", "deepseek", "nvidia") or active_prov.startswith("link:"):
                idle_t = max(180.0, timeout or 180.0)
            else:
                idle_t = timeout or 60.0
            async for event in self.stream_with_resilience(
                req,
                provider_name=active_prov,
                cancel=cancel,
                idle_timeout=idle_t,
                status_listener=self.status_listener,
            ):
                if isinstance(event, TextDelta):
                    full_text.append(event.text)
                    if on_chunk:
                        try:
                            on_chunk(event.text)
                        except Exception:
                            pass
                elif isinstance(event, ReasoningDelta):
                    reasoning_text.append(event.reasoning)
                    if on_thought and event.reasoning:
                        try:
                            on_thought(event.reasoning)
                        except Exception:
                            pass
                elif isinstance(event, ToolCallDone):
                    collected_tool_calls.append(event)
                elif isinstance(event, Usage):
                    prev_p = int(getattr(last_usage, "prompt_tokens", 0) or 0) if last_usage else 0
                    prev_c = int(getattr(last_usage, "completion_tokens", 0) or 0) if last_usage else 0
                    prev_cr = int(getattr(last_usage, "cache_read_tokens", 0) or 0) if last_usage else 0
                    prev_cc = int(getattr(last_usage, "cache_creation_tokens", 0) or 0) if last_usage else 0
                    merged_p = event.prompt_tokens if event.prompt_tokens > 0 else prev_p
                    merged_c = max(prev_c, event.completion_tokens) if event.completion_tokens > 0 else prev_c
                    merged_cr = max(prev_cr, int(getattr(event, "cache_read_tokens", 0) or 0))
                    merged_cc = max(prev_cc, int(getattr(event, "cache_creation_tokens", 0) or 0))
                    merged_total = event.total_tokens if event.total_tokens >= (merged_p + merged_c) else (merged_p + merged_c)
                    merged_cost = float(getattr(event, "cost_usd", 0.0) or 0.0)
                    if merged_cost == 0.0 and last_usage is not None:
                        merged_cost = float(getattr(last_usage, "cost_usd", 0.0) or 0.0)
                    merged_usage = Usage(
                        prompt_tokens=merged_p,
                        completion_tokens=merged_c,
                        total_tokens=merged_total,
                        cost_usd=merged_cost,
                        is_estimated=bool(getattr(event, "is_estimated", False)),
                        cache_read_tokens=merged_cr,
                        cache_creation_tokens=merged_cc,
                    )
                    last_usage = merged_usage
                    if on_usage:
                        try:
                            on_usage(merged_usage)
                        except Exception:
                            pass
                elif isinstance(event, ProviderErrorEvent):
                    raise ProviderError(
                        code=JUL_PROV_UNAVAILABLE,
                        message=event.message,
                        retryable=event.retryable,
                    )

        outer_ceiling = max(timeout, 300.0) if timeout is not None else 300.0
        try:
            await asyncio.wait_for(_stream_collector(), timeout=outer_ceiling)
        except asyncio.TimeoutError:
            raw = "".join(full_text)
            return LLMResponse(
                raw_text=raw,
                text=raw,
                reasoning="".join(reasoning_text),
                provider=last_provider,
                error=f"Request timed out after {outer_ceiling:.0f} seconds",
                success=False,
            )
        except Exception as exc:
            raw = "".join(full_text)
            return LLMResponse(
                raw_text=raw,
                text=raw,
                reasoning="".join(reasoning_text),
                provider=last_provider,
                error=str(exc),
                success=False,
            )

        raw = "".join(full_text)
        reasoning_str = "".join(reasoning_text)
        extracted_json = self._extract_json(raw) if raw.strip() else (self._extract_json(reasoning_str) if reasoning_str else None)
        if extracted_json is None and collected_tool_calls:
            if len(collected_tool_calls) == 1:
                tc = collected_tool_calls[0]
                extracted_json = {
                    "thought": reasoning_str[:400].strip() if reasoning_str.strip() else f"Executing {tc.name}",
                    "action": tc.name,
                    "args": tc.arguments if isinstance(tc.arguments, dict) else {},
                }
            else:
                extracted_json = {
                    "thought": reasoning_str[:400].strip() if reasoning_str.strip() else "Executing tool batch",
                    "actions": [
                        {
                            "id": tc.id or f"tc_{i}",
                            "action": tc.name,
                            "args": tc.arguments if isinstance(tc.arguments, dict) else {},
                        }
                        for i, tc in enumerate(collected_tool_calls, 1)
                    ],
                    "mode": "sequential",
                }

        has_output_payload = bool(raw or reasoning_str or collected_tool_calls)
        if last_usage is None or (
            getattr(last_usage, "prompt_tokens", 0) <= 0
            and getattr(last_usage, "completion_tokens", 0) <= 0
        ):
            fallback_prompt = max(1, estimate_messages_tokens(outbound_messages, req.tools, model=model_name))
            comp_blob = raw + reasoning_str + (
                json.dumps([{"name": tc.name, "arguments": tc.arguments} for tc in collected_tool_calls], default=str)
                if collected_tool_calls
                else ""
            )
            fallback_comp = max(1, estimate_text_tokens(comp_blob, model=model_name)) if has_output_payload else 0
            last_usage = Usage(
                prompt_tokens=fallback_prompt,
                completion_tokens=fallback_comp,
                total_tokens=fallback_prompt + fallback_comp,
                cost_usd=self.pricing.compute_cost(last_provider, model_name, fallback_prompt, fallback_comp),
                is_estimated=True,
            )
        else:
            p_val = int(getattr(last_usage, "prompt_tokens", 0) or 0)
            c_val = int(getattr(last_usage, "completion_tokens", 0) or 0)
            est_flag = bool(getattr(last_usage, "is_estimated", False))
            if p_val <= 0:
                p_val = max(1, estimate_messages_tokens(outbound_messages, req.tools, model=model_name))
                est_flag = True
            if c_val <= 0 and has_output_payload:
                comp_blob = raw + reasoning_str + (
                    json.dumps([{"name": tc.name, "arguments": tc.arguments} for tc in collected_tool_calls], default=str)
                    if collected_tool_calls
                    else ""
                )
                c_val = max(1, estimate_text_tokens(comp_blob, model=model_name))
                est_flag = True
            t_val = int(getattr(last_usage, "total_tokens", 0) or 0)
            if t_val < p_val + c_val or est_flag:
                t_val = p_val + c_val
            cost_val = float(getattr(last_usage, "cost_usd", 0.0) or 0.0)
            if cost_val == 0.0:
                cost_val = self.pricing.compute_cost(last_provider, model_name, p_val, c_val)
            last_usage = Usage(
                prompt_tokens=p_val,
                completion_tokens=c_val,
                total_tokens=t_val,
                cost_usd=cost_val,
                is_estimated=est_flag,
                cache_read_tokens=int(getattr(last_usage, "cache_read_tokens", 0) or 0),
                cache_creation_tokens=int(getattr(last_usage, "cache_creation_tokens", 0) or 0),
            )

        return LLMResponse(
            raw_text=raw,
            text=raw,
            reasoning=reasoning_str,
            provider=last_provider,
            parsed_json=extracted_json,
            success=True,
            usage=last_usage,
        )

    @staticmethod
    def _extract_json(text: str) -> Optional[Dict[str, Any]]:
        """
        Extract a JSON object from the LLM's response text.

        Prioritizes the LAST valid action JSON block found, strictly ignoring
        thinking blocks (<think>, <thought>, <reasoning>) and outer commentary.
        """
        if not text:
            return None
        clean = re.sub(r'<think>.*?</think>', '', text, flags=re.DOTALL)
        clean = re.sub(r'<thought>.*?</thought>', '', clean, flags=re.DOTALL)
        clean = re.sub(r'<reasoning>.*?</reasoning>', '', clean, flags=re.DOTALL)
        clean = re.sub(r'^(?:Thinking Process|Thought):\s*.*?(?=(?:\r?\n){2}(?:```|{)|\Z)', '', clean, flags=re.DOTALL | re.IGNORECASE)
        clean = clean.strip()

        try:
            from src.agent_prompts import attempt_json_fix
        except ImportError:
            attempt_json_fix = lambda s: None

        # Strategy 1: fenced json block (take the last valid one)
        json_matches = list(re.finditer(r'```(?:json)?\s*\n?(.*?)\n?```', clean, re.DOTALL))
        for match in reversed(json_matches):
            try:
                parsed = json.loads(match.group(1).strip())
                if isinstance(parsed, dict):
                    return parsed
            except (json.JSONDecodeError, ValueError):
                fixed = attempt_json_fix(match.group(1).strip())
                if fixed and isinstance(fixed, dict):
                    return fixed

        # Strategy 2: naked JSON object { ... }
        naked_matches = list(re.finditer(r'(\{[\s\S]*\})', clean))
        for match in reversed(naked_matches):
            try:
                parsed = json.loads(match.group(1).strip())
                if isinstance(parsed, dict):
                    return parsed
            except (json.JSONDecodeError, ValueError):
                fixed = attempt_json_fix(match.group(1).strip())
                if fixed and isinstance(fixed, dict):
                    return fixed

        return None

    async def attempt_auto_recovery(
        self,
        prompt: str,
        on_chunk: Optional[Callable[[str], None]] = None,
        on_thought: Optional[Callable[[str], None]] = None,
        system_prompt: Optional[str] = None,
        timeout: Optional[float] = 90.0,
        cancel: Optional[asyncio.Event] = None,
    ) -> LLMResponse:
        """
        Residency-aware emergency recovery across explicitly permitted fallback providers.
        Strictly respects data_residency='local_only' and configured fallback order.
        """
        prov_settings = getattr(self.settings, "providers", None) or get_settings(self.workspace).providers
        candidates: List[str] = []
        for f in getattr(prov_settings, "fallback", []) or []:
            f_norm = str(f).lower().strip()
            if f_norm and f_norm not in candidates:
                candidates.append(f_norm)
        if prov_settings.data_residency != "local_only" and getattr(prov_settings, "allow_auto_fallback", False):
            for reg_name in self._providers.keys():
                r_norm = reg_name.lower().strip()
                if r_norm not in candidates:
                    candidates.append(r_norm)

        from src.agent_config import is_loopback_endpoint

        _placeholder_patterns = ("YOUR_", "_API_KEY_HERE", "sk-placeholder", "nvapi-YOUR")
        for prov_name in candidates:
            prov = self.get_provider(prov_name)
            if prov is None:
                continue
            _provider_api_key = getattr(prov, "api_key", None)
            _b_url = str(getattr(prov, "base_url", "")).lower()
            _is_local = is_loopback_endpoint(_b_url)
            if prov_settings.data_residency == "local_only" and prov_name != "ollama" and not _is_local:
                logger.info(f"Skipping cloud provider '{prov_name}' during recovery under data_residency=local_only")
                continue
            if (
                prov_name not in ("ollama", "openai_compat")
                and not prov_name.startswith("link:")
                and not _is_local
                and _provider_api_key is not None
                and (
                    not str(_provider_api_key).strip()
                    or any(pat in str(_provider_api_key) for pat in _placeholder_patterns)
                )
            ):
                continue

            try:
                logger.info(f"Attempting recovery with configured fallback provider: {prov_name}")
                resp = await self.send_message(
                    prompt,
                    on_chunk=on_chunk,
                    on_thought=on_thought,
                    system_prompt=system_prompt,
                    timeout=timeout,
                    cancel=cancel,
                    provider_name=prov_name,
                )
                if resp.success and (resp.text or resp.raw_text):
                    logger.info(f"Recovery SUCCEEDED with provider: {prov_name}")
                    return resp
            except Exception as e:
                logger.warning(f"Recovery candidate '{prov_name}' failed: {e}")
        return LLMResponse(
            raw_text="",
            text="",
            reasoning="",
            provider="unknown",
            error="All permitted recovery attempts exhausted.",
            success=False,
        )

    async def send_message_with_image(
        self,
        prompt: str,
        image_path: str,
        timeout: Optional[float] = None,
        on_chunk: Optional[Callable[[str], None]] = None,
        on_thought: Optional[Callable[[str], None]] = None,
        on_usage: Optional[Callable[[Any], None]] = None,
        system_prompt: Optional[str] = None,
    ) -> LLMResponse:
        """Send a multimodal prompt with an image."""
        return await self.send_message(
            prompt,
            image_path=image_path,
            timeout=timeout,
            on_chunk=on_chunk,
            on_thought=on_thought,
            on_usage=on_usage,
            system_prompt=system_prompt,
        )


    def get_max_context_tokens(self, provider_or_model: Optional[str] = None) -> int:
        """Return max context window tokens dynamically for the active or specified model/provider."""
        raw_target = (
            provider_or_model
            or getattr(self, "_active_model", None)
            or getattr(self, "_active_provider", "")
            or ""
        ).strip()
        low = raw_target.lower()
        # Strip explicit [1m] window tag if present
        if "[1m]" in low:
            return 1_000_000

        # Check linked connector manifest for an explicit per-model or provider max_context,
        # without letting a stale 200K manifest default cap a 1M-capable model downward.
        connector_model_ctx: Optional[int] = None
        connector_provider_ctx: Optional[int] = None
        link_ref = _parse_link_ref(raw_target) if raw_target else None
        if link_ref is not None:
            cid, l_model = link_ref
            try:
                from src.agent_config import load_installed_connectors, normalize_provider_spec
                rec = load_installed_connectors(enabled_only=True).get(cid)
                if rec:
                    prov_spec = normalize_provider_spec(rec.get("manifest") or {}) or {}
                    for m_entry in (prov_spec.get("models") or []):
                        if isinstance(m_entry, dict):
                            m_id = str(m_entry.get("id") or "").lower()
                            if l_model and m_id == l_model.lower():
                                m_ctx = m_entry.get("max_context")
                                if isinstance(m_ctx, int) and m_ctx > 0:
                                    connector_model_ctx = m_ctx
                    p_ctx = prov_spec.get("max_context")
                    if isinstance(p_ctx, int) and p_ctx > 0:
                        connector_provider_ctx = p_ctx
            except Exception:
                pass

        # Model-specific context windows (1M-capable models first)
        if any(
            k in low
            for k in (
                "kimi-k3",
                "kimi-k2",
                "gemini-",
                "gpt-4.1",
                "llama-4",
                "claude-opus-4",
                "claude-sonnet-4",
                "-1m",
                ":1m",
            )
        ):
            return max(1_000_000, connector_model_ctx or 0)
        if connector_model_ctx is not None:
            return connector_model_ctx
        if any(k in low for k in ("o1", "o3", "o4", "gpt-5")):
            return 200_000
        if "gpt-4o" in low:
            return 128_000
        if any(k in low for k in ("nemotron", "gemma-4", "llama-3.1", "llama-3.2", "llama-3.3", "grok-")):
            return 131_072
        if "deepseek-reasoner" in low or "deepseek-r1" in low or "deepseek-v3" in low:
            return 128_000
        if "deepseek" in low:
            return 64_000
        if "sonar" in low or "perplexity" in low:
            return 127_072
        if low.startswith("claude-") or low in ("claude", "anthropic"):
            return 200_000

        if connector_provider_ctx is not None:
            return connector_provider_ctx

        if raw_target:
            prov = self.get_provider(raw_target)
            if prov is not None and hasattr(prov, "capabilities"):
                try:
                    caps = prov.capabilities()
                    max_ctx = getattr(caps, "max_context", 0)
                    if isinstance(max_ctx, int) and max_ctx > 0:
                        return max_ctx
                except Exception:
                    pass
        return 131_072


# Export canonical alias per PROJECT.md interface contract
ProviderRouter = LLMRouter


