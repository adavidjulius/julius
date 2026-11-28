import os
import tempfile
import asyncio
import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from src.bridge.agent_ipc import AgentIPCServer
from src.providers.base import ChatRequest, ChatMessage
from src.providers.anthropic import AnthropicProvider
from src.providers.openai_compat import OpenAICompatibleProvider

@pytest.mark.asyncio
async def test_dropped_attachments_backend_enrichment():
    """Verify that agent_ipc correctly parses attachments, enriches text, and extracts images."""
    server = AgentIPCServer()
    server.agent = MagicMock()
    server.agent.run = AsyncMock(return_value=MagicMock(summary="Analyzed attachments successfully"))
    server.initialize_agent = MagicMock()

    # Create temporary text file, directory, and image file
    with tempfile.TemporaryDirectory() as tmpdir:
        text_file = Path(tmpdir) / "notes.txt"
        text_file.write_text("Hello from dropped file content", encoding="utf-8")

        sub_dir = Path(tmpdir) / "test_folder"
        sub_dir.mkdir()
        (sub_dir / "file1.py").write_text("print(1)")
        (sub_dir / "file2.py").write_text("print(2)")

        img_file = Path(tmpdir) / "chart.png"
        img_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4")

        attachments = [
            {"path": str(img_file), "name": "chart.png", "type": "image"},
            {"path": str(text_file), "name": "notes.txt", "type": "document"},
            {"path": str(sub_dir), "name": "test_folder", "type": "directory"},
        ]

        # Call _execute_prompt with attachments
        await server._execute_prompt("Please check these attachments", attachments=attachments)

        # Verify agent.run was called
        assert server.agent.run.called
        call_args = server.agent.run.call_args
        enriched_prompt = call_args[0][0]
        kwargs = call_args[1]

        # 1. Image path was extracted for multimodal vision models
        assert kwargs.get("image_path") == str(img_file)

        # 2. Enriched prompt contains file content preview
        assert "=== ATTACHMENTS PROVIDED BY USER ===" in enriched_prompt
        assert "Hello from dropped file content" in enriched_prompt

        # 3. Enriched prompt contains directory listing preview
        assert "test_folder" in enriched_prompt
        assert "file1.py" in enriched_prompt
        assert "file2.py" in enriched_prompt

        # 4. Enriched prompt notes the image was loaded
        assert "Loaded into vision multimodal pipeline" in enriched_prompt


def test_multimodal_providers_image_payload():
    """Verify Anthropic and OpenAICompat encode image attachments to base64."""
    with tempfile.TemporaryDirectory() as tmpdir:
        img_file = Path(tmpdir) / "test_photo.png"
        img_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
        img_file.write_bytes(img_bytes)

        req = ChatRequest(
            messages=[
                ChatMessage(
                    role="user",
                    content="Describe this diagram",
                    metadata={"image_path": str(img_file)},
                )
            ],
            model="test-vision",
        )

        # 1. Test Anthropic provider conversion
        anthropic = AnthropicProvider(api_key="mock", model="claude-3-5-sonnet-20241022")
        system_prompt, messages = anthropic._convert_messages(req)
        assert len(messages) == 1
        user_msg = messages[0]
        assert user_msg["role"] == "user"
        assert isinstance(user_msg["content"], list)
        img_block = next((b for b in user_msg["content"] if b.get("type") == "image"), None)
        assert img_block is not None
        assert img_block["source"]["type"] == "base64"
        assert img_block["source"]["media_type"] == "image/png"
        assert len(img_block["source"]["data"]) > 0

        # 2. Test OpenAI-compatible provider payload formatting
        openai_p = OpenAICompatibleProvider(
            name="openai",
            base_url="https://api.openai.com/v1",
            api_key="mock",
            default_model="gpt-4o",
        )
        payload = openai_p._format_request_payload(req)
        o_msgs = payload["messages"]
        assert len(o_msgs) == 1
        o_user = o_msgs[0]
        assert o_user["role"] == "user"
        assert isinstance(o_user["content"], list)
        o_img = next((b for b in o_user["content"] if b.get("type") == "image_url"), None)
        assert o_img is not None
        assert o_img["image_url"]["url"].startswith("data:image/png;base64,")
