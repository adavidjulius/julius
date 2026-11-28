"""
Unit & Integration tests for Julius TaskWait / wait tool & IPC action.
Verifies Julius background job waiting, timeout, and exit inspection.
"""

import os
import time
import pytest
from src.action_executor import ActionExecutor, ActionResult
from src.tools import DEFERRED_TOOL_SCHEMAS, PORTED_TOOLS


def test_task_wait_tool_schema():
    """Verify TaskWait schema is declared with task_id and timeout parameters."""
    task_wait_tool = DEFERRED_TOOL_SCHEMAS.get("TaskWait")
    assert task_wait_tool is not None
    assert any(m.name == "TaskWait" for m in PORTED_TOOLS)
    params = task_wait_tool.get("parameters", {})
    props = params.get("properties", {})
    assert "task_id" in props
    assert "timeout" in props


def test_task_wait_nonexistent_task(tmp_path):
    """Waiting for an unknown/non-existent task returns immediately with an error."""
    executor = ActionExecutor(workspace_root=str(tmp_path))
    res = executor.execute("TaskWait", {"task_id": "nonexistent_task_12345", "timeout": 2.0})
    assert isinstance(res, ActionResult)
    assert not res.success
    assert "not found" in res.output.lower()
    executor.close()


def test_task_wait_no_active_tasks(tmp_path):
    """Calling TaskWait when no tasks exist returns an informative error."""
    executor = ActionExecutor(workspace_root=str(tmp_path))
    res = executor.execute("wait", {})
    assert isinstance(res, ActionResult)
    assert not res.success
    assert "no running background jobs" in res.output.lower()
    executor.close()


def test_task_wait_thread_background_task(tmp_path):
    """Verify waiting on a background thread job completes and captures output."""
    executor = ActionExecutor(workspace_root=str(tmp_path))
    # Launch a quick 1-second sleep command in background
    run_res = executor.execute("run_bash", {
        "command": "sleep 1 && echo 'THREAD_BG_DONE'",
        "run_in_background": True,
    })
    assert run_res.success
    task_id = run_res.data.get("task_id")
    assert task_id

    # Wait for the task using TaskWait
    wait_res = executor.execute("TaskWait", {"task_id": task_id, "timeout": 10.0})
    assert wait_res.success
    assert "THREAD_BG_DONE" in wait_res.output
    assert wait_res.data.get("status") in ("completed", "terminated")
    executor.close()


def test_task_wait_detached_process(tmp_path):
    """Verify waiting on a detached background process captures exit code and output."""
    executor = ActionExecutor(workspace_root=str(tmp_path))
    # Execute detached process directly via shell manager
    det_res = executor._shell.execute_detached("sleep 1 && echo 'DETACHED_BG_DONE'")
    exec_id = det_res["execution_id"]
    assert exec_id

    # Wait for completion
    wait_res = executor.execute("wait", {"execution_id": exec_id, "timeout": 10.0})
    assert wait_res.success
    assert wait_res.data.get("exit_code") == 0
    assert "DETACHED_BG_DONE" in wait_res.output
    executor.close()


def test_task_wait_timeout_behavior(tmp_path):
    """Verify waiting returns partial status without blocking indefinitely when timeout expires."""
    executor = ActionExecutor(workspace_root=str(tmp_path))
    # Launch a 10s sleep command
    run_res = executor.execute("run_bash", {
        "command": "sleep 10 && echo 'SHOULD_NOT_FINISH_YET'",
        "run_in_background": True,
    })
    task_id = run_res.data.get("task_id")
    assert task_id

    # Wait with a 1.0s timeout
    t0 = time.time()
    wait_res = executor.execute("TaskWait", {"task_id": task_id, "timeout": 1.0})
    dur = time.time() - t0

    assert dur < 3.0  # Must not block for 10s
    assert wait_res.data.get("status") == "running"
    assert "still running" in wait_res.output.lower()

    # Clean up background process
    if hasattr(executor._shell, "terminate_detached"):
        executor._shell.terminate_detached(task_id)
    executor.close()


@pytest.mark.asyncio
async def test_task_wait_ipc_handler(tmp_path, monkeypatch):
    """Verify agent_ipc handles task_wait action properly."""
    from src.bridge.agent_ipc import AgentIPCServer
    import src.bridge.agent_ipc as ipc_mod
    server = AgentIPCServer(workspace_dir=str(tmp_path))
    server.initialize_agent()

    sent_msgs = []
    monkeypatch.setattr(ipc_mod, "send_ipc_message", lambda msg_type, **kw: sent_msgs.append((msg_type, kw)))

    await server.handle_command({"action": "task_wait", "task_id": "ipc_unknown_999", "timeout": 1.0})

    assert any(m[0] == "task_waited" and m[1].get("task_id") == "ipc_unknown_999" and not m[1].get("success") for m in sent_msgs)
    if server.agent and server.agent.executor:
        server.agent.executor.close()
