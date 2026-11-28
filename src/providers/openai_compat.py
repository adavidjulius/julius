"""
OpenAI-Compatible Direct API Adapter (WS1.2, WS1.3).

Powers OpenAI, xAI, Moonshot, DeepSeek, Perplexity, NVIDIA NIM, and Generic endpoints.
Zero DOM scraping, 100% direct HTTP streaming.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

import aiohttp

from src.errors import (
    JUL_PROV_AUTH_FAILED,
    JUL_PROV_BAD_REQUEST,
    JUL_PROV_CONTEXT_TOO_LARGE,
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
    ProviderErrorEvent,
    ReasoningDelta,
    TextDelta,
    ToolCallDelta,
    ToolCallDone,
    Usage,
)

logger = logging.getLogger(__name__)


class OpenAICompatibleProvider(LLMProvider):
    """
    Standard adapter for any provider exposing an OpenAI-compatible /chat/completions endpoint.
    """

    def __init__(
        self,
        name: str = "openai_compat",
        base_url: str = "https://api.openai.com/v1",
        api_key: Optional[str] = None,
        default_model: str = "gpt-4o",
        capabilities: Optional[ProviderCapabilities] = None,
        custom_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self._name = name
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key or ""
        self.default_model = default_model
        self._capabilities = capabilities or ProviderCapabilities()
        self.custom_headers = custom_headers or {}
        self._session: Optional[aiohttp.ClientSession] = None

    @property
    def name(self) -> str:
        return self._name

    def capabilities(self) -> ProviderCapabilities:
        return self._capabilities

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            # Generous timeout for long streaming LLM generation (600s total, 300s socket read for deep reasoning)
            sock_read_timeout = int(os.getenv("LLM_SOCK_READ_TIMEOUT", "300"))
            timeout = aiohttp.ClientTimeout(total=600, connect=20, sock_read=sock_read_timeout)
            connector = aiohttp.TCPConnector(
                resolver=aiohttp.ThreadedResolver() if sys.platform == "win32" else None
            )
            self._session = aiohttp.ClientSession(timeout=timeout, connector=connector, trust_env=True)
        return self._session

    def _format_request_payload(self, req: ChatRequest) -> Dict[str, Any]:
        """Convert ChatRequest to standard OpenAI payload format."""
        formatted_messages = []
        for msg in req.messages:
            img_path = msg.metadata.get("image_path") if msg.metadata else None
            if img_path:
                img_path = os.path.expanduser(str(img_path))
            if img_path and os.path.isfile(img_path) and msg.role == "user":
                try:
                    ext = os.path.splitext(img_path)[1].lower()
                    media_type = "image/png" if ext == ".png" else "image/jpeg" if ext in (".jpg", ".jpeg") else "image/webp" if ext == ".webp" else "image/gif" if ext == ".gif" else "image/png"
                    with open(img_path, "rb") as f:
                        b64_data = base64.b64encode(f.read()).decode("utf-8")
                    content_list = [
                        {"type": "text", "text": msg.content or "Please analyze this image."},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{media_type};base64,{b64_data}"},
                        },
                    ]
                    m_dict: Dict[str, Any] = {"role": msg.role, "content": content_list}
                except Exception:
                    m_dict = {"role": msg.role, "content": msg.content}
            else:
                m_dict = {"role": msg.role, "content": msg.content}
            if msg.name:
                m_dict["name"] = msg.name
            if msg.tool_call_id:
                m_dict["tool_call_id"] = msg.tool_call_id
            if msg.tool_calls:
                m_dict["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.name,
                            "arguments": json.dumps(tc.arguments) if isinstance(tc.arguments, dict) else str(tc.arguments),
                        },
                    }
                    for tc in msg.tool_calls
                ]
            formatted_messages.append(m_dict)

        payload: Dict[str, Any] = {
            "model": req.model or self.default_model,
            "messages": formatted_messages,
            "stream": req.stream,
            "temperature": req.temperature,
        }

        # Standard stop sequences to prevent model from continuing into simulated multi-turn self-dialogue
        default_stops = ["\nUser:", "\nHuman:", "\n\nUser:", "\n\nHuman:", "\nJulius:"]
        req_stops = req.metadata.get("stop") if req.metadata else None
        if req_stops:
            if isinstance(req_stops, list):
                payload["stop"] = list(dict.fromkeys(req_stops + default_stops))
            elif isinstance(req_stops, str):
                payload["stop"] = list(dict.fromkeys([req_stops] + default_stops))
        else:
            payload["stop"] = default_stops

        if req.max_tokens:
            payload["max_tokens"] = req.max_tokens

        if req.metadata:
            for k in ("seed", "top_p", "frequency_penalty", "presence_penalty"):
                if k in req.metadata:
                    payload[k] = req.metadata[k]

        if req.tools and self._capabilities.tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in req.tools
            ]

        if req.json_mode and self._capabilities.json_mode:
            payload["response_format"] = {"type": "json_object"}

        # Include stream_options for usage reporting if supported
        if req.stream and self._capabilities.streams_usage:
            payload["stream_options"] = {"include_usage": True}

        return payload

    async def stream(
        self,
        req: ChatRequest,
        *,
        cancel: Optional[asyncio.Event] = None,
    ) -> AsyncIterator[LLMEvent]:
        """Stream LLM events over HTTP SSE."""
        session = await self._get_session()
        url = f"{self.base_url}/chat/completions"

        headers = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            **self.custom_headers,
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        payload = self._format_request_payload(req)

        try:
            async with session.post(url, headers=headers, json=payload) as resp:
                if resp.status == 401 or resp.status == 403:
                    body = await resp.text()
                    raise ProviderError(
                        code=JUL_PROV_AUTH_FAILED,
                        message=f"Authentication failed for {self.name}: {body[:200]}",
                        hint=f"Check your API key in {Path.home() / '.julius' / 'config.toml'} or environment variables.",
                        provider=self.name,
                    )
                elif resp.status == 429:
                    body = await resp.text()
                    raise ProviderError(
                        code=JUL_PROV_RATE_LIMITED,
                        message=f"Rate limit exceeded on {self.name}: {body[:200]}",
                        hint="Wait for the provider quota to reset or configure a fallback provider.",
                        retryable=True,
                        provider=self.name,
                    )
                elif resp.status == 400:
                    body = await resp.text()
                    if "context" in body.lower() or "token" in body.lower():
                        code = JUL_PROV_CONTEXT_TOO_LARGE
                    else:
                        code = JUL_PROV_BAD_REQUEST
                    raise ProviderError(
                        code=code,
                        message=f"Bad request to {self.name}: {body[:200]}",
                        hint="Reduce context size or check requested model parameter compatibility.",
                        provider=self.name,
                    )
                elif resp.status >= 500:
                    body = await resp.text()
                    raise ProviderError(
                        code=JUL_PROV_UNAVAILABLE,
                        message=f"{self.name} server error ({resp.status}): {body[:200]}",
                        hint="Provider service is temporarily degraded; router will attempt retry/fallback.",
                        retryable=True,
                        provider=self.name,
                    )
                elif resp.status != 200:
                    body = await resp.text()
                    raise ProviderError(
                        code=JUL_PROV_UNAVAILABLE,
                        message=f"{self.name} error ({resp.status}): {body[:200]}",
                        hint="Model endpoint returned non-200 status; router will attempt retry/fallback.",
                        retryable=True,
                        provider=self.name,
                    )

                # Track active tool call assembly
                tool_calls_in_progress: Dict[int, Dict[str, Any]] = {}
                stream_finished = False

                async def _iter_sse_lines():
                    sse_buf = b""
                    async for raw_chunk in resp.content.iter_any():
                        if cancel and cancel.is_set():
                            break
                        sse_buf += raw_chunk
                        while b"\n" in sse_buf:
                            line_b, sse_buf = sse_buf.split(b"\n", 1)
                            yield line_b
                    if sse_buf.strip() and not (cancel and cancel.is_set()):
                        yield sse_buf

                async for line_bytes in _iter_sse_lines():
                    if cancel and cancel.is_set():
                        stream_finished = True
                        yield Finish(reason="cancelled")
                        break

                    line = line_bytes.decode("utf-8", errors="replace").strip()
                    if not line or not line.startswith("data:"):
                        continue

                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        # Emit any assembled completed tool calls
                        for idx in sorted(tool_calls_in_progress.keys()):
                            tc_data = tool_calls_in_progress[idx]
                            try:
                                args_obj = json.loads(tc_data["args"]) if tc_data["args"] else {}
                            except Exception:
                                args_obj = {"raw": tc_data["args"]}
                            yield ToolCallDone(
                                id=tc_data["id"],
                                name=tc_data["name"],
                                arguments=args_obj,
                            )
                        tool_calls_in_progress.clear()
                        stream_finished = True
                        yield Finish(reason="stop")
                        break

                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue

                    # Check for usage in chunk (authoritative server telemetry)
                    if "usage" in chunk and chunk["usage"]:
                        u = chunk["usage"]
                        p_details = u.get("prompt_tokens_details") or {}
                        cache_read = int(
                            u.get("cache_read_tokens")
                            or u.get("cache_read_input_tokens")
                            or (p_details.get("cached_tokens") if isinstance(p_details, dict) else 0)
                            or 0
                        )
                        p_tok = int(u.get("prompt_tokens") or u.get("input_tokens") or 0)
                        c_tok = int(u.get("completion_tokens") or u.get("output_tokens") or 0)
                        t_tok = int(u.get("total_tokens") or (p_tok + c_tok))
                        yield Usage(
                            prompt_tokens=p_tok,
                            completion_tokens=c_tok,
                            total_tokens=t_tok,
                            is_estimated=False,
                            cache_read_tokens=cache_read,
                        )

                    choices = chunk.get("choices") or []
                    if not choices:
                        continue

                    choice = choices[0]
                    delta = choice.get("delta") or {}

                    # 1. Reasoning / Thinking content
                    reasoning = delta.get("reasoning_content") or delta.get("thinking")
                    if reasoning:
                        yield ReasoningDelta(reasoning=reasoning)

                    # 2. Text content
                    content = delta.get("content")
                    if content:
                        yield TextDelta(text=content)

                    # 3. Tool calls streaming
                    raw_tool_calls = delta.get("tool_calls") or []
                    for tc in raw_tool_calls:
                        idx = tc.get("index", 0)
                        fn = tc.get("function") or {}
                        tc_id = tc.get("id") or ""
                        tc_name = fn.get("name")
                        tc_args_delta = fn.get("arguments") or ""

                        if idx not in tool_calls_in_progress:
                            tool_calls_in_progress[idx] = {
                                "id": tc_id,
                                "name": tc_name or "",
                                "args": "",
                            }
                        if tc_id:
                            tool_calls_in_progress[idx]["id"] = tc_id
                        if tc_name:
                            tool_calls_in_progress[idx]["name"] = tc_name
                        tool_calls_in_progress[idx]["args"] += tc_args_delta

                        yield ToolCallDelta(
                            id=tool_calls_in_progress[idx]["id"],
                            name=tc_name,
                            arguments_delta=tc_args_delta,
                        )

                    # Finish reason check
                    finish_reason = choice.get("finish_reason")
                    if finish_reason:
                        # Flush completed tool calls
                        for idx in sorted(tool_calls_in_progress.keys()):
                            tc_data = tool_calls_in_progress[idx]
                            try:
                                args_obj = json.loads(tc_data["args"]) if tc_data["args"] else {}
                            except Exception:
                                args_obj = {"raw": tc_data["args"]}
                            yield ToolCallDone(
                                id=tc_data["id"],
                                name=tc_data["name"],
                                arguments=args_obj,
                            )
                        tool_calls_in_progress.clear()
                        stream_finished = True
                        yield Finish(reason=finish_reason)
                        break

                if not stream_finished and cancel and cancel.is_set():
                    yield Finish(reason="cancelled")

        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            logger.error(f"Network error in {self.name} stream: {exc}")
            raise ProviderError(
                code=JUL_PROV_TIMEOUT if isinstance(exc, asyncio.TimeoutError) else JUL_PROV_UNAVAILABLE,
                message=f"Network error contacting {self.name}: {exc}",
                hint="Verify internet connection, host accessibility, or proxy settings.",
                retryable=True,
                provider=self.name,
            ) from exc

    async def count_tokens(self, req: ChatRequest) -> int:
        """Rough token approximation (4 characters per token)."""
        total_chars = sum(len(m.content) for m in req.messages)
        if req.tools:
            for t in req.tools:
                total_chars += len(t.name) + len(t.description) + len(str(t.parameters))
        return max(1, total_chars // 4)

    async def healthcheck(self) -> HealthStatus:
        """Lightweight endpoint probe."""
        t0 = time.perf_counter()
        session = await self._get_session()
        # Ping /models or root
        url = f"{self.base_url}/models"
        headers = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        try:
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                latency = (time.perf_counter() - t0) * 1000
                if resp.status in (200, 401, 403):  # 401/403 proves server is up and reachable
                    return HealthStatus(ok=True, latency_ms=latency, message=f"HTTP {resp.status}", model=self.default_model)
                return HealthStatus(ok=False, latency_ms=latency, message=f"HTTP {resp.status}")
        except Exception as e:
            return HealthStatus(ok=False, message=str(e))

    async def close(self) -> None:
        if self._session and not self._session.closed:
            await self._session.close()

    def chat(self, req: ChatRequest) -> str:
        """Synchronous wrapper around stream() returning accumulated text."""
        async def _collect():
            text_chunks = []
            reasoning_chunks = []
            try:
                async for ev in self.stream(req):
                    if isinstance(ev, TextDelta):
                        text_chunks.append(ev.text)
                    elif isinstance(ev, ReasoningDelta):
                        reasoning_chunks.append(ev.reasoning)
            finally:
                await self.close()
            return "".join(text_chunks) if text_chunks else "".join(reasoning_chunks)

        if sys.platform == "win32":
            return asyncio.run(_collect(), loop_factory=asyncio.SelectorEventLoop)
        return asyncio.run(_collect())

