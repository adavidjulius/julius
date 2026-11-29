"""Task board, human interaction, notebook, worktree, teamwork, and subagent tool implementations."""
from __future__ import annotations

import json
import logging
import re as _re_module
import sys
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


def ask_human(executor: "ActionExecutor", question: str) -> "ActionResult":
    """Pause and ask the human operator a question."""
    print(f'\n{"=" * 60}')
    try:
        print("🤖 AGENT QUESTION:")
        print(f"   {question}")
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "ascii"
        safe_q = question.encode(enc, errors="replace").decode(enc, errors="replace")
        print("AGENT QUESTION:")
        print(f"   {safe_q}")
    print(f'{"=" * 60}')

    if getattr(executor, "on_ask_human", None):
        answer = executor.on_ask_human(question)
        return _result(executor, success=True, output=f"Human answered: {answer}", action="ask_human")

    if sys.stdin and sys.stdin.isatty():
        try:
            print("Your answer: ", end="", flush=True)
            answer = sys.stdin.readline().strip()
            return _result(executor, success=True, output=f"Human answered: {answer}", action="ask_human")
        except (EOFError, KeyboardInterrupt):
            return _result(executor, success=True, output="Human declined to answer (input interrupted).", action="ask_human")

    return _result(executor, success=True, output="Human declined to answer (non-interactive session).", action="ask_human")


def done(summary: str) -> "ActionResult":
    from src.action_executor import ActionResult

    return ActionResult(success=True, output=f"Task completed: {summary}", action="done")


def converse(message: str) -> "ActionResult":
    from src.action_executor import ActionResult

    return ActionResult(success=True, output=f"Response: {message}", action="converse")


def todo(executor: "ActionExecutor", items: list[dict[str, Any]]) -> "ActionResult":
    """Update and view the multi-step task checklist."""
    try:
        if not isinstance(items, list):
            return _result(executor, success=False, output="'items' must be a list", action="todo", error="invalid_args")

        executor._todo_list = items
        lines = ["Task Checklist:"]
        for item in items:
            item_id = item.get("id", "?")
            text = item.get("text", "")
            status = item.get("status", "pending")
            icon = {"done": "[x]", "in_progress": "[>]", "pending": "[ ]"}.get(status, "[?]")
            lines.append(f"  {icon} {item_id}: {text} ({status})")
        return _result(executor, success=True, output="\n".join(lines), action="todo", data=executor._todo_list)
    except Exception as exc:
        return _result(executor, success=False, output=f"Error in todo: {exc}", action="todo", error=str(exc))


