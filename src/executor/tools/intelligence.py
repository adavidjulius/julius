"""Semantic search, AST symbol inspection, subagents, workflows, teamwork, and vision stubs."""
from __future__ import annotations

import logging
import re as _re_module
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from src.action_executor import ActionExecutor, ActionResult

logger = logging.getLogger(__name__)


def _result(executor: "ActionExecutor", **kwargs: Any) -> "ActionResult":
    from src.action_executor import ActionResult

    return ActionResult(**kwargs)


def search_semantic(executor: "ActionExecutor", query: str) -> "ActionResult":
    """Search workspace files semantically using RAG."""
    try:
        executor._rag.index_workspace()
        results = executor._rag.search_semantic(query, limit=5)
        if not results:
            return _result(executor, success=True, output="No semantically relevant chunks found in workspace.", action="search_semantic")
        output_parts = []
        for match in sorted(results, key=lambda x: x["score"], reverse=True):
            filepath = match["filepath"]
            score = match["score"]
            lines_str = f"Lines {match['start_line']}-{match['end_line']}"
            chunk_type = f" ({match['chunk_type']} symbol: {match['symbol_name']})" if match["symbol_name"] else ""
            output_parts.append(f"--- File: {filepath} ({lines_str}){chunk_type} [Relevance: {score:.2f}] ---\n{match['text_content']}\n")
        return _result(executor, success=True, output="\n".join(output_parts), action="search_semantic")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error in semantic search: {exc}", action="search_semantic", error=str(exc))


def read_symbol(executor: "ActionExecutor", path: str, symbol_name: str) -> "ActionResult":
    """Extract a single function or class by name using AST parsing."""
    from src.action_executor import _AST_AVAILABLE

    if not _AST_AVAILABLE:
        return _result(executor, success=False, output="AST parser unavailable. Install tree-sitter or use read_file instead.", action="read_symbol", error="ast_unavailable")
    try:
        from src.ast_parser import extract_symbol, list_symbols as _list_symbols

        resolved = executor._resolve_path(path)
        symbols = _list_symbols(resolved)
        if not symbols:
            return _result(executor, success=False, output=f"No parseable symbols found in {path}. Use read_file instead.", action="read_symbol", error="no_symbols")
        symbol = extract_symbol(resolved, symbol_name)
        if symbol is None:
            names = ", ".join(s.name for s in symbols[:20])
            return _result(executor, success=False, output=f'Symbol "{symbol_name}" not found in {path}.\nAvailable symbols: {names}', action="read_symbol", error="symbol_not_found")
        header = f"Symbol: {symbol.kind} {symbol.name}\nFile: {path} (lines {symbol.start_line}–{symbol.end_line})\n---\n"
        return _result(executor, success=True, output=header + symbol.source, action="read_symbol")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error extracting symbol: {exc}", action="read_symbol", error=str(exc))


def list_symbols_tool(executor: "ActionExecutor", path: str) -> "ActionResult":
    """List all functions and classes in a source file."""
    from src.action_executor import _AST_AVAILABLE

    if not _AST_AVAILABLE:
        return _result(executor, success=False, output="AST parser unavailable. Install tree-sitter or use read_file instead.", action="list_symbols", error="ast_unavailable")
    try:
        from src.ast_parser import list_symbols as _list_symbols

        resolved = executor._resolve_path(path)
        symbols = _list_symbols(resolved)
        if not symbols:
            return _result(executor, success=True, output=f"No symbols found in {path} (unsupported file type or empty file).", action="list_symbols")
        lines = [f"Symbols in {path}:", ""]
        for s in symbols:
            lines.append(f"  {s.kind:10s} {s.name}  (lines {s.start_line}–{s.end_line})")
        return _result(executor, success=True, output="\n".join(lines), action="list_symbols")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error listing symbols: {exc}", action="list_symbols", error=str(exc))


