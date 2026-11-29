"""
Official Anthropic Messages API Adapter (WS1.2).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
from typing import Any, AsyncIterator, Dict, List, Optional

import aiohttp

from src.errors import (
    JUL_PROV_AUTH_FAILED,
    JUL_PROV_BAD_REQUEST,
    JUL_PROV_RATE_LIMITED,
    JUL_PROV_TIMEOUT,
    JUL_PROV_UNAVAILABLE,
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
    ReasoningDelta,
    TextDelta,
    ToolCallDelta,
    ToolCallDone,
    Usage,
)

logger = logging.getLogger(__name__)


class AnthropicProvider(LLMProvider):
    """Official Anthropic Messages & compatible endpoints API adapter."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        provider_name: str = "anthropic",
        custom_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self._name = (provider_name or "anthropic").strip() or "anthropic"
        self.custom_headers: Dict[str, str] = dict(custom_headers or {})
        raw_url = (base_url or os.getenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com/v1")).rstrip("/")
        if not raw_url.endswith("/v1"):
            raw_url = f"{raw_url}/v1"
        self.base_url = raw_url

        raw_key = api_key or os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN", "")
        if not raw_key and ("127.0.0.1" in self.base_url or "localhost" in self.base_url or "::1" in self.base_url):
            raw_key = "test"
        self.api_key = raw_key

        resolved_model = model or os.getenv("ANTHROPIC_MODEL", "claude-3-5-sonnet-20241022")
        if "[" in resolved_model and resolved_model.endswith("]"):
            resolved_model = resolved_model.split("[")[0]
        self.default_model = resolved_model
        self._capabilities = ProviderCapabilities(
            tools=True,
            parallel_tools=True,
            vision=True,
            json_mode=True,
            reasoning=True,
            max_context=200_000,
            streams_usage=True,
            supports_system_prompt=True,
        )
        self._session: Optional[aiohttp.ClientSession] = None

    @property
    def name(self) -> str:
        return self._name

    def capabilities(self) -> ProviderCapabilities:
        return self._capabilities

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            # Generous timeout for long streaming LLM generation (600s total, 180s socket read)
            self._session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=600, connect=20, sock_read=180))
        return self._session

    def _convert_messages(self, req: ChatRequest) -> tuple[Optional[str], List[Dict[str, Any]]]:
        """Extract system prompt and convert messages to Anthropic format."""
        system_prompt: Optional[str] = None
        converted: List[Dict[str, Any]] = []

        for m in req.messages:
            if m.role == "system":
                system_prompt = (system_prompt + "\n" + m.content) if system_prompt else m.content
            elif m.role == "tool":
                converted.append({
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": m.tool_call_id or "tool_call_0",
                            "content": m.content,
                        }
                    ],
                })
            elif m.role == "assistant" and m.tool_calls:
                content_blocks: List[Dict[str, Any]] = []
                if m.content:
                    content_blocks.append({"type": "text", "text": m.content})
                for tc in m.tool_calls:
                    content_blocks.append({
                        "type": "tool_use",
                        "id": tc.id,
                        "name": tc.name,
                        "input": tc.arguments,
                    })
                converted.append({"role": "assistant", "content": content_blocks})
            else:
                img_path = m.metadata.get("image_path") if m.metadata else None
                if img_path and os.path.isfile(img_path) and m.role == "user":
                    try:
                        ext = os.path.splitext(img_path)[1].lower()
                        media_type = "image/png" if ext == ".png" else "image/jpeg" if ext in (".jpg", ".jpeg") else "image/webp" if ext == ".webp" else "image/gif" if ext == ".gif" else "image/png"
                        with open(img_path, "rb") as f:
                            b64_data = base64.b64encode(f.read()).decode("utf-8")
                        converted.append({
                            "role": "user",
                            "content": [
                                {
                                    "type": "image",
                                    "source": {
                                        "type": "base64",
                                        "media_type": media_type,
                                        "data": b64_data,
                                    },
                                },
                                {"type": "text", "text": m.content or "Please analyze this image."},
                            ],
                        })
                    except Exception:
                        converted.append({"role": m.role, "content": m.content})
                else:
                    converted.append({"role": m.role, "content": m.content})

        return system_prompt, converted

    async def stream(
        self,
        req: ChatRequest,
        *,
        cancel: Optional[asyncio.Event] = None,
    ) -> AsyncIterator[LLMEvent]:
        session = await self._get_session()
        url = f"{self.base_url}/messages"

        system_prompt, messages = self._convert_messages(req)

        headers = {
            "x-api-key": self.api_key,
            "authorization": f"Bearer {self.api_key}",
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
            "accept": "text/event-stream",
            **self.custom_headers,
        }

        req_model = req.model or self.default_model
        if "[" in req_model and req_model.endswith("]"):
            req_model = req_model.split("[")[0]
        if req_model.lower() in ("claude", "anthropic", "default"):
            req_model = self.default_model

        payload: Dict[str, Any] = {
            "model": req_model,
            "messages": messages,
            "max_tokens": req.max_tokens or 4096,
            "stream": True,
            "temperature": req.temperature,
        }
        if system_prompt:
            payload["system"] = system_prompt

        if req.tools and self._capabilities.tools:
            payload["tools"] = [
                {
                    "name": t.name,
                    "description": t.description,
                    "input_schema": t.parameters,
                }
                for t in req.tools
            ]

        try:
            async with session.post(url, headers=headers, json=payload) as resp:
                if resp.status in (401, 403):
                    body = await resp.text()
                    raise ProviderError(
                        code=JUL_PROV_AUTH_FAILED,
                        message=f"Anthropic authentication failed: {body[:200]}",
                        hint="Check your ANTHROPIC_API_KEY in ~/.julius/config.toml or environment.",
                        provider=self.name,
                    )
                elif resp.status == 429:
                    body = await resp.text()
                    raise ProviderError(
                        code=JUL_PROV_RATE_LIMITED,
                        message=f"Anthropic rate limited: {body[:200]}",
                        retryable=True,
                        provider=self.name,
                    )
                elif resp.status >= 500:
                    body = await resp.text()
                    raise ProviderError(
                        code=JUL_PROV_UNAVAILABLE,
                        message=f"Anthropic server error ({resp.status}): {body[:200]}",
                        retryable=True,
                        provider=self.name,
                    )
                elif resp.status >= 400:
                    body = await resp.text()
                    raise ProviderError(
                        code=JUL_PROV_BAD_REQUEST,
                        message=f"Anthropic bad request: {body[:200]}",
                        provider=self.name,
                    )

                active_tool_id = ""
                active_tool_name = ""
                active_tool_input = ""
                prompt_tok = 0
                comp_tok = 0
                cache_read_tok = 0
                cache_create_tok = 0

                async for chunk in self._iter_sse_payloads(resp.content, cancel=cancel):
                    if cancel and cancel.is_set():
                        yield Finish(reason="cancelled")
                        break

                    event_type = chunk.get("type")

                    if event_type == "error":
                        err_obj = chunk.get("error", {})
                        err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                        err_type = str(err_obj.get("type", "")).lower() if isinstance(err_obj, dict) else ""
                        retryable = any(
                            kw in err_msg.lower() or kw in err_type
                            for kw in ("rate_limit", "overloaded", "capacity", "resource_exhausted", "429", "503")
                        )
                        raise ProviderError(
                            code=JUL_PROV_RATE_LIMITED if retryable else JUL_PROV_UNAVAILABLE,
                            message=f"{self.name} stream error: {err_msg[:300]}",
                            retryable=retryable,
                            provider=self.name,
                        )

                    elif event_type == "message_start":
                        msg_info = chunk.get("message", {})
                        usage = msg_info.get("usage", {})
                        cache_read_tok = int(usage.get("cache_read_input_tokens", 0) or 0)
                        cache_create_tok = int(usage.get("cache_creation_input_tokens", 0) or 0)
                        prompt_tok = (
                            int(usage.get("input_tokens", 0) or 0)
                            + cache_read_tok
                            + cache_create_tok
                        )
                        if prompt_tok > 0:
                            yield Usage(
                                prompt_tokens=prompt_tok,
                                completion_tokens=comp_tok,
                                total_tokens=prompt_tok + comp_tok,
                                is_estimated=False,
                                cache_read_tokens=cache_read_tok,
                                cache_creation_tokens=cache_create_tok,
                            )

                    elif event_type == "content_block_start":
                        block = chunk.get("content_block", {})
                        if block.get("type") == "tool_use":
                            active_tool_id = block.get("id", "")
                            active_tool_name = block.get("name", "")
                            active_tool_input = ""

                    elif event_type == "content_block_delta":
                        delta = chunk.get("delta", {})
                        d_type = delta.get("type")
                        if d_type == "text_delta":
                            yield TextDelta(text=delta.get("text", ""))
                        elif d_type == "thinking_delta":
                            yield ReasoningDelta(reasoning=delta.get("thinking", ""))
                        elif d_type == "input_json_delta":
                            partial = delta.get("partial_json", "")
                            active_tool_input += partial
                            yield ToolCallDelta(
                                id=active_tool_id,
                                name=active_tool_name,
                                arguments_delta=partial,
                            )

                    elif event_type == "content_block_stop":
                        if active_tool_name:
                            try:
                                args = json.loads(active_tool_input) if active_tool_input else {}
                            except Exception:
                                args = {"raw": active_tool_input}
                            yield ToolCallDone(
                                id=active_tool_id,
                                name=active_tool_name,
                                arguments=args,
                            )
                            active_tool_id = ""
                            active_tool_name = ""
                            active_tool_input = ""

                    elif event_type == "message_delta":
                        usage = chunk.get("usage", {})
                        if isinstance(usage, dict) and usage:
                            delta_in = usage.get("input_tokens")
                            has_cache = ("cache_read_input_tokens" in usage) or ("cache_creation_input_tokens" in usage)
                            if (isinstance(delta_in, int) and delta_in >= 0 and (delta_in > 0 or has_cache)):
                                cr = int(usage.get("cache_read_input_tokens", cache_read_tok) or 0)
                                cc = int(usage.get("cache_creation_input_tokens", cache_create_tok) or 0)
                                cache_read_tok = cr
                                cache_create_tok = cc
                                prompt_tok = max(prompt_tok, delta_in + cache_read_tok + cache_create_tok)
                            comp_tok = int(usage.get("output_tokens", comp_tok) or comp_tok)
                            yield Usage(
                                prompt_tokens=prompt_tok,
                                completion_tokens=comp_tok,
                                total_tokens=prompt_tok + comp_tok,
                                is_estimated=False,
                                cache_read_tokens=cache_read_tok,
                                cache_creation_tokens=cache_create_tok,
                            )
                        stop_reason = chunk.get("delta", {}).get("stop_reason")
                        if stop_reason:
                            yield Finish(reason=stop_reason)

        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise ProviderError(
                code=JUL_PROV_TIMEOUT if isinstance(exc, asyncio.TimeoutError) else JUL_PROV_UNAVAILABLE,
                message=f"Network error contacting Anthropic: {exc}",
                retryable=True,
                provider=self.name,
            ) from exc

    async def _iter_sse_payloads(
        self,
        content: Any,
        cancel: Optional[asyncio.Event] = None,
    ) -> AsyncIterator[Dict[str, Any]]:
        """Yield parsed JSON SSE payloads via unbounded iter_any() chunk buffering."""
        sse_buffer = ""
        async for raw_chunk in content.iter_any():
            if cancel and cancel.is_set():
                return
            if not raw_chunk:
                continue
            sse_buffer += raw_chunk.decode("utf-8", errors="replace")
            while "\n" in sse_buffer:
                line_raw, sse_buffer = sse_buffer.split("\n", 1)
                line = line_raw.strip()
                if not line or line.startswith(":") or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    return
                try:
                    payload = json.loads(data_str)
                    if isinstance(payload, dict):
                        yield payload
                except Exception:
                    continue

        trailing = sse_buffer.strip()
        if trailing.startswith("data:"):
            data_str = trailing[5:].strip()
            if data_str and data_str != "[DONE]":
                try:
                    payload = json.loads(data_str)
                    if isinstance(payload, dict):
                        yield payload
                except Exception:
                    pass

    async def count_tokens(self, req: ChatRequest) -> int:
        total_chars = sum(len(m.content) for m in req.messages)
        return max(1, total_chars // 4)

    async def fetch_models(self, timeout: float = 2.5) -> List[str]:
        """Probe /v1/models on Anthropic-compatible endpoints without failing if unsupported."""
        session = await self._get_session()
        headers = {
            "x-api-key": self.api_key,
            "authorization": f"Bearer {self.api_key}",
            **self.custom_headers,
        }
        try:
            async with session.get(
                f"{self.base_url}/models",
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                if resp.status != 200:
                    return []
                payload = await resp.json()
                data = payload.get("data", []) if isinstance(payload, dict) else []
                return [str(item["id"]) for item in data if isinstance(item, dict) and item.get("id")]
        except Exception:
            return []

    async def healthcheck(self) -> HealthStatus:
        t0 = time.perf_counter()
        session = await self._get_session()
        headers = {
            "x-api-key": self.api_key,
            "authorization": f"Bearer {self.api_key}",
            **self.custom_headers,
        }
        try:
            async with session.get(
                f"{self.base_url}/models",
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=5),
            ) as resp:
                lat = (time.perf_counter() - t0) * 1000
                if resp.status == 200:
                    return HealthStatus(ok=True, latency_ms=lat, message="OK")
                return HealthStatus(ok=False, latency_ms=lat, message=f"HTTP {resp.status}")
        except Exception as e:
            return HealthStatus(ok=False, message=str(e))

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