def canonical_tool_search(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    from src.tools import resolve_tool_search

    query = args.get("query", "")
    max_results = int(args.get("max_results", 5))
    xml_result = resolve_tool_search(query, max_results=max_results)
    return _result(executor, success=True, output=xml_result, action="ToolSearch", data={"query": query})


def canonical_ask_user_question(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    questions = args.get("questions", [])
    if not questions:
        return _result(executor, success=False, output="No questions provided to AskUserQuestion.", action="AskUserQuestion", error="missing_questions")

    display_lines = ["Interactive User Questions:"]
    for q in questions:
        q_text = q.get("question", "")
        hdr = q.get("header", "Question")
        opts = [f"• {opt.get('label')}: {opt.get('description')}" for opt in q.get("options", [])]
        display_lines.append(f"\n[{hdr}] {q_text}\n" + "\n".join(opts))

    if hasattr(executor, "on_ask_user_question") and callable(executor.on_ask_user_question):
        answers = executor.on_ask_user_question(questions)
        return _result(executor, success=True, output=f"User answered: {answers}", action="AskUserQuestion", data=answers)

    return _result(executor, success=True, output="\n".join(display_lines), action="AskUserQuestion", data={"questions": questions})


def canonical_task_create(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    task_id = f"task_{uuid.uuid4().hex[:6]}"
    task_data = {
        "id": task_id,
        "title": args.get("title") or args.get("subject") or args.get("name") or "Untitled task",
        "description": args.get("description", ""),
        "status": "pending",
        "created_at": time.time(),
    }
    executor._tasks_board[task_id] = task_data
    return _result(executor, success=True, output=f"Created task '{task_id}': {task_data['title']}", action="TaskCreate", data=task_data)


def canonical_task_get(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    task_id = args.get("task_id", "")
    task = executor._tasks_board.get(task_id)
    if not task:
        if task_id in executor._background_tasks:
            bg = executor._background_tasks[task_id]
            return _result(
                executor,
                success=True,
                output=json.dumps({k: v for k, v in bg.items() if k not in ("cancel_event", "thread")}, indent=2),
                action="TaskGet",
                data=bg,
            )
        if hasattr(executor._shell, "get_detached_status"):
            det = executor._shell.get_detached_status(task_id)
            if det.get("status") != "terminated" or det.get("pid"):
                out = executor._shell.read_detached_output(task_id, tail_lines=50) if hasattr(executor._shell, "read_detached_output") else ""
                return _result(executor, success=True, output=f"Detached job '{task_id}' ({det.get('status')}):\n{out}", action="TaskGet", data={**det, "output": out})
        return _result(executor, success=False, output=f"Task '{task_id}' not found.", action="TaskGet", error="not_found")
    return _result(executor, success=True, output=json.dumps(task, indent=2), action="TaskGet", data=task)


def canonical_task_wait(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    import os

    task_id = str(args.get("task_id") or args.get("execution_id") or args.get("id") or "").strip()
    timeout = float(args.get("timeout") or 60.0)

    if not task_id:
        if executor._background_tasks:
            task_id = list(executor._background_tasks.keys())[-1]
        elif hasattr(executor._shell, "_detached_processes") and executor._shell._detached_processes:
            task_id = list(executor._shell._detached_processes.keys())[-1]

    if not task_id:
        return _result(executor, success=False, output="No running background jobs or tasks found to wait for.", action="TaskWait", error="no_active_tasks")

    task_exists = (
        task_id in executor._background_tasks
        or task_id in executor._tasks_board
        or (hasattr(executor._shell, "_detached_processes") and task_id in executor._shell._detached_processes)
    )
    if not task_exists and hasattr(executor._shell, "workspace_root"):
        meta_path = os.path.join(executor._shell.workspace_root, ".julius", "logs", f"detached_{task_id}.json")
        if os.path.exists(meta_path):
            task_exists = True

    if not task_exists:
        return _result(executor, success=False, output=f"Task or job '{task_id}' not found.", action="TaskWait", error="not_found")

    start_time = time.time()
    poll_interval = 0.5
    while time.time() - start_time < timeout:
        if task_id in executor._background_tasks:
            task = executor._background_tasks[task_id]
            status = task.get("status")
            if status in ("completed", "failed", "stopped", "timed_out"):
                output = task.get("output", "")
                succ = task.get("success", status == "completed")
                dur = round(time.time() - task.get("start_time", start_time), 1)
                return _result(
                    executor,
                    success=bool(succ),
                    output=f"Background job '{task_id}' finished ({status}) in {dur}s:\n{output}",
                    action="TaskWait",
                    data={"task_id": task_id, "status": status, "output": output, "duration_s": dur},
                )

        if hasattr(executor._shell, "get_detached_status"):
            det_status = executor._shell.get_detached_status(task_id)
            st = det_status.get("status")
            if (det_status.get("pid") is not None or task_id in getattr(executor._shell, "_detached_processes", {})) and st in ("completed", "terminated"):
                out = executor._shell.read_detached_output(task_id, tail_lines=200) if hasattr(executor._shell, "read_detached_output") else ""
                exit_code = det_status.get("exit_code", 0)
                dur = round(time.time() - start_time, 1)
                if task_id in executor._background_tasks:
                    executor._background_tasks[task_id]["status"] = st
                    executor._background_tasks[task_id]["output"] = out
                    executor._background_tasks[task_id]["success"] = exit_code == 0
                return _result(
                    executor,
                    success=(exit_code == 0),
                    output=f"Detached process '{task_id}' exited with code {exit_code} ({st}) in {dur}s:\n{out}",
                    action="TaskWait",
                    data={"task_id": task_id, "status": st, "exit_code": exit_code, "output": out, "duration_s": dur},
                )

        if task_id in executor._tasks_board:
            tb_task = executor._tasks_board[task_id]
            if tb_task.get("status") in ("completed", "failed"):
                return _result(
                    executor,
                    success=(tb_task.get("status") == "completed"),
                    output=f"Task '{task_id}' finished ({tb_task.get('status')}):\n{tb_task.get('result', '')}",
                    action="TaskWait",
                    data=tb_task,
                )

        time.sleep(poll_interval)

    elapsed = round(time.time() - start_time, 1)
    curr_out = executor._shell.read_detached_output(task_id, tail_lines=50) if hasattr(executor._shell, "read_detached_output") else ""
    return _result(
        executor,
        success=True,
        output=f"Job '{task_id}' is still running after {elapsed}s (timeout reached). Latest output:\n{curr_out}",
        action="TaskWait",
        data={"task_id": task_id, "status": "running", "elapsed_s": elapsed, "partial_output": curr_out},
    )


def canonical_task_update(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    task_id = args.get("task_id", "")
    task = executor._tasks_board.get(task_id)
    if not task:
        return _result(executor, success=False, output=f"Task '{task_id}' not found.", action="TaskUpdate", error="not_found")
    new_status = args.get("status", task["status"])
    task["status"] = new_status
    if "result" in args:
        task["result"] = args["result"]
    task["updated_at"] = time.time()
    return _result(executor, success=True, output=f"Updated task '{task_id}' status to '{new_status}'.", action="TaskUpdate", data=task)


def canonical_task_list(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    status_filter = args.get("status")
    tasks = list(executor._tasks_board.values())
    if status_filter:
        tasks = [t for t in tasks if t.get("status") == status_filter]
    if not tasks:
        return _result(executor, success=True, output="No tasks on the task board.", action="TaskList", data=[])
    lines = [f"Task Board ({len(tasks)} tasks):"]
    for t in tasks:
        icon = {"completed": "[x]", "in_progress": "[>]", "pending": "[ ]", "failed": "[!]"}.get(t.get("status"), "[?]")
        lines.append(f"  {icon} {t['id']}: {t['title']} ({t.get('status')})")
    return _result(executor, success=True, output="\n".join(lines), action="TaskList", data=tasks)


def canonical_task_stop(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    task_id = args.get("task_id", "")
    if task_id in executor._background_tasks:
        task = executor._background_tasks[task_id]
        task["status"] = "stopped"
        cancel_ev = task.get("cancel_event")
        if cancel_ev is not None:
            cancel_ev.set()
        return _result(executor, success=True, output=f"Stopped background process '{task_id}'.", action="TaskStop")
    if task_id in executor._tasks_board:
        executor._tasks_board[task_id]["status"] = "failed"
        executor._tasks_board[task_id]["result"] = "Stopped by user/agent."
        return _result(executor, success=True, output=f"Marked task '{task_id}' as stopped.", action="TaskStop")
    return _result(executor, success=False, output=f"Task or background process '{task_id}' not found.", action="TaskStop", error="not_found")


def canonical_enter_worktree(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    try:
        from src.vcs.worktree_manager import VirtualWorktreeManager

        wt_manager = VirtualWorktreeManager(executor.workspace_root)
        branch = args.get("branch_name", "main")
        txn = wt_manager.create_transaction(base_branch=branch)
        executor._current_worktree_txn = txn
        return _result(
            executor,
            success=True,
            output=f"Created isolated worktree at '{txn.worktree_path}' on branch '{txn.target_branch}'.",
            action="EnterWorktree",
            data={"txn_id": txn.txn_id, "path": str(txn.worktree_path)},
        )
    except Exception as exc:
        return _result(executor, success=False, output=f"Failed to enter worktree: {exc}", action="EnterWorktree", error=str(exc))


def canonical_exit_worktree(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    if not executor._current_worktree_txn:
        return _result(executor, success=True, output="No active worktree to exit.", action="ExitWorktree")
    try:
        from src.vcs.worktree_manager import VirtualWorktreeManager

        wt_manager = VirtualWorktreeManager(executor.workspace_root)
        discard = args.get("discard_changes", False)
        if discard:
            wt_manager.rollback_transaction(executor._current_worktree_txn)
            msg = f"Discarded and removed worktree '{executor._current_worktree_txn.txn_id}'."
        else:
            wt_manager.commit_transaction(executor._current_worktree_txn, commit_message="Worktree task changes")
            msg = f"Committed and merged worktree '{executor._current_worktree_txn.txn_id}'."
        executor._current_worktree_txn = None
        return _result(executor, success=True, output=msg, action="ExitWorktree")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error exiting worktree: {exc}", action="ExitWorktree", error=str(exc))


def canonical_schedule_wakeup(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    from src.context import AgentContextManager

    delay = float(args.get("delaySeconds", 60.0))
    prompt = args.get("prompt", "")
    reason = args.get("reason", "Loop wakeup")
    if args.get("stop", False):
        return _result(executor, success=True, output="Dynamic loop stopped.", action="ScheduleWakeup", data={"stopped": True})

    rec_delay, rec_reason = AgentContextManager().recommend_pacing_delay(delay)
    return _result(
        executor,
        success=True,
        output=f"Scheduled wakeup in {rec_delay:.1f}s ({rec_reason}): {reason}",
        action="ScheduleWakeup",
        data={"delaySeconds": rec_delay, "reason": rec_reason, "prompt": prompt},
    )


def canonical_notebook_edit(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    try:
        nb_path = args.get("notebook_path", "")
        plan_err = executor._check_plan_mode_restriction("notebook_edit", nb_path)
        if plan_err:
            return plan_err
        resolved = executor._resolve_path(nb_path, mode="write")
        cell_idx = int(args.get("cell_number", 0))
        new_source = args.get("new_source", "")
        cell_type = args.get("cell_type", "code")
        mode = args.get("edit_mode", "replace")

        nb_file = Path(resolved)
        if not nb_file.exists():
            return _result(executor, success=False, output=f"Notebook '{nb_path}' not found.", action="NotebookEdit", error="not_found")

        nb_data = json.loads(nb_file.read_text(encoding="utf-8"))
        cells = nb_data.get("cells", [])

        if mode == "replace":
            if 0 <= cell_idx < len(cells):
                cells[cell_idx]["source"] = new_source
                cells[cell_idx]["cell_type"] = cell_type
            else:
                return _result(executor, success=False, output=f"Cell index {cell_idx} out of range (0..{len(cells)-1}).", action="NotebookEdit", error="index_error")
        elif mode == "insert_before":
            cells.insert(max(0, cell_idx), {"cell_type": cell_type, "metadata": {}, "source": new_source, "outputs": [], "execution_count": None})
        elif mode == "insert_after":
            cells.insert(min(len(cells), cell_idx + 1), {"cell_type": cell_type, "metadata": {}, "source": new_source, "outputs": [], "execution_count": None})
        elif mode == "delete":
            if 0 <= cell_idx < len(cells):
                cells.pop(cell_idx)

        nb_data["cells"] = cells
        nb_file.write_text(json.dumps(nb_data, indent=1), encoding="utf-8")
        return _result(executor, success=True, output=f"Successfully edited cell {cell_idx} in notebook '{nb_path}' (mode: {mode}).", action="NotebookEdit")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error in NotebookEdit: {exc}", action="NotebookEdit", error=str(exc))


def canonical_report_findings(executor: "ActionExecutor", args: dict[str, Any]) -> "ActionResult":
    findings = args.get("findings", [])
    level = args.get("level", "medium")
    if not findings:
        return _result(executor, success=True, output=f"No findings reported (review level: {level}).", action="ReportFindings", data=[])
    lines = [f"Code Review Findings ({len(findings)} issues, level: {level}):"]
    for i, f in enumerate(findings, start=1):
        lines.append(f"  {i}. [{f.get('category', 'general')}] {f.get('file')}:{f.get('line', '?')} — {f.get('summary', '')}")
    return _result(executor, success=True, output="\n".join(lines), action="ReportFindings", data=findings)


from .intelligence import (
    canonical_agent,
    canonical_subagent,
    canonical_workflow,
    execute_explore_subagent,
    execute_general_subagent,
    run_teamwork,
)