def canonical_agent(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    from src.coordinator.workflow_engine import WorkflowEngine

    engine = WorkflowEngine(workspace_root=executor.workspace_root)
    res = engine.run_subagent(
        prompt=args.get("prompt", ""),
        description=args.get("description", "subagent task"),
        subagent_type=args.get("subagent_type", "general-purpose"),
        isolation=args.get("isolation"),
        model=args.get("model"),
        effort=args.get("effort"),
    )
    return _result(executor, success=res.success, output=res.conclusion, action="Agent", data={"subagent_id": res.subagent_id, "duration_s": res.duration_s, "worktree": res.worktree_path})


def canonical_workflow(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    from src.coordinator.workflow_engine import WorkflowEngine

    engine = WorkflowEngine(workspace_root=executor.workspace_root)
    res = engine.execute_workflow(script=args.get("script", ""), name=args.get("name"), args=args.get("args"))
    return _result(
        executor,
        success=res.success,
        output=f"Workflow '{res.name}': {res.output}" if res.success else f"Workflow error: {res.error}",
        action="Workflow",
        data={"phases": res.phases_completed, "agent_calls": res.agent_calls_count, "duration_s": res.duration_s},
    )


def execute_explore_subagent(executor: "ActionExecutor", prompt: str, description: str) -> str:
    """Read-only workspace search & symbol inspection for explore subagents."""
    ws = Path(executor.workspace_root).resolve()
    target_dir = ws
    scope_match = _re_module.search(r"\b(?:in|under)\s+([a-zA-Z0-9_\-\./\\]+)", prompt, _re_module.IGNORECASE)
    if scope_match:
        scope_norm = scope_match.group(1).replace("\\", "/").rstrip("/")
        candidate = (ws / scope_norm).resolve()
        if candidate.exists() and candidate.is_dir() and (ws == candidate or ws in candidate.parents):
            target_dir = candidate

    stop_words = {
        "find", "all", "in", "the", "for", "defining", "defined", "definition", "definitions",
        "where", "search", "show", "get", "files", "file", "codebase", "workspace", "scan",
        "locate", "check", "report", "status", "project", "repo", "with", "and", "or", "of",
        "to", "is", "are", "class", "classes", "def", "function", "functions", "method",
        "methods", "src", "tests", "test", "dir", "directory", "folder", "implementation", "implementing",
    }
    if scope_match:
        for p in scope_match.group(1).replace("\\", "/").rstrip("/").lower().split("/"):
            if p:
                stop_words.add(p)

    terms: list[str] = []
    for sym in _re_module.findall(r"(?:where|how)\s+([a-zA-Z0-9_]+)\s+is\s+defined", prompt, _re_module.IGNORECASE):
        terms.extend([f"class {sym}", f"def {sym}", sym])
    for q in _re_module.findall(r"['\"]([^'\"]+)['\"]", prompt):
        if q.strip():
            terms.append(q.strip())
    for fn in _re_module.findall(r"(?:def|function|defining)\s+([a-zA-Z0-9_]+)", prompt):
        terms.extend([f"def {fn}", fn])
    for call in _re_module.findall(r"\b([a-zA-Z0-9_]+)\(\)", prompt):
        if call not in ("def", "in", "for", "if", "and", "or"):
            terms.extend([f"def {call}", call])
    for cls in _re_module.findall(r"\b(?:class)\s+([a-zA-Z0-9_]+)", prompt):
        terms.append(f"class {cls}")
    for w in _re_module.findall(r"[a-zA-Z0-9_\-\.]+", prompt.lower()):
        if len(w) > 2 and w not in stop_words and w not in terms:
            terms.append(w)

    ignore_parts = {".git", "__pycache__", "node_modules", ".venv", "venv", "dist", "build", ".pytest_cache", ".julius"}
    valid_exts = {".py", ".ts", ".tsx", ".js", ".json", ".md", ".yaml", ".yml", ".toml", ".sh"}

    matches_by_file: dict[str, list[tuple[int, str]]] = {}
    files_scanned = 0
    for path in target_dir.rglob("*"):
        if not path.is_file() or any(part in ignore_parts for part in path.parts):
            continue
        if path.suffix not in valid_exts and not any(part in ("bin", "scripts") for part in path.parts):
            continue
        files_scanned += 1
        if files_scanned > 300:
            break
        try:
            rel_p = path.relative_to(ws).as_posix()
        except ValueError:
            rel_p = path.as_posix()
        if not terms:
            if path.name in ("package.json", "pyproject.toml", "README.md", "PROJECT.md", "setup.py", "Cargo.toml"):
                matches_by_file[rel_p] = [(1, f"Project manifest: {path.name}")]
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="ignore")
            for term in terms:
                pattern = rf"\b{_re_module.escape(term)}\b" if term.isalnum() else _re_module.escape(term)
                if _re_module.search(pattern, content, _re_module.IGNORECASE):
                    for line_no, line in enumerate(content.splitlines(), start=1):
                        if _re_module.search(pattern, line, _re_module.IGNORECASE):
                            matches_by_file.setdefault(rel_p, []).append((line_no, line.strip()[:100]))
                            if len(matches_by_file[rel_p]) >= 3:
                                break
                    if sum(len(v) for v in matches_by_file.values()) >= 25:
                        break
        except OSError:
            continue
        if sum(len(v) for v in matches_by_file.values()) >= 25:
            break

    def _priority(item: tuple[str, list[tuple[int, str]]]) -> tuple[int, str]:
        fname, occs = item
        has_def = any("def " in text or "class " in text for _, text in occs)
        has_name = any(t.lower() in fname.lower() for t in terms)
        score = -3 if (has_def and has_name) else (-2 if has_def else (-1 if has_name else 0))
        return (score, fname)

    sorted_matches = dict(sorted(matches_by_file.items(), key=_priority))
    total_matches = sum(len(v) for v in sorted_matches.values())
    scope_desc = f"{target_dir.relative_to(ws)}" if target_dir != ws else "workspace"
    if sorted_matches:
        lines = [
            f"Codebase exploration complete for '{description}'.",
            f"Query: '{prompt}' (Scope: {scope_desc}, scanned {files_scanned} files, {total_matches} matches found):",
        ]
        for fpath, occurrences in list(sorted_matches.items())[:10]:
            for lno, text in occurrences[:2]:
                lines.append(f"  - {fpath}:{lno} → {text}")
        if len(sorted_matches) > 10:
            lines.append(f"  ... and {len(sorted_matches) - 10} more files.")
        return "\n".join(lines)
    return f"Codebase exploration completed for '{description}'. Scanned {files_scanned} files across {scope_desc} for '{prompt}'. No matching definitions or references found."


def execute_general_subagent(executor: "ActionExecutor", prompt: str, description: str, session_id: str) -> str:
    sub_policy = executor.get_subagent_policy()
    if sub_policy.get("subagent") != "deny" or sub_policy.get("question") != "deny":
        raise RuntimeError("Anti-recursion policy violation: subagents must deny subagent and question.")
    runner = getattr(executor, "_subagent_runner", None)
    if not callable(runner):
        raise RuntimeError(f"General subagent '{description}' cannot execute without a bound LLM runner (not_implemented).")
    from src.coordinator.workflow_engine import WorkflowEngine

    engine = WorkflowEngine(workspace_root=executor.workspace_root)
    return engine.run_subagent(prompt=prompt, description=description, subagent_type="general-purpose", execute_inline=runner).conclusion


def canonical_subagent(executor: "ActionExecutor", payload: Any) -> dict[str, Any]:
    """Execute validated general/explore subagent with recursion and state guards."""
    if not isinstance(payload, dict):
        return {"status": "error", "error": f"Invalid payload: expected dict mapping, got {type(payload).__name__}."}

    raw_agent = payload.get("agent") or payload.get("subagent_type")
    raw_prompt = payload.get("prompt")
    raw_desc = payload.get("description")

    agent_type = str(raw_agent).strip().lower() if raw_agent is not None and not isinstance(raw_agent, (list, dict, set, tuple)) else ""
    prompt = str(raw_prompt).strip() if raw_prompt is not None and not isinstance(raw_prompt, (list, dict, set, tuple)) else ""
    desc_str = str(raw_desc).strip() if raw_desc is not None and not isinstance(raw_desc, (list, dict, set, tuple)) else ""
    description = desc_str or f"{agent_type or 'subagent'} task"

    if not prompt:
        return {"status": "error", "error": "Subagent prompt cannot be empty or whitespace only."}
    if agent_type not in ("general", "explore"):
        return {"status": "error", "error": f"Invalid subagent type '{agent_type}'. Permitted types are 'general' and 'explore'."}

    parent_id = None
    if payload.get("parent_id"):
        parent_id = str(payload["parent_id"]).strip()
    elif getattr(executor, "current_task_id", None):
        parent_id = str(executor.current_task_id)
    elif getattr(executor, "_current_action_id", None):
        parent_id = str(executor._current_action_id)

    session_id = f"sub_{uuid.uuid4().hex[:12]}"
    from src.memory.working_state import TaskWorkingState, WorkingStateManager

    ws_mgr = getattr(executor, "working_state_mgr", None)
    if ws_mgr is None:
        try:
            ws_mgr = WorkingStateManager(executor.workspace_root)
        except Exception as exc:
            logger.debug("WorkingStateManager unavailable for subagent: %s", exc)
            ws_mgr = None

    if ws_mgr is not None:
        try:
            ws_mgr.save_working_state(
                TaskWorkingState(
                    task_id=session_id,
                    project_id=parent_id or "default_project",
                    goal=prompt,
                    current_plan=description,
                    parent_id=parent_id,
                    status="in_progress",
                    last_updated=time.time(),
                )
            )
        except Exception as ws_err:
            logger.warning("Failed to record child session in WorkingStateManager: %s", ws_err)

    output = ""
    status = "completed"
    try:
        if agent_type == "explore":
            output = executor._execute_explore_subagent(prompt, description)
        else:
            output = executor._execute_general_subagent(prompt, description, session_id)
    except Exception as exc:
        status = "failed"
        output = f"Subagent execution failed: {exc}"

    if ws_mgr is not None:
        try:
            if status == "completed":
                ws_mgr.mark_completed(session_id, summary=output[:500])
            else:
                st = ws_mgr.get_working_state(session_id)
                if st:
                    st.status = "failed"
                    st.blockers.append(output[:500])
                    ws_mgr.save_working_state(st)
        except Exception as exc:
            logger.debug("Subagent terminal state update failed: %s", exc)

    return {"session_id": session_id, "status": status, "output": output}


def run_teamwork(executor: "ActionExecutor", goal: str, personas: list[str] | None = None) -> "ActionResult":
    try:
        from src.coordinator.agent_teamwork import get_teamwork_dispatcher

        report = get_teamwork_dispatcher().execute_mission(goal=goal, personas=personas)
        return _result(executor, success=report.success, output=report.format_markdown(), action="run_teamwork", data=report.to_dict())
    except Exception as exc:
        return _result(executor, success=False, output=f"Error executing teamwork swarm: {exc}", action="run_teamwork", error=str(exc))


def generate_image(executor: "ActionExecutor", prompt: str, output_path: str = "") -> "ActionResult":
    """Generate an image (requires external image-generation provider integration)."""
    return _result(
        executor,
        success=False,
        output="Image generation is not configured in ActionExecutor (not_implemented).",
        action="generate_image",
        error="not_implemented",
    )


def analyze_image(executor: "ActionExecutor", image_path: str, prompt: str = "Analyze this image") -> "ActionResult":
    """Inspect image (requires multimodal vision model call via WebAgent/Router)."""
    try:
        resolved = executor._resolve_path(image_path, mode="read")
        if not Path(resolved).exists():
            return _result(executor, success=False, output=f"Image file not found: {image_path}", action="analyze_image", error="not_found")
        return _result(
            executor,
            success=False,
            output="Direct image analysis is not implemented in ActionExecutor; attach the image to a multimodal turn (not_implemented).",
            action="analyze_image",
            error="not_implemented",
        )
    except Exception as exc:
        return _result(executor, success=False, output=f"Error analyzing image: {exc}", action="analyze_image", error=str(exc))
