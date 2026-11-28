"""
Official Google Gemini API Adapter (WS1.2).

Connects to Google AI Studio OpenAI-compatible direct API endpoints.
"""

from __future__ import annotations

import asyncio
import os
from typing import AsyncIterator, Optional

from src.providers.base import (
    ChatRequest,
    HealthStatus,
    LLMEvent,
    LLMProvider,
    ProviderCapabilities,
)
from src.providers.openai_compat import OpenAICompatibleProvider


class GeminiProvider(LLMProvider):
    """Official Google Gemini direct API adapter."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> None:
        key = api_key or os.getenv("GEMINI_API_KEY", "")
        gemini_base = base_url or os.getenv("GEMINI_BASE_URL", "")

        resolved_model = model or os.getenv("GEMINI_MODEL") or "gemini-2.5-flash"
        if "[" in resolved_model and resolved_model.endswith("]"):
            resolved_model = resolved_model.split("[")[0]
        self.default_model = resolved_model

        url = gemini_base or "https://generativelanguage.googleapis.com/v1beta/openai"
        caps = ProviderCapabilities(
            tools=True,
            parallel_tools=True,
            vision=True,
            json_mode=True,
            reasoning=True,
            max_context=1_000_000,
            streams_usage=True,
            supports_system_prompt=True,
        )
        self._backend: LLMProvider = OpenAICompatibleProvider(
            name="gemini",
            base_url=url,
            api_key=key,
            default_model=self.default_model,
            capabilities=caps,
        )
        self._capabilities = caps

    @property
    def name(self) -> str:
        return "gemini"

    def capabilities(self) -> ProviderCapabilities:
        return self._capabilities

    async def stream(
        self,
        req: ChatRequest,
        *,
        cancel: Optional[asyncio.Event] = None,
    ) -> AsyncIterator[LLMEvent]:
        # Clean [1m] or wrapper tags if passed in request model
        if req.model:
            cleaned = req.model
            if "[" in cleaned and cleaned.endswith("]"):
                cleaned = cleaned.split("[")[0]
            if cleaned.lower() in ("gemini", "default"):
                cleaned = self.default_model
            req.model = cleaned

        async for event in self._backend.stream(req, cancel=cancel):
            yield event

    async def count_tokens(self, req: ChatRequest) -> int:
        return await self._backend.count_tokens(req)

    async def healthcheck(self) -> HealthStatus:
        return await self._backend.healthcheck()

    async def close(self) -> None:
        await self._backend.close()
