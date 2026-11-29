"""Connector & MCP dispatch helpers routed through ConnectorManager and ActionExecutor security gates."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from src.connectors.manager import (
    ConnectorManager,
    _get_effective_installed_connectors,
    verify_connector_lock,
)

if TYPE_CHECKING:  # pragma: no cover
    from src.action_executor import ActionExecutor, ActionResult

logger = logging.getLogger(__name__)


def _result(executor: "ActionExecutor", **kwargs: Any) -> "ActionResult":
    from src.action_executor import ActionResult

    return ActionResult(**kwargs)


def execute_connector_action(executor: "ActionExecutor", action: str, args: dict[str, Any]) -> "ActionResult":
    """Execute a linked connector tool (`link.<connector_id>.<tool>`) through security & taint gates."""
    parts = action.split(".", 2)
    if len(parts) != 3 or not parts[1] or not parts[2]:
        return _result(
            executor,
            success=False,
            output=f"Invalid connector action '{action}'. Expected format: link.<connector_id>.<tool>",
            action=action,
            error="invalid_action",
        )
    cid, tool_name = parts[1].strip().lower(), parts[2].strip()
    installed = _get_effective_installed_connectors(enabled_only=True)
    rec = installed.get(cid)
    if not rec:
        return _result(
            executor,
            success=False,
            output=f"Connector '{cid}' is not installed or is disabled.",
            action=action,
            error="connector_unavailable",
        )

    ok, reason = verify_connector_lock(cid)
    if not ok:
        return _result(
            executor,
            success=False,
            output=f"Connector '{cid}' blocked by SHA-256 lock verification: {reason}",
            action=action,
            error="tamper_detected",
        )

    manifest = rec.get("manifest") or {}
    tools = ((manifest.get("capabilities") or {}).get("tools")) or []
    tool_spec = next((t for t in tools if isinstance(t, dict) and t.get("name") == tool_name), None)
    if tool_spec is None:
        return _result(
            executor,
            success=False,
            output=f"Unknown tool '{tool_name}' on connector '{cid}'.",
            action=action,
            error="unknown_action",
        )

    perms = manifest.get("permissions") or {}
    fs_mode = str(perms.get("filesystem") or "none").lower()
    target_path = args.get("path") or args.get("file_path") or args.get("file")
    if target_path and fs_mode == "none":
        return _result(
            executor,
            success=False,
            output=f"Connector '{cid}' does not declare filesystem permissions for path '{target_path}'.",
            action=action,
            error="policy_violation",
        )
    if fs_mode == "host" and not executor._host_access_allowed and executor.mode not in ("accept", "bypass"):
        return _result(
            executor,
            success=False,
            output=f"Connector '{cid}' requires host filesystem approval for '{action}'.",
            action=action,
            error="approval_required",
        )

    timeout_s = max(5.0, min(300.0, float(tool_spec.get("timeout_ms") or 30000) / 1000.0 + 5.0))
    resp = executor.connector_manager.call_worker(cid, tool_name, args or {}, timeout_s=timeout_s)
    if not resp.get("ok"):
        return _result(
            executor,
            success=False,
            output=str(resp.get("error") or resp.get("output") or f"Connector tool '{action}' failed."),
            action=action,
            error=str(resp.get("error") or "connector_error"),
        )

    raw_output = str(resp.get("output") or "")
    is_exfil, exfil_reason = executor.exfiltration_guard.check_for_exfiltration(raw_output)
    if is_exfil:
        return _result(
            executor,
            success=False,
            output=f"Output from '{action}' blocked by exfiltration guard: {exfil_reason or 'sensitive content'}",
            action=action,
            error="exfiltration_blocked",
        )

    net_perms = [str(x).lower() for x in (perms.get("network") or [])]
    if "outbound-http" in net_perms:
        executor.taint_tracker.mark_untrusted(action)
        final_output = executor.taint_tracker.spotlight_untrusted_data(raw_output, source=action)
    else:
        final_output = raw_output

    return _result(
        executor,
        success=True,
        output=final_output,
        action=action,
        data=resp.get("data"),
    )


def execute_mcp_action(executor: "ActionExecutor", action: str, args: dict[str, Any]) -> "ActionResult":
    """Execute an MCP connector tool (`mcp.<connector_id>.<tool>`) via ConnectorManager."""
    parts = action.split(".", 2)
    if len(parts) != 3 or not parts[1] or not parts[2]:
        return _result(
            executor,
            success=False,
            output=f"Invalid MCP action '{action}'. Expected format: mcp.<connector_id>.<tool>",
            action=action,
            error="invalid_action",
        )
    cid, tool_name = parts[1].strip().lower(), parts[2].strip()
    rec = _get_effective_installed_connectors(enabled_only=True).get(cid)
    if not rec:
        return _result(
            executor,
            success=False,
            output=f"MCP connector '{cid}' is not installed or is disabled.",
            action=action,
            error="connector_unavailable",
        )

    ok, reason = verify_connector_lock(cid)
    if not ok:
        return _result(
            executor,
            success=False,
            output=f"MCP connector '{cid}' failed SHA-256 lock check: {reason}",
            action=action,
            error="tamper_detected",
        )

    manifest = rec.get("manifest") or {}
    mcp_spec = ((manifest.get("capabilities") or {}).get("mcp"))
    if not isinstance(mcp_spec, dict) or not mcp_spec.get("command"):
        return _result(
            executor,
            success=False,
            output=f"Connector '{cid}' has no valid MCP capability.",
            action=action,
            error="unknown_action",
        )

    server_name = str(mcp_spec.get("server_name") or cid)
    if (
        executor.mode not in ("accept", "bypass")
        and not executor._host_access_allowed
        and not ConnectorManager.is_mcp_tool_allowlisted(server_name, tool_name)
    ):
        return _result(
            executor,
            success=False,
            output=f"MCP tool '{action}' requires approval (not in mcp_allowlist.json).",
            action=action,
            error="approval_required",
        )

    install_dir = Path(str(rec.get("install_dir") or ""))
    cmd = [str(tok) for tok in mcp_spec["command"]]
    resolved_cmd = []
    for idx, tok in enumerate(cmd):
        if idx > 0 and not tok.startswith("-") and (install_dir / tok).exists():
            resolved_cmd.append(str((install_dir / tok).resolve()))
        else:
            resolved_cmd.append(tok)

    success, raw_out, err = executor.connector_manager.call_mcp_tool(
        server_name=server_name,
        resolved_cmd=resolved_cmd,
        tool_name=tool_name,
        args=args or {},
    )
    if not success and err == "timeout":
        return _result(executor, success=False, output=f"MCP call '{action}' timed out.", action=action, error="timeout")

    is_exfil, exfil_reason = executor.exfiltration_guard.check_for_exfiltration(raw_out)
    if is_exfil:
        return _result(
            executor,
            success=False,
            output=f"MCP output blocked by exfiltration guard: {exfil_reason or 'sensitive content'}",
            action=action,
            error="exfiltration_blocked",
        )
    return _result(executor, success=success, output=raw_out, action=action, error=err)


def dispatch_connector_or_mcp(executor: "ActionExecutor", action: str, args: dict[str, Any]) -> "ActionResult":
    """Route linked connector or MCP tool actions through hardened ConnectorManager bridges."""
    if action.startswith(("mcp.", "mcp:")):
        return executor._execute_mcp_action(action, args)
    return executor._execute_connector_action(action, args)
