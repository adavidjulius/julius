# citation_extractor.py
import re
from urllib.parse import urlparse
from .search_connector import SearchResult

CITATION_PATTERN = re.compile(r"\[(\d+)\]")
URL_PATTERN = re.compile(r"https?://[^\s<>\"'\])`]+", re.IGNORECASE)

_PLACEHOLDER_HOSTS = frozenset({
    "example.com",
    "www.example.com",
    "example.org",
    "example.net",
    "foo.bar",
    "your-domain.com",
    "yourdomain.com",
    "placeholder.com",
})


def extract_urls_from_text(text: str) -> list[str]:
    """Extract clean HTTP(S) URLs from text, stripping trailing punctuation."""
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for raw in URL_PATTERN.findall(text):
        cleaned = raw.rstrip(".,;:!?")
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            found.append(cleaned)
    return found


def is_placeholder_url(url: str) -> bool:
    """Return True if a URL is a known placeholder or synthetic example domain."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return True
    if not host or host in _PLACEHOLDER_HOSTS:
        return True
    if "placeholder" in host or "example." in host:
        return True
    return False


class ObservedUrlRegistry:
    """Tracks real URLs observed in web tool outputs and user prompts within a turn."""

    def __init__(self) -> None:
        self._observed: set[str] = set()
        self._user_urls: set[str] = set()

    def clear(self) -> None:
        self._observed.clear()
        self._user_urls.clear()

    def record_url(self, url: str, from_user: bool = False) -> None:
        clean = (url or "").strip().rstrip(".,;:!?")
        if not clean:
            return
        norm = clean.rstrip("/")
        if from_user:
            self._user_urls.add(clean)
            self._user_urls.add(norm)
        else:
            self._observed.add(clean)
            self._observed.add(norm)

    def record_from_text(self, text: str, from_user: bool = False) -> list[str]:
        urls = extract_urls_from_text(text)
        for u in urls:
            self.record_url(u, from_user=from_user)
        return urls

    def is_observed(self, url: str) -> bool:
        clean = (url or "").strip().rstrip(".,;:!?")
        norm = clean.rstrip("/")
        return (
            clean in self._observed
            or norm in self._observed
            or clean in self._user_urls
            or norm in self._user_urls
        )

    def find_unverified_urls(self, answer_text: str) -> list[str]:
        """Return URLs cited in answer_text that were not observed in this turn or are placeholders."""
        unverified: list[str] = []
        for u in extract_urls_from_text(answer_text):
            if is_placeholder_url(u) or not self.is_observed(u):
                unverified.append(u)
        return unverified

    @property
    def observed_urls(self) -> list[str]:
        return sorted(self._observed)


def extract_citation_map(answer_text: str, results: list[SearchResult]) -> dict:
    """
    Scans the model's answer for [n] markers, and returns a payload
    the frontend can use to render clickable citation cards —
    without duplicating source data for every marker occurrence.
    """
    cited_indices = sorted({int(m) for m in CITATION_PATTERN.findall(answer_text)})

    sources = {}
    valid_indices = []
    for idx in cited_indices:
        if 1 <= idx <= len(results):
            r = results[idx - 1]
            sources[idx] = {"title": r.title, "url": r.url, "snippet": r.content}
            valid_indices.append(idx)

    return {
        "answer_text": answer_text,
        "sources": sources,          # {1: {...}, 2: {...}}
        "cited_order": valid_indices,
    }
