"""Canonical token counting, prompt budgeting, and dynamic context ceiling service.

Single source of truth imported across ProviderRouter, WebAgent, SessionState,
AgentIPC, and WebSocket handlers — eliminating hardcoded context constants.
"""
from __future__ import annotations

import inspect
import json
import re
from typing import Any, List, Optional

from src.constants.defaults import DEFAULT_MAX_CONTEXT_TOKENS

try:
    import tiktoken  # type: ignore
except ImportError:  # pragma: no cover
    tiktoken = None  # type: ignore

_TOKEN_SEG_RE = re.compile(r"\S+\s*")
_TIKTOKEN_CACHE: dict[str, Any] = {}


def _get_tiktoken_encoder(model: Optional[str] = None) -> Any:
    if tiktoken is None:
        return None
    cache_key = (model or "cl100k_base").lower()
    if cache_key in _TIKTOKEN_CACHE:
        return _TIKTOKEN_CACHE[cache_key]
    enc = None
    try:
        if model:
            enc = tiktoken.encoding_for_model(model)
        else:
            enc = tiktoken.get_encoding("cl100k_base")
    except Exception:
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
    messages: List[Any],
    tools: Optional[List[Any]] = None,
    model: Optional[str] = None,
) -> int:
    """Estimate total prompt tokens across serialized chat messages and optional tool schemas."""
    total = 0
    for msg in messages:
        total += 4
        if getattr(msg, "role", None):
            total += estimate_text_tokens(msg.role, model=model)
        if getattr(msg, "content", None):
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


class TokenService:
    """Unified token estimation and model context window resolution service."""

    @staticmethod
    def estimate_text(text: Optional[str], model: Optional[str] = None) -> int:
        return estimate_text_tokens(text, model=model)

    @staticmethod
    def estimate_messages(
        messages: List[Any],
        tools: Optional[List[Any]] = None,
        model: Optional[str] = None,
    ) -> int:
        return estimate_messages_tokens(messages, tools=tools, model=model)

    @staticmethod
    def resolve_max_context_tokens(
        provider_or_model: Optional[str] = None,
        *,
        client: Any = None,
        router: Any = None,
        agent: Any = None,
        fallback: int = DEFAULT_MAX_CONTEXT_TOKENS,
    ) -> int:
        """Resolve context ceiling dynamically from agent/client/router/connector capabilities."""
        sources: list[Any] = []
        if agent is not None:
            for attr in ("client", "router"):
                src = getattr(agent, attr, None)
                if src is not None:
                    sources.append(src)
        if client is not None:
            sources.append(client)
        if router is not None:
            sources.append(router)

        target = provider_or_model
        if not target and agent is not None:
            r = getattr(agent, "router", None)
            cfg = getattr(agent, "config", None)
            target = (
                getattr(r, "_active_model", None)
                or getattr(cfg, "provider", None)
                or getattr(r, "_active_provider", None)
            )

        for source in sources:
            fn = getattr(source, "get_max_context_tokens", None)
            if callable(fn) and not inspect.iscoroutinefunction(fn):
                try:
                    raw = fn(target)
                    if inspect.isawaitable(raw):
                        if inspect.iscoroutine(raw):
                            raw.close()
                        continue
                    val = int(raw)
                    if val > 0:
                        return val
                except Exception:
                    pass

        # If agent wasn't passed or sources had no router, inspect linked connector manifest
        if target and str(target).startswith("link:"):
            try:
                from src.connectors.manager import load_installed_connectors, normalize_provider_spec

                body = str(target)[5:]
                if "/" in body:
                    cid, model_id = body.split("/", 1)
                else:
                    cid, model_id = body, ""
                rec = load_installed_connectors(enabled_only=True).get(cid)
                if rec:
                    manifest = rec.get("manifest") or {}
                    spec = normalize_provider_spec(manifest) or {}
                    for m_entry in spec.get("models") or []:
                        if isinstance(m_entry, dict) and str(m_entry.get("id") or "") == model_id:
                            m_ctx = int(m_entry.get("max_context") or 0)
                            if m_ctx > 0:
                                return m_ctx
                    p_ctx = int(spec.get("max_context") or manifest.get("max_context") or 0)
                    if p_ctx > 0:
                        return p_ctx
            except Exception:
                pass

        return int(fallback) if fallback > 0 else DEFAULT_MAX_CONTEXT_TOKENS

    @staticmethod
    def build_usage_payload(
        *,
        context_tokens: int,
        output_tokens: int,
        total_tokens: int,
        cost_usd: float,
        estimated: bool,
        max_context_tokens: int,
    ) -> dict[str, Any]:
        """Build canonical usage payload shared across TUI IPC and Web UI."""
        safe_max = max(1, int(max_context_tokens or DEFAULT_MAX_CONTEXT_TOKENS))
        safe_ctx = max(0, int(context_tokens or 0))
        pct = min(100.0, round((safe_ctx / safe_max) * 100.0, 2))
        return {
            "context_tokens": safe_ctx,
            "turn_output_tokens": max(0, int(output_tokens or 0)),
            "total_tokens": max(0, int(total_tokens or 0)),
            "cost_usd": float(cost_usd or 0.0),
            "estimated": bool(estimated),
            "max_context_tokens": safe_max,
            "context_percent": pct,
        }
