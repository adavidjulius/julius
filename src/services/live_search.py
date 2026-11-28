"""
Julius Live Internet Search & Real-Time Context Engine
═════════════════════════════════════════════════════
Provides real-time web grounding, temporal anchors (current date & time),
and zero-API-key federated retrieval powered by the TypeScript search core
(with resilient Python fallback if Node is unavailable).
"""

from __future__ import annotations

import datetime
import html as _html
import json
import logging
import os
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("JuliusLiveSearch")


def get_live_clock_context() -> Dict[str, Any]:
    """Return local date, weekday, 24h time, timezone name, and UTC offset."""
    now = datetime.datetime.now().astimezone()
    offset = now.utcoffset()
    if offset is not None:
        total_minutes = int(offset.total_seconds() // 60)
        sign = "+" if total_minutes >= 0 else "-"
        hh, mm = divmod(abs(total_minutes), 60)
        utc_offset = f"UTC{sign}{hh:02d}:{mm:02d}"
    else:
        utc_offset = "UTC+00:00"
    tz_name = now.tzname() or "Local"
    formatted = f"{now.strftime('%A, %Y-%m-%d %H:%M')} {tz_name} ({utc_offset})"
    return {
        "formatted": formatted,
        "date": now.strftime("%Y-%m-%d"),
        "weekday": now.strftime("%A"),
        "time_24h": now.strftime("%H:%M"),
        "year": now.year,
        "tz_name": tz_name,
        "utc_offset": utc_offset,
    }


def get_current_datetime_str() -> str:
    """Return formatted real-world date and time string."""
    now = datetime.datetime.now()
    return now.strftime("%A, %B %d, %Y at %I:%M %p")


def get_current_year() -> int:
    return datetime.datetime.now().year


def is_local_only_residency(workspace: Optional[str] = None) -> bool:
    """Return True when strict local_only data residency policy is active."""
    env_val = os.getenv("JULIUS_PROVIDERS__DATA_RESIDENCY", "").strip().lower()
    if env_val == "local_only":
        return True
    try:
        from src.settings import get_settings
        settings = get_settings(workspace=workspace, refresh=bool(workspace))
        prov = getattr(settings, "providers", None)
        if prov and getattr(prov, "data_residency", "any") == "local_only":
            return True
    except Exception:
        pass
    return False


def find_node_binary() -> Optional[str]:
    """Discover Node.js binary across isolated Julius runtime, PATH, and standard locations."""
    if os.name == "nt":
        isolated = [
            Path.home() / ".julius" / "runtime" / "node" / "node.exe",
            Path.home() / ".julius" / "runtime" / "node" / "bin" / "node.exe",
        ]
    else:
        isolated = [Path.home() / ".julius" / "runtime" / "node" / "bin" / "node"]
    for cand_p in isolated:
        if cand_p.is_file() and os.access(str(cand_p), os.X_OK):
            return str(cand_p)

    which_node = shutil.which("node")
    if which_node:
        return which_node

    if os.name != "nt":
        for p in ("/opt/homebrew/bin/node", "/usr/local/bin/node", str(Path.home() / ".local" / "bin" / "node")):
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    return None


def invoke_ts_search_cli(
    command: str,
    payload: Dict[str, Any],
    timeout_s: float = 15.0,
) -> Optional[Dict[str, Any]]:
    """
    Execute a command against the compiled TypeScript search CLI (`dist/search/cli.js`),
    falling back to `tsx` + `src/search/cli.ts` when needed.
    Returns parsed JSON dict `{"ok": bool, "result": ..., "error": ...}` or None if Node is unavailable.
    """
    node_bin = find_node_binary()
    if not node_bin:
        return None

    repo_root = Path(__file__).resolve().parents[2]
    tui_ts = repo_root / "src" / "tui_ts"
    dist_cli = tui_ts / "dist" / "search" / "cli.js"
    src_cli = tui_ts / "src" / "search" / "cli.ts"
    tsx_esm = tui_ts / "node_modules" / "tsx" / "dist" / "esm" / "index.mjs"

    if dist_cli.is_file():
        cmd = [node_bin, str(dist_cli), "--json", command, "--stdin"]
    elif src_cli.is_file() and tsx_esm.is_file():
        cmd = [node_bin, "--import", tsx_esm.as_uri(), str(src_cli), "--json", command, "--stdin"]
    else:
        return None

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("JULIUS_REPO_ROOT", str(repo_root))

    try:
        proc = subprocess.run(
            cmd,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            shell=False,
            env=env,
        )
        stdout = (proc.stdout or "").strip()
        if not stdout:
            return {"ok": False, "error": (proc.stderr or "").strip() or f"TS search exited with {proc.returncode}"}
        last_line = stdout.splitlines()[-1].strip()
        parsed = json.loads(last_line)
        if isinstance(parsed, dict):
            return parsed
        return {"ok": False, "error": "Invalid JSON output from TS search CLI"}
    except subprocess.TimeoutExpired:
        logger.warning("TS search CLI command '%s' timed out after %.1fs", command, timeout_s)
        return {"ok": False, "error": f"Search timed out after {timeout_s:.1f}s"}
    except Exception as exc:
        logger.warning("TS search CLI command '%s' failed: %s", command, exc)
        return None


def search_wikipedia_live(query: str, max_results: int = 3) -> List[Dict[str, str]]:
    """Query Wikipedia API and REST endpoints for live real-time encyclopedia summaries."""
    results: List[Dict[str, str]] = []
    try:
        url = (
            "https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch="
            + urllib.parse.quote(query)
            + "&format=json&utf8=1"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "JuliusStudyBrain/2.0 (academic; live-search)"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            hits = data.get("query", {}).get("search", [])

            for h in hits[:max_results]:
                title = h.get("title", "")
                snippet = re.sub(r"<[^>]+>", "", h.get("snippet", "")).strip()
                if not title:
                    continue

                clean_slug = urllib.parse.quote(title.replace(" ", "_"))
                sum_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{clean_slug}"
                sum_req = urllib.request.Request(sum_url, headers={"User-Agent": "JuliusStudyBrain/2.0"})
                extract = ""
                try:
                    with urllib.request.urlopen(sum_req, timeout=4) as sum_resp:
                        sum_data = json.loads(sum_resp.read().decode("utf-8"))
                        extract = sum_data.get("extract", "")
                except Exception:
                    extract = snippet

                results.append({
                    "title": title,
                    "url": f"https://en.wikipedia.org/wiki/{clean_slug}",
                    "snippet": extract or snippet,
                    "source": "Wikipedia (Live)",
                })
    except Exception as exc:
        logger.warning(f"Wikipedia live search failed: {exc}")

    return results


def search_duckduckgo_live(query: str, max_results: int = 3) -> List[Dict[str, str]]:
    """Fallback live search results from DuckDuckGo HTML."""
    results: List[Dict[str, str]] = []
    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.5",
        }
        url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=5) as resp:
            html_body = resp.read().decode("utf-8", errors="ignore")
            matches = re.findall(r'<a class="result__snippet[^>]*>(.*?)</a>', html_body, re.DOTALL)
            for m in matches[:max_results]:
                clean = _html.unescape(re.sub(r"<[^>]+>", "", m)).strip()
                if clean and len(clean) > 20:
                    results.append({
                        "title": query,
                        "url": "",
                        "snippet": clean,
                        "source": "Web Search (Live)",
                    })
    except Exception as exc:
        logger.warning(f"DuckDuckGo live search failed: {exc}")

    return results


