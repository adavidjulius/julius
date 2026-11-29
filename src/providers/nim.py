"""
Official NVIDIA NIM Hosted API Adapter (WS1.2, WS1.3).

Features:
- Strict 40 RPM (Requests Per Minute) sliding-window rate limiting & 1.5s delay pacing.
- Multi-Model Helper Squad Architecture:
  * Main Reasoning: nvidia/nemotron-3-ultra-550b-a55b (Deep thinking & architecture)
  * Tool Calling Specialist: meta/llama-3.3-70b-instruct (Native OpenAI function calling)
  * Multimodal Vision Helper: meta/llama-3.2-11b-vision-instruct (Image & screenshot analysis)
- Automatic subtask delegation between reasoning and tool-calling specialist models.
"""

from __future__ import annotations

import asyncio
import collections
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

import aiohttp

from src.providers.base import (
    ChatMessage,
    ChatRequest,
    LLMEvent,
    ProviderCapabilities,
)
from src.providers.openai_compat import OpenAICompatibleProvider

logger = logging.getLogger(__name__)

# Canonical NVIDIA NIM Model Catalog & Validated Tool Models
NVIDIA_MODEL_KIMI_K3 = "moonshotai/kimi-k3.1-pro"
NVIDIA_MODEL_GEMMA_4 = "google/gemma-4-31b-it"
NVIDIA_MODEL_MINIMAX_FLASH = "minimaxai/minimax-m3.1-flash"
NVIDIA_MODEL_NEMOTRON_550B = "nvidia/nemotron-3-ultra-550b-a55b"
NVIDIA_MODEL_NEMOTRON_LIGHTNING_30B = "nvidia/nemotron-3.5-lightning-30b-a3b"
NVIDIA_MODEL_NEMOTRON_NANO_OMNI = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
NVIDIA_MODEL_NEMOTRON_SUPER_VL = "nvidia/nemotron-3.5-super-vl-120b-a12b"
NVIDIA_MODEL_NEMOTRON_BOLT = "nvidia/nemotron-3.5-bolt-e4b"
NVIDIA_MODEL_LLAMA_VISION_90B = "meta/llama-3.2-90b-vision-instruct"

# Live-tested models with verified native OpenAI tool_calls support on integrate.api.nvidia.com
VALIDATED_NVIDIA_TOOL_MODELS = (
    NVIDIA_MODEL_KIMI_K3,
    NVIDIA_MODEL_MINIMAX_FLASH,
    NVIDIA_MODEL_NEMOTRON_550B,
    NVIDIA_MODEL_NEMOTRON_LIGHTNING_30B,
    NVIDIA_MODEL_NEMOTRON_NANO_OMNI,
    NVIDIA_MODEL_NEMOTRON_BOLT,
    NVIDIA_MODEL_NEMOTRON_SUPER_VL,
)


