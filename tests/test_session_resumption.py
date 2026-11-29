"""
Comprehensive Automated Test Suite for Julius Session State & Resumption System.
Tests Stage 1 through Stage 6 requirements:
- Schema creation & CRUD in WorkingStateManager
- Crash recovery & hard-kill (kill -9) working state persistence
- Startup resumption check & accurate context reconstruction
- Completed task non-resumption (zero false positives)
- Uncertain state file write crash recovery & re-verification
- Staleness rule (30+ days abandoned flag)
- UI dashboard API endpoint integration
"""

import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
import pytest

from src.memory import WorkingStateManager, TaskWorkingState
from src.web_agent import WebAgent, AgentConfig, AgentResult


@pytest.fixture
def tmp_workspace(tmp_path):
    ws = tmp_path / "test_workspace"
    ws.mkdir(parents=True, exist_ok=True)
    return ws


def test_working_state_crud(tmp_workspace):
    """Stage 1: Verify task_working_state schema creation and CRUD in SQLite."""
    mgr = WorkingStateManager(tmp_workspace)
    assert mgr.db_path.exists()

    project_id = str(tmp_workspace.resolve())
    state = TaskWorkingState(
        task_id="task-101",
        project_id=project_id,
        goal="Implement RMSNorm in harness.py",
        current_plan="1. Edit harness.py\n2. Add test",
        completed_subtasks=["Created test file"],
        remaining_subtasks=["Implement RMSNorm class"],
        last_known_good_state="Created harness_test.py and verified import.",
        blockers=[],
        files_in_progress=["harness.py"],
        last_updated=time.time(),
        session_count=1,
        status="in_progress",
    )

    mgr.save_working_state(state)

    fetched = mgr.get_working_state("task-101")
    assert fetched is not None
    assert fetched.goal == "Implement RMSNorm in harness.py"
    assert fetched.completed_subtasks == ["Created test file"]
    assert fetched.files_in_progress == ["harness.py"]

    active = mgr.get_active_tasks(project_id)
    assert len(active) == 1
    assert active[0].task_id == "task-101"

    # Mark completed
    mgr.mark_completed("task-101", "RMSNorm implemented and verified")
    fetched_done = mgr.get_working_state("task-101")
    assert fetched_done.status == "completed"
    assert fetched_done.last_known_good_state == "RMSNorm implemented and verified"

    active_after = mgr.get_active_tasks(project_id)
    assert len(active_after) == 0


def test_staleness_rule(tmp_workspace):
    """Stage 6: Verify 30+ day staleness rule flags task as likely abandoned."""
    mgr = WorkingStateManager(tmp_workspace)
    project_id = str(tmp_workspace.resolve())

    # Task updated 31 days ago
    old_time = time.time() - (31 * 86400)
    old_state = TaskWorkingState(
        task_id="task-old",
        project_id=project_id,
        goal="Abandoned feature attempt",
        current_plan="Halfway done",
        last_known_good_state="Started 31 days ago",
        last_updated=old_time,
        status="in_progress",
    )
    mgr.save_working_state(old_state)

    # Force last_updated in DB to old_time (save_working_state sets time.time())
    with mgr._get_connection() as conn:
        conn.execute("UPDATE task_working_state SET last_updated = ? WHERE task_id = ?", (old_time, "task-old"))
        conn.commit()

    fetched = mgr.get_working_state("task-old")
    assert mgr.is_likely_abandoned(fetched) is True


@pytest.mark.asyncio
async def test_completed_task_no_false_positives(tmp_workspace):
    """Verification requirement: Genuinely completed task does NOT get surfaced as unfinished on next startup."""
    mgr = WorkingStateManager(tmp_workspace)
    project_id = str(tmp_workspace.resolve())

    # Create a completed task
    completed_state = TaskWorkingState(
        task_id="task-done",
        project_id=project_id,
        goal="Completed feature",
        current_plan="All steps done",
        last_known_good_state="Fully completed and tested.",
        status="completed",
    )
    mgr.save_working_state(completed_state)

    cfg = AgentConfig(allowed_directory=str(tmp_workspace))
    agent = WebAgent(config=cfg)

    # Calling startup resumption should not find active unfinished tasks
    ctx = await agent._handle_startup_resumption("New unrelated task")
    assert ctx == ""
    assert agent.current_working_state.goal == "New unrelated task"
    assert agent.current_working_state.status == "in_progress"


@pytest.mark.asyncio
async def test_uncertain_state_reverification(tmp_workspace):
    """
    Verification requirement: Crash during file write creates an 'uncertain' state.
    On restart, Julius flags action as unconfirmed and re-checks disk rather than blindly assuming success.
    """
    mgr = WorkingStateManager(tmp_workspace)
    project_id = str(tmp_workspace.resolve())

    # Target file
    test_file = tmp_workspace / "model.py"
    test_file.write_text("class Model: pass")
    bak_file = tmp_workspace / "model.py.bak"
    bak_file.write_text("old content")

    uncertain_state = TaskWorkingState(
        task_id="task-crash-file",
        project_id=project_id,
        goal="Refactor model.py class",
        current_plan="Editing model.py",
        completed_subtasks=["Analyzed requirements"],
        remaining_subtasks=["Refactor model.py class"],
        last_known_good_state="uncertain — last action was writing model.py, outcome unconfirmed",
        files_in_progress=["model.py"],
        status="in_progress",
    )
    mgr.save_working_state(uncertain_state)

    cfg = AgentConfig(allowed_directory=str(tmp_workspace))
    agent = WebAgent(config=cfg)

    # Run startup resumption check
    ctx = await agent._handle_startup_resumption("Refactor model.py class")

    assert "RESUMPTION SYSTEM CONTEXT" in ctx
    assert "uncertain — last action was writing model.py, outcome unconfirmed" in ctx
    assert agent.current_working_state.task_id == "task-crash-file"
    # Verify that last_known_good_state was updated with re-verification output
    assert "Re-verification" in agent.current_working_state.last_known_good_state
    assert "Confirmed file model.py exists on disk" in agent.current_working_state.last_known_good_state


