"""Outbound web search, URL fetching, link verification, and SSRF/taint guards."""
from __future__ import annotations

import html
import ipaddress
import os
import re as _re_module
import socket
import urllib.parse
import urllib.request
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from src.action_executor import ActionExecutor, ActionResult


def _result(executor: "ActionExecutor", **kwargs: Any) -> "ActionResult":
    from src.action_executor import ActionResult

    return ActionResult(**kwargs)


def validate_public_url(url: str) -> tuple[bool, str]:
    """Validate that URL targets a public network address (SSRF prevention)."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False, f"Invalid URL scheme '{parsed.scheme}'. Must start with http:// or https://"
    host = (parsed.hostname or "").strip().rstrip(".")
    if not host:
        return False, f"URL '{url}' is missing a valid hostname."
    if os.getenv("JULIUS_ALLOW_PRIVATE_FETCH") == "1":
        return True, ""
    if host.lower() in ("localhost", "ip6-localhost", "metadata.google.internal", "metadata"):
        return False, f"Blocked private/local metadata host '{host}' (SSRF policy)."

    def _is_disallowed_ip(ip_str: str) -> bool:
        ip_obj = ipaddress.ip_address(ip_str.split("%", 1)[0])
        return bool(
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        )

    try:
        if _is_disallowed_ip(host):
            return False, f"Blocked non-public IP address '{host}' (SSRF policy)."
        return True, ""
    except ValueError:
        pass

    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        return False, f"DNS resolution failed for '{host}': {exc}"
    if not infos:
        return False, f"No IP addresses resolved for '{host}'."
    for _, _, _, _, sockaddr in infos:
        addr = sockaddr[0]
        try:
            if _is_disallowed_ip(addr):
                return False, f"Blocked DNS target '{host}' resolving to private/internal IP '{addr}' (SSRF policy)."
        except ValueError:
            return False, f"Unrecognized IP address '{addr}' resolved for '{host}'."
    return True, ""


def check_web_residency(executor: "ActionExecutor", action_name: str) -> "ActionResult | None":
    """Enforce data_residency == 'local_only' before any outbound web request."""
    from src.services.live_search import is_local_only_residency

    if is_local_only_residency(executor.workspace_root):
        return _result(
            executor,
            success=False,
            output=f"Outbound web action '{action_name}' blocked by data_residency='local_only' policy.",
            action=action_name,
            error="policy_violation",
        )
    return None


def wrap_untrusted_web_output(
    executor: "ActionExecutor",
    action_name: str,
    source_label: str,
    raw_output: str,
) -> tuple[bool, str, str | None]:
    """Scan web output for exfiltration patterns and wrap with TaintTracker spotlighting."""
    is_exfil, exfil_reason = executor.exfiltration_guard.check_for_exfiltration(raw_output)
    if is_exfil:
        return False, f"Output from '{action_name}' blocked by exfiltration guard: {exfil_reason or 'sensitive content'}", "exfiltration_blocked"
    executor.taint_tracker.mark_untrusted(source_label)
    spotlighted = executor.taint_tracker.spotlight_untrusted_data(raw_output, source=source_label)
    return True, spotlighted, None


def web_search(
    executor: "ActionExecutor",
    query: str,
    max_results: int = 6,
    freshness: str | None = None,
    topic: str = "auto",
    domains: list[str] | None = None,
) -> "ActionResult":
    """Run zero-API-key federated live web search across free engines and spotlight output."""
    blocked = executor._check_web_residency("web_search")
    if blocked is not None:
        return blocked

    q = str(query or "").strip()
    if not q:
        return _result(executor, success=False, output="web_search requires a non-empty 'query' string.", action="web_search", error="invalid_arguments")

    try:
        from src.services.live_search import invoke_ts_search_cli, perform_live_search

        limit = max(1, min(20, int(max_results or 6)))
        dom_list = [str(d).strip() for d in (domains or []) if str(d).strip()]
        ts_resp = invoke_ts_search_cli(
            "web_search",
            {
                "query": q,
                "max_results": limit,
                "freshness": freshness,
                "topic": topic or "auto",
                "domains": dom_list,
            },
            timeout_s=12.0,
        )

        data_payload: dict[str, Any] | None = None
        lines: list[str] = []

        if ts_resp and ts_resp.get("ok") and isinstance(ts_resp.get("result"), dict):
            res_obj = ts_resp["result"]
            data_payload = res_obj
            items = res_obj.get("results") or []
            engines_used = ", ".join(res_obj.get("enginesUsed") or []) or "none"
            lines.append(
                f"Web Search Results for {q!r} "
                f"(topic={res_obj.get('topic', topic)}, engines={engines_used}, "
                f"latency={res_obj.get('latencyMs', 0)}ms, cache_hit={bool(res_obj.get('cacheHit', False))}):"
            )
            for i, item in enumerate(items[:limit], 1):
                engs = ", ".join(item.get("engines") or [item.get("engine") or "web"])
                pub = f" · {item['publishedAt']}" if item.get("publishedAt") else ""
                lines.append(f"[{i}] {item.get('title', '')}")
                lines.append(f"    URL: {item.get('url', '')}")
                lines.append(f"    Source: {engs}{pub}")
                if item.get("snippet"):
                    lines.append(f"    Snippet: {item['snippet']}")
            if not items:
                lines.append("No results returned from active search engines.")
        else:
            hits = perform_live_search(
                q,
                max_results=limit,
                freshness=freshness,
                topic=topic or "auto",
                domains=dom_list,
                workspace=executor.workspace_root,
            )
            data_payload = {"query": q, "results": hits, "fallback": "python"}
            lines.append(f"Web Search Results for {q!r} (fallback):")
            for i, h in enumerate(hits, 1):
                lines.append(f"[{i}] {h.get('title', '')}")
                if h.get("url"):
                    lines.append(f"    URL: {h['url']}")
                lines.append(f"    Source: {h.get('source', 'web')}")
                if h.get("snippet"):
                    lines.append(f"    Snippet: {h['snippet']}")
            if not hits:
                lines.append("No results returned.")

        raw_output = "\n".join(lines)
        ok, wrapped, err_code = executor._wrap_untrusted_web_output("web_search", f"web_search:{q[:60]}", raw_output)
        if not ok:
            return _result(executor, success=False, output=wrapped, action="web_search", error=err_code)
        return _result(executor, success=True, output=wrapped, action="web_search", data=data_payload)
    except Exception as exc:
        return _result(executor, success=False, output=f"Error in web_search for '{q}': {exc}", action="web_search", error=str(exc))


def verify_link(executor: "ActionExecutor", url: str) -> "ActionResult":
    """Verify whether an external HTTP(S) URL is reachable with SSRF & taint protection."""
    blocked = executor._check_web_residency("verify_link")
    if blocked is not None:
        return blocked

    u = str(url or "").strip()
    if not (u.startswith("http://") or u.startswith("https://")):
        return _result(executor, success=False, output=f"Invalid URL '{u}'. Must start with http:// or https://", action="verify_link", error="invalid_url")

    ok, ssrf_reason = executor._validate_public_url(u)
    if not ok:
        return _result(executor, success=False, output=ssrf_reason, action="verify_link", error="security_violation")

    try:
        from src.services.live_search import invoke_ts_search_cli

        ts_resp = invoke_ts_search_cli("verify_link", {"url": u}, timeout_s=12.0)
        if ts_resp and ts_resp.get("ok") and isinstance(ts_resp.get("result"), dict):
            res_obj = ts_resp["result"]
            if res_obj.get("error") and "SSRF policy" in str(res_obj["error"]):
                return _result(executor, success=False, output=str(res_obj["error"]), action="verify_link", error="security_violation")
            raw_lines = [
                f"Link Verification for {u}:",
                f"  Reachable    : {bool(res_obj.get('reachable'))}",
                f"  Status Code  : {res_obj.get('statusCode')}",
                f"  Final URL    : {res_obj.get('finalUrl', u)}",
                f"  Content-Type : {res_obj.get('contentType', '') or 'unknown'}",
                f"  Title        : {res_obj.get('title', '') or '(none)'}",
                f"  Last-Modified: {res_obj.get('lastModified') or 'unknown'}",
                f"  Latency      : {res_obj.get('latencyMs', 0)}ms",
            ]
            if res_obj.get("error"):
                raw_lines.append(f"  Error        : {res_obj['error']}")
            safe_ok, wrapped, err_code = executor._wrap_untrusted_web_output("verify_link", f"verify:{u[:80]}", "\n".join(raw_lines))
            if not safe_ok:
                return _result(executor, success=False, output=wrapped, action="verify_link", error=err_code)
            return _result(executor, success=True, output=wrapped, action="verify_link", data=res_obj)

        req = urllib.request.Request(u, method="HEAD", headers={"User-Agent": "JuliusLinkVerifier/2.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw_out = f"Link Verification for {u}:\n  Reachable: True\n  Status Code: {resp.status}\n  Final URL: {resp.geturl()}"
        safe_ok, wrapped, err_code = executor._wrap_untrusted_web_output("verify_link", f"verify:{u[:80]}", raw_out)
        if not safe_ok:
            return _result(executor, success=False, output=wrapped, action="verify_link", error=err_code)
        return _result(executor, success=True, output=wrapped, action="verify_link")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error verifying URL '{u}': {exc}", action="verify_link", error=str(exc))


def github_inspect(
    executor: "ActionExecutor",
    target: str,
    mode: str = "overview",
    path: str = "",
    query: str = "",
) -> "ActionResult":
    """Inspect a GitHub repository, release feed, raw file, tree, or issues."""
    blocked = executor._check_web_residency("github_inspect")
    if blocked is not None:
        return blocked

    tgt = str(target or "").strip()
    if not tgt:
        return _result(executor, success=False, output="github_inspect requires a 'target' ('owner/repo' or GitHub URL).", action="github_inspect", error="invalid_arguments")

    try:
        from src.services.live_search import invoke_ts_search_cli

        payload: dict[str, object] = {"target": tgt}
        if mode:
            payload["mode"] = mode
        if path:
            payload["path"] = path
        if query:
            payload["query"] = query

        ts_resp = invoke_ts_search_cli("github_inspect", payload, timeout_s=15.0)
        if ts_resp and isinstance(ts_resp.get("result"), dict):
            res_obj = ts_resp["result"]
            if res_obj.get("error"):
                return _result(
                    executor,
                    success=False,
                    output=str(res_obj.get("markdown") or res_obj.get("error")),
                    action="github_inspect",
                    error=str(res_obj.get("error")),
                    data=res_obj,
                )
            raw_md = str(res_obj.get("markdown") or "")
            safe_ok, wrapped, err_code = executor._wrap_untrusted_web_output(
                "github_inspect",
                f"github:{res_obj.get('owner', '')}/{res_obj.get('repo', '')}",
                raw_md,
            )
            if not safe_ok:
                return _result(executor, success=False, output=wrapped, action="github_inspect", error=err_code)
            return _result(executor, success=True, output=wrapped, action="github_inspect", data=res_obj)

        return _result(executor, success=False, output=f"GitHub inspector unavailable for '{tgt}'.", action="github_inspect", error="ts_cli_unavailable")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error inspecting GitHub '{tgt}': {exc}", action="github_inspect", error=str(exc))


def fetch_url(executor: "ActionExecutor", url: str, max_chars: int | None = 16000) -> "ActionResult":
    """Fetch public web page or API as Markdown with SSRF, size cap, and taint guards."""
    max_raw_bytes = 2 * 1024 * 1024
    blocked = executor._check_web_residency("fetch_url")
    if blocked is not None:
        return blocked

    try:
        if not (url.startswith("http://") or url.startswith("https://")):
            return _result(executor, success=False, output=f"Invalid URL '{url}'. Must start with http:// or https://", action="fetch_url", error="invalid_url")

        ok, ssrf_reason = executor._validate_public_url(url)
        if not ok:
            return _result(executor, success=False, output=ssrf_reason, action="fetch_url", error="security_violation")

        limit = max_chars if max_chars and max_chars > 0 else 16000

        from src.services.live_search import invoke_ts_search_cli

        ts_resp = invoke_ts_search_cli("read_url", {"url": url, "max_chars": limit, "prefer_llms_txt": True}, timeout_s=15.0)
        if ts_resp and ts_resp.get("ok") and isinstance(ts_resp.get("result"), dict):
            res_obj = ts_resp["result"]
            if not res_obj.get("error"):
                title = str(res_obj.get("title") or "").strip()
                src_kind = str(res_obj.get("source") or "local_html")
                md_body = str(res_obj.get("markdown") or "")
                header = f"# {title}\nURL: {res_obj.get('finalUrl', url)}\nExtractor: {src_kind}\n\n" if title else f"URL: {res_obj.get('finalUrl', url)}\nExtractor: {src_kind}\n\n"
                raw_out = f"{header}{md_body}".strip()
                safe_ok, wrapped, err_code = executor._wrap_untrusted_web_output("fetch_url", f"web:{url[:80]}", raw_out)
                if not safe_ok:
                    return _result(executor, success=False, output=wrapped, action="fetch_url", error=err_code)
                return _result(executor, success=True, output=wrapped, action="fetch_url", data=res_obj)

        validate_fn = executor._validate_public_url

        class _SSRFSafeRedirectHandler(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req_obj, fp, code, msg, headers, newurl):
                red_ok, red_reason = validate_fn(newurl)
                if not red_ok:
                    raise PermissionError(red_reason)
                return super().redirect_request(req_obj, fp, code, msg, headers, newurl)

        opener = urllib.request.build_opener(_SSRFSafeRedirectHandler())
        req = urllib.request.Request(url, headers={"User-Agent": "Julius/2.0 (Engineering Agent)"})
        with opener.open(req, timeout=15) as resp:
            raw_bytes = resp.read(max_raw_bytes + 1)
            if len(raw_bytes) > max_raw_bytes:
                return _result(executor, success=False, output=f"Response exceeded 2 MiB size limit for '{url}'.", action="fetch_url", error="response_too_large")
            charset = resp.headers.get_content_charset() or "utf-8"
            text = raw_bytes.decode(charset, errors="replace")

        clean_text = _re_module.sub(r"<script.*?</script>", "", text, flags=_re_module.DOTALL | _re_module.IGNORECASE)
        clean_text = _re_module.sub(r"<style.*?</style>", "", clean_text, flags=_re_module.DOTALL | _re_module.IGNORECASE)
        clean_text = _re_module.sub(r"<[^>]+>", " ", clean_text)
        clean_text = html.unescape(clean_text)
        clean_text = _re_module.sub(r"[ \t]+", " ", clean_text)
        clean_text = _re_module.sub(r"\n\s*\n+", "\n\n", clean_text).strip()

        if len(clean_text) > limit:
            clean_text = clean_text[:limit] + f"\n\n[Truncated at {limit} characters]"

        safe_ok, wrapped, err_code = executor._wrap_untrusted_web_output("fetch_url", f"web:{url[:80]}", clean_text)
        if not safe_ok:
            return _result(executor, success=False, output=wrapped, action="fetch_url", error=err_code)
        return _result(executor, success=True, output=wrapped, action="fetch_url")
    except PermissionError as exc:
        return _result(executor, success=False, output=str(exc), action="fetch_url", error="security_violation")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error fetching URL '{url}': {exc}", action="fetch_url", error=str(exc))
