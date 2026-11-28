# search_connector.py
import asyncio
import httpx
import logging
from dataclasses import dataclass
from typing import Optional

from src.services.live_search import is_local_only_residency, perform_live_search

logger = logging.getLogger("search_connector")


@dataclass
class SearchResult:
    title: str
    url: str
    content: str


class SearchConnectorError(Exception):
    """Raised only for logging/telemetry — never propagated raw to the caller."""


class SearXNGClient:
    def __init__(
        self,
        base_url: str = "http://localhost:8080",
        timeout_seconds: float = 4.0,
        max_results: Optional[int] = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_results = max_results

    async def search(
        self,
        query: str,
        freshness: Optional[str] = None,
        topic: str = "auto",
    ) -> list[SearchResult]:
        """
        Executes a search against SearXNG (and falls back seamlessly to Julius's
        zero-key TypeScript federated search engine when SearXNG is offline).
        Respects data_residency='local_only' and never raises.
        """
        if not query or not query.strip():
            return []
        if is_local_only_residency():
            return []

        params = {"q": query.strip(), "format": "json"}

        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.get(f"{self.base_url}/search", params=params)
                response.raise_for_status()
                payload = response.json()
                parsed = self._parse_and_sanitize(payload)
                if parsed:
                    return parsed
        except httpx.TimeoutException:
            logger.debug("SearXNG timeout for query=%r; trying federated fallback", query)
        except httpx.HTTPStatusError as e:
            logger.debug("SearXNG HTTP error %s for query=%r; trying federated fallback", e.response.status_code, query)
        except (ValueError, httpx.RequestError) as e:
            logger.debug("SearXNG unavailable (%s); trying federated fallback", e)

        try:
            limit = self.max_results if self.max_results is not None else 6
            hits = await asyncio.to_thread(
                perform_live_search,
                query.strip(),
                limit,
                freshness,
                topic,
            )
            cleaned: list[SearchResult] = []
            for h in hits:
                title = self._sanitize(str(h.get("title") or ""))
                url = str(h.get("url") or "").strip()
                content = self._sanitize(str(h.get("snippet") or ""))
                if url and title:
                    cleaned.append(SearchResult(title=title, url=url, content=content))
            return cleaned[:limit]
        except Exception as e:
            logger.warning("Federated search fallback failed: %s", e)
            return []

    def _parse_and_sanitize(self, payload: dict) -> list[SearchResult]:
        raw_results = payload.get("results", [])
        if self.max_results is not None:
            raw_results = raw_results[: self.max_results]
        cleaned: list[SearchResult] = []

        for item in raw_results:
            title = self._sanitize(item.get("title", ""))
            url = item.get("url", "").strip()
            content = self._sanitize(item.get("content", ""))

            if not url or not title:
                continue  # skip malformed entries instead of crashing

            cleaned.append(SearchResult(title=title, url=url, content=content))

        return cleaned

    @staticmethod
    def _sanitize(text: str) -> str:
        if not text:
            return ""
        # Strip control chars / collapse whitespace / cap length defensively
        text = " ".join(text.split())
        return text[:500]
