import pytest
from src.web_agent import WebAgent, AgentConfig
from src.tui.event_bridge import EventBridge
from src.tui.state import SessionState


def test_has_action_intent_retrospective_queries():
    """Verify retrospective queries about past creations or session history are not misclassified as mutating actions."""
    cfg = AgentConfig()
    agent = WebAgent(config=cfg)

    # Informational / retrospective queries
    assert not agent._has_action_intent("all the stuffs you created in desktop")
    assert not agent._has_action_intent("what did you create on desktop")
    assert not agent._has_action_intent("show all files created")
    assert not agent._has_action_intent("what files were created in this session")
    assert not agent._has_action_intent("tell me what was created")
    assert not agent._has_action_intent("who created snake_game.py")

    # Genuine mutating action requests
    assert agent._has_action_intent("create a snake game in desktop")
    assert agent._has_action_intent("build a simple html game in my desktop")
    assert agent._has_action_intent("delete it")
    assert agent._has_action_intent("permanently delete those two files")
    assert agent._has_action_intent("write a python script to download songs")


def test_event_bridge_handles_stream_clear_and_step_start():
    """Verify EventBridge routes stream_clear and step_start to the UI so streaming buffers are reset."""
    state = SessionState()
    posted_messages = []

    bridge = EventBridge(
        session_state=state,
        post_message_callback=lambda msg: posted_messages.append(msg),
        update_status_callback=lambda s: None,
    )

    # 1. step_start
    bridge.handle_event({"type": "step_start", "step": 2, "max_steps": 5})
    assert any(m.get("kind") == "step_start" and m.get("step") == 2 for m in posted_messages)

    # 2. stream_clear
    posted_messages.clear()
    bridge.handle_event({"type": "stream_clear"})
    assert any(m.get("kind") == "stream_clear" for m in posted_messages)