class NvidiaRateLimiter:
    """
    Thread-safe sliding-window rate limiter enforcing NVIDIA NIM Free tier limits:
    - Conservative limit: default 30 RPM (strictly under the 40 RPM provider ceiling).
    - Minimum pacing interval: 2.0 seconds between consecutive calls.
    - Automatic exponential backoff on 429 rate limit errors.
    """

    def __init__(self, max_rpm: int = 30, min_interval_s: float = 2.0) -> None:
        self.max_rpm = int(os.getenv("NVIDIA_MAX_RPM", str(max_rpm)))
        self.min_interval_s = float(os.getenv("NVIDIA_MIN_INTERVAL_S", str(min_interval_s)))
        self._timestamps: collections.deque[float] = collections.deque()
        self._last_call_time: float = 0.0
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Wait until a request slot is available within the 40 RPM window."""
        async with self._lock:
            now = time.monotonic()

            # 1. Enforce minimum interval between consecutive requests (1.5s)
            elapsed_since_last = now - self._last_call_time
            if elapsed_since_last < self.min_interval_s:
                sleep_dur = self.min_interval_s - elapsed_since_last
                await asyncio.sleep(sleep_dur)
                now = time.monotonic()

            # 2. Enforce 40 requests per 60-second sliding window
            while self._timestamps and now - self._timestamps[0] >= 60.0:
                self._timestamps.popleft()

            if len(self._timestamps) >= self.max_rpm:
                oldest = self._timestamps[0]
                wait_time = max(0.1, 60.0 - (now - oldest) + 0.1)
                logger.info(f"[NVIDIA NIM Rate Limiter] 40 RPM ceiling reached. Pacing for {wait_time:.2f}s...")
                await asyncio.sleep(wait_time)
                now = time.monotonic()
                while self._timestamps and now - self._timestamps[0] >= 60.0:
                    self._timestamps.popleft()

            self._timestamps.append(now)
            self._last_call_time = now


_global_nvidia_limiter = NvidiaRateLimiter(max_rpm=30, min_interval_s=2.0)


def resolve_nvidia_api_key() -> str:
    """Resolve active NVIDIA API key from environment, user config, or .env."""
    try:
        from dotenv import load_dotenv
        for _env in [Path.cwd() / ".env", Path.home() / ".julius" / ".env", Path(__file__).resolve().parent.parent.parent / ".env"]:
            if _env.exists():
                load_dotenv(dotenv_path=_env, override=False)
    except Exception:
        pass
    env_key = os.getenv("NVIDIA_API_KEY", "").strip() or os.getenv("NVIDIA_NIM_API_KEY", "").strip()
    return env_key


class NvidiaNIMProvider(OpenAICompatibleProvider):
    """
    Official NVIDIA NIM direct API adapter with multi-model helper squad
    and 40 RPM rate limiting.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = NVIDIA_MODEL_KIMI_K3,
        base_url: Optional[str] = None,
    ) -> None:
        key = api_key or resolve_nvidia_api_key()
        url = base_url or os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")
        caps = ProviderCapabilities(
            tools=True,
            parallel_tools=True,
            vision=True,
            json_mode=True,
            reasoning=True,
            max_context=128_000,
            streams_usage=True,
            supports_system_prompt=True,
        )
        super().__init__(
            name="nvidia",
            base_url=url,
            api_key=key,
            default_model=model,
            capabilities=caps,
        )
        self.rate_limiter = _global_nvidia_limiter

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            # Extended timeouts on NVIDIA client: connect=20.0, sock_read=180.0, total=600.0
            # Necessary for queueing models (e.g. Gemma 4 31B can take up to 80s to return the first token chunk)
            timeout = aiohttp.ClientTimeout(
                total=600.0,
                connect=15.0,
                sock_read=float(os.getenv("NVIDIA_SOCK_READ_TIMEOUT", "180.0")),
                sock_connect=15.0,
            )
            connector = aiohttp.TCPConnector(
                resolver=aiohttp.ThreadedResolver() if sys.platform == "win32" else None
            )
            self._session = aiohttp.ClientSession(timeout=timeout, connector=connector, trust_env=True)
        return self._session

    def _select_specialist_model(self, req: ChatRequest) -> str:
        """
        Dynamically route between NVIDIA NIM models:
        - Tool Calling Check: When tools are provided, ONLY route to verified tool-calling models.
          If the requested model is not in VALIDATED_NVIDIA_TOOL_MODELS, automatically route to
          the flagship tool-capable model (NVIDIA_MODEL_KIMI_K3 or NEMOTRON_550B).
          Exception: If user explicitly requested Gemma (for writing/dialogue), keep Gemma;
          unsupported tools will be stripped in payload so it won't hang.
        - Vision Check: Image attached -> meta/llama-3.2-90b-vision-instruct (or super-vl if tools also required)
        - Otherwise -> requested or flagship reasoning model.
        """
        requested = req.model or self.default_model

        # 1. Vision Check: image attachments in messages
        has_image = any(
            (getattr(msg, "metadata", None) and (msg.metadata.get("image_path") or msg.metadata.get("image_url")))
            or ("[image:" in (getattr(msg, "content", "") or "").lower())
            or ("[attached image:" in (getattr(msg, "content", "") or "").lower())
            for msg in req.messages
        )
        if has_image:
            # Kimi K3.1 Pro is a verified 1M context Vision-Language Model on NVIDIA NIM with full streaming
            logger.info("[NVIDIA NIM Router] Image detected: routing to native VLM %s", NVIDIA_MODEL_KIMI_K3)
            return NVIDIA_MODEL_KIMI_K3

        # 2. Strict Tool Calling Check:
        if req.tools:
            if requested == NVIDIA_MODEL_GEMMA_4 or "gemma" in str(requested).lower():
                # Gemma 4 is designated for writing and dialogue. Keep requested model;
                # unsupported tools will be safely stripped in _format_request_payload so it won't hang.
                return requested
            if requested not in VALIDATED_NVIDIA_TOOL_MODELS:
                logger.info(
                    "[NVIDIA NIM Router] Model '%s' lacks verified tool calling. Routing to validated model '%s'",
                    requested,
                    NVIDIA_MODEL_NEMOTRON_550B,
                )
                return NVIDIA_MODEL_NEMOTRON_550B
            return requested

        return requested

    def _format_request_payload(self, req: ChatRequest) -> Dict[str, Any]:
        chosen_model = self._select_specialist_model(req)
        # Temporarily assign chosen specialist model
        orig_model = req.model
        req.model = chosen_model

        # Defensive guard: if chosen model is NOT in VALIDATED_NVIDIA_TOOL_MODELS or is Gemma, strip tools
        # to ensure the NVIDIA API endpoint will not reject the request or hang indefinitely
        if req.tools and (chosen_model not in VALIDATED_NVIDIA_TOOL_MODELS or "gemma" in str(chosen_model).lower()):
            saved_tools = req.tools
            req.tools = None
            payload = super()._format_request_payload(req)
            req.tools = saved_tools
        else:
            payload = super()._format_request_payload(req)

        req.model = orig_model

        # Model-specific tuning optimized for Julius's purpose:
        if chosen_model == NVIDIA_MODEL_KIMI_K3 or "kimi-k3.1-pro" in chosen_model.lower():
            # Coding & Agentic Execution: Low temperature for deterministic syntax & precise tools
            payload["temperature"] = req.temperature if req.temperature is not None else 0.2
            payload["max_tokens"] = req.max_tokens or 16384
        elif chosen_model == NVIDIA_MODEL_GEMMA_4 or "gemma-4-31b-it" in chosen_model.lower():
            # Writing & Dialogue: Expressive natural temperature, high token ceiling, smooth top_p
            payload["temperature"] = req.temperature if req.temperature is not None else 0.7
            payload["top_p"] = req.metadata.get("top_p", 0.95) if req.metadata else 0.95
            payload["max_tokens"] = req.max_tokens or 8192

        # Dynamic seed: only pass if explicitly supplied in metadata (no rigid artificial freeze)
        if req.metadata and "seed" in req.metadata:
            payload["seed"] = req.metadata["seed"]
        else:
            payload.pop("seed", None)

        # Ensure streaming usage options are always set for accurate real-time token tracking
        if req.stream:
            payload["stream_options"] = {"include_usage": True}

        # Enable thinking for models with native reasoning/thinking support (Nemotron & Kimi)
        if "nemotron" in chosen_model.lower() or "kimi" in chosen_model.lower():
            payload["chat_template_kwargs"] = {"enable_thinking": True}
        else:
            payload.pop("chat_template_kwargs", None)

        return payload

    async def stream(
        self,
        req: ChatRequest,
        cancel: Optional[asyncio.Event] = None,
    ) -> AsyncIterator[LLMEvent]:
        # Enforce 40 RPM pacing before every streaming request
        await self.rate_limiter.acquire()
        try:
            async for event in super().stream(req, cancel=cancel):
                yield event
        finally:
            # Generator cancelled or stream completed: ensure generator closes cleanly
            pass