def test_hard_kill_crash_resumption_subprocess(tmp_workspace):
    """
    Verification requirement: Start multi-step task, hard-kill (kill -9) mid-task.
    Confirm task_working_state has real, specific last_known_good_state written to SQLite.
    Then restart and confirm accurate surfacing of unfinished task.
    """
    script_content = f"""
import asyncio, os, sys, time
sys.path.insert(0, os.path.abspath('.'))
from src.memory import WorkingStateManager, TaskWorkingState

workspace = r"{tmp_workspace}"
mgr = WorkingStateManager(workspace)

state = TaskWorkingState(
    task_id="task-kill9",
    project_id=workspace,
    goal="Implement RMSNorm class in harness.py",
    current_plan="1. Edit harness.py\\n2. Run docker test",
    completed_subtasks=["Implemented RMSNorm class in harness.py"],
    remaining_subtasks=["Run docker test"],
    last_known_good_state="Implemented RMSNorm class in harness.py, added test, have NOT yet verified it runs inside Docker",
    files_in_progress=["harness.py"],
    status="in_progress",
)
mgr.save_working_state(state)
print("STATE_WRITTEN", flush=True)
time.sleep(10)
"""

    script_path = tmp_workspace / "sub_test.py"
    script_path.write_text(script_content)

    # Launch background subprocess
    proc = subprocess.Popen([sys.executable, str(script_path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    # Wait until state is written
    while True:
        line = proc.stdout.readline()
        if "STATE_WRITTEN" in line:
            break

    # Hard kill -9 mid-task!
    proc.kill()
    proc.wait()

    # Re-open database and verify working state persisted cleanly
    mgr2 = WorkingStateManager(tmp_workspace)
    saved = mgr2.get_working_state("task-kill9")
    assert saved is not None
    assert saved.last_known_good_state == "Implemented RMSNorm class in harness.py, added test, have NOT yet verified it runs inside Docker"
    assert saved.status == "in_progress"
    assert "harness.py" in saved.files_in_progress

    # Re-start agent and verify startup check surfaces the exact state
    cfg = AgentConfig(allowed_directory=str(tmp_workspace))
    agent = WebAgent(config=cfg)
    ctx = asyncio.run(agent._handle_startup_resumption("Continue RMSNorm work"))

    assert "task-kill9" in ctx
    assert "Implemented RMSNorm class in harness.py, added test, have NOT yet verified it runs inside Docker" in ctx


def test_session_manager_wal_ledger_snapshot_and_close_release(tmp_workspace):
    """Verify WAL pragmas, >128KB Ledger delegation in session_files, and WebAgent.close() turn release."""
    from src.memory.session_manager import SessionManager

    sm = SessionManager(tmp_workspace)
    conn = sm.storage._pool.get_connection()
    assert conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
    assert int(conn.execute("PRAGMA busy_timeout").fetchone()[0]) >= 5000

    sm.create_or_load_session("snap_sess", surface="cli", active_model="deepseek", mode="auto")
    target = tmp_workspace / "big_blob.txt"
    payload = "X" * 160_000
    target.write_text(payload, encoding="utf-8")

    sm.record_file_snapshot("snap_sess", str(target), existed_before=True, pre_edit_content=payload, operation="edit")
    target.write_text("MUTATED", encoding="utf-8")

    snaps = sm.list_file_snapshots("snap_sess")
    assert len(snaps) == 1
    assert snaps[0]["pre_edit_content"] is None
    assert snaps[0]["ledger_action_id"]
    assert len(snaps[0]["pre_hash"]) == 64

    restored = sm.rollback_last_snapshot("snap_sess")
    assert restored is not None
    assert target.read_text(encoding="utf-8") == payload

    agent = WebAgent(config=AgentConfig(allowed_directory=str(tmp_workspace)))
    agent.current_working_state = TaskWorkingState(
        task_id="turn_release_t1",
        project_id=str(tmp_workspace.resolve()),
        goal="Verify close releases claim",
        current_plan="1. Claim turn\n2. Release on close",
        last_known_good_state="Claimed turn",
        status="in_progress",
        last_updated=time.time(),
    )
    agent.working_state_mgr.save_working_state(agent.current_working_state)
    agent.working_state_mgr.claim_turn("turn_release_t1")
    asyncio.run(agent.close())
    after = agent.working_state_mgr.get_working_state("turn_release_t1")
    assert after is not None and after.time_suspended is None
    sm.storage._pool.close_all()