def _search_google_news_rss_fallback(query: str, max_results: int = 4) -> List[Dict[str, str]]:
    """Pure-Python Google News RSS fallback when Node is unavailable."""
    results: List[Dict[str, str]] = []
    try:
        url = f"https://news.google.com/rss/search?q={urllib.parse.quote(query)}&hl=en&gl=US&ceid=US:en"
        req = urllib.request.Request(url, headers={"User-Agent": "JuliusSearch/2.0"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            xml = resp.read().decode("utf-8", errors="replace")
        for item_body in re.findall(r"<item>(.*?)</item>", xml, re.DOTALL)[:max_results]:
            t_m = re.search(r"<title>(.*?)</title>", item_body, re.DOTALL)
            l_m = re.search(r"<link>(.*?)</link>", item_body, re.DOTALL)
            d_m = re.search(r"<pubDate>(.*?)</pubDate>", item_body, re.DOTALL)
            title = _html.unescape(re.sub(r"<[^>]+>", "", t_m.group(1))).strip() if t_m else ""
            link = _html.unescape(l_m.group(1)).strip() if l_m else ""
            pub = _html.unescape(d_m.group(1)).strip() if d_m else ""
            if title and link:
                results.append({
                    "title": title,
                    "url": link,
                    "snippet": f"Published: {pub}" if pub else title,
                    "source": "Google News RSS",
                })
    except Exception as exc:
        logger.debug("Google News RSS fallback failed: %s", exc)
    return results


def perform_live_search(
    query: str,
    max_results: int = 6,
    freshness: Optional[str] = None,
    topic: str = "auto",
    domains: Optional[List[str]] = None,
    workspace: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Aggregate live search results via the TS federated search engine with Python fallback."""
    if not query or not query.strip():
        return []
    if is_local_only_residency(workspace):
        logger.info("Blocked outbound live search under data_residency='local_only'")
        return []

    ts_resp = invoke_ts_search_cli(
        "web_search",
        {
            "query": query.strip(),
            "max_results": max_results,
            "freshness": freshness,
            "topic": topic,
            "domains": domains or [],
        },
        timeout_s=12.0,
    )
    if ts_resp and ts_resp.get("ok") and isinstance(ts_resp.get("result"), dict):
        res_obj = ts_resp["result"]
        raw_items = res_obj.get("results") or []
        if raw_items:
            formatted: List[Dict[str, Any]] = []
            for item in raw_items[:max_results]:
                engines = item.get("engines") or [item.get("engine") or "web"]
                formatted.append({
                    "title": str(item.get("title") or ""),
                    "url": str(item.get("url") or ""),
                    "snippet": str(item.get("snippet") or ""),
                    "source": ", ".join(str(e) for e in engines),
                    "engines": engines,
                    "published_at": item.get("publishedAt"),
                    "score": item.get("score", 0.0),
                    "latency_ms": res_obj.get("latencyMs", 0),
                    "cache_hit": res_obj.get("cacheHit", False),
                })
            return formatted

    # Pure-Python fallback
    combined: List[Dict[str, Any]] = []
    combined.extend(_search_google_news_rss_fallback(query, max_results=3))
    combined.extend(search_wikipedia_live(query, max_results=2))
    web_hits = search_duckduckgo_live(query, max_results=3)
    for w in web_hits:
        if not any(w["snippet"][:40].lower() in c["snippet"].lower() for c in combined):
            combined.append(w)

    return combined[:max_results]


def format_search_context(query: str, hits: List[Dict[str, Any]]) -> str:
    """Format live search results into a clean context string for LLM grounding."""
    dt_str = get_current_datetime_str()
    lines = [f"[Live Internet & Knowledge Search Grounding — {dt_str}]:"]
    for i, h in enumerate(hits, 1):
        url_part = f" — {h['url']}" if h.get("url") else ""
        lines.append(f"{i}. [{h['title']}] ({h['source']}){url_part}: {h['snippet']}")
    return "\n".join(lines)
