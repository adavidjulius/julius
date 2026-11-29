"""Desktop capture, OS vitals, notifications, clipboard, app control, and media tools."""
from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from src.action_executor import ActionExecutor, ActionResult


def _result(executor: "ActionExecutor", **kwargs: Any) -> "ActionResult":
    from src.action_executor import ActionResult

    return ActionResult(**kwargs)


def capture_screen(executor: "ActionExecutor", save_to_disk: bool = True) -> "ActionResult":
    try:
        from src.perception.desktop_capture import get_desktop_engine

        res = get_desktop_engine().capture_screen(save_to_disk=save_to_disk)
        if not res.success:
            return _result(executor, success=False, output=f"Failed to capture screen: {res.error}", action="capture_screen", error=res.error)
        win_desc = f"Active Window: {res.active_window.app_name} — '{res.active_window.window_title}'" if res.active_window else "Active Window: Unknown"
        output = f"Desktop screenshot captured successfully ({res.width}x{res.height}).\n{win_desc}\nSaved to: {res.file_path}"
        return _result(
            executor,
            success=True,
            output=output,
            action="capture_screen",
            data={
                "file_path": res.file_path,
                "width": res.width,
                "height": res.height,
                "active_window": res.active_window.__dict__ if res.active_window else None,
            },
        )
    except Exception as exc:
        return _result(executor, success=False, output=f"Error in capture_screen: {exc}", action="capture_screen", error=str(exc))


def get_active_window(executor: "ActionExecutor") -> "ActionResult":
    try:
        from src.perception.desktop_capture import get_desktop_engine

        win = get_desktop_engine().get_active_window()
        output = f"Frontmost Application: {win.app_name}\nWindow Title: '{win.window_title}'\nPID: {win.pid or 'N/A'}"
        return _result(executor, success=True, output=output, action="get_active_window", data=win.__dict__)
    except Exception as exc:
        return _result(executor, success=False, output=f"Error inspecting active window: {exc}", action="get_active_window", error=str(exc))


def get_system_vitals(executor: "ActionExecutor") -> "ActionResult":
    try:
        from src.services.system_controller import get_system_controller

        vitals = get_system_controller().get_system_vitals()
        return _result(
            executor,
            success=True,
            output=f"System Vitals:\n{vitals.format_summary()}\nOS: {vitals.os_name} {vitals.os_release} ({vitals.hostname})",
            action="get_system_vitals",
            data=vitals.to_dict(),
        )
    except Exception as exc:
        return _result(executor, success=False, output=f"Error collecting system vitals: {exc}", action="get_system_vitals", error=str(exc))


def send_system_notification(executor: "ActionExecutor", title: str, message: str, sound: bool = True) -> "ActionResult":
    try:
        from src.services.system_controller import get_system_controller

        ok = get_system_controller().send_notification(title=title, message=message, sound=sound)
        return _result(
            executor,
            success=ok,
            output=f"Sent desktop notification: '{title}'" if ok else f"Failed to deliver desktop notification: '{title}'",
            action="send_system_notification",
        )
    except Exception as exc:
        return _result(executor, success=False, output=f"Error sending notification: {exc}", action="send_system_notification", error=str(exc))


def manage_clipboard(executor: "ActionExecutor", action: str = "read", text: str = "") -> "ActionResult":
    try:
        from src.services.system_controller import get_system_controller

        ctrl = get_system_controller()
        act = action.lower().strip()
        if act == "read":
            content = ctrl.read_clipboard()
            return _result(executor, success=True, output=f"Clipboard content ({len(content)} chars):\n{content}", action="manage_clipboard", data={"content": content})
        if act == "write":
            ok = ctrl.write_clipboard(text)
            return _result(executor, success=ok, output=f"Copied {len(text)} characters to clipboard.", action="manage_clipboard")
        return _result(executor, success=False, output=f"Unsupported clipboard action: {action}. Use 'read' or 'write'.", action="manage_clipboard", error="invalid_action")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error managing clipboard: {exc}", action="manage_clipboard", error=str(exc))


def app_control(executor: "ActionExecutor", action: str, app_name: str = "") -> "ActionResult":
    try:
        from src.services.system_controller import get_system_controller

        ctrl = get_system_controller()
        act = action.lower().strip()
        if act in ("list", "running"):
            apps = ctrl.list_running_apps()
            lines = [f"Running Applications ({len(apps)}):"] + [f"  • {a['name']} (PID: {a.get('pid', 'N/A')})" for a in apps[:30]]
            return _result(executor, success=True, output="\n".join(lines), action="app_control", data=apps)
        if not app_name:
            return _result(executor, success=False, output=f"app_name is required for action '{action}'.", action="app_control", error="missing_app_name")
        ok, msg = ctrl.control_app(action, app_name)
        return _result(executor, success=ok, output=msg, action="app_control")
    except Exception as exc:
        return _result(executor, success=False, output=f"Error in app_control: {exc}", action="app_control", error=str(exc))


def sarvam_translate(executor: "ActionExecutor", text: str, target_language: str = "ta-IN", source_language: str = "en-IN") -> "ActionResult":
    try:
        from src.services.sarvam_service import get_sarvam_service

        res = get_sarvam_service().translate(text, target_language_code=target_language, source_language_code=source_language)
        return _result(executor, success=True, output=f"Translated text ({source_language} -> {target_language}):\n{res.get('translated_text', '')}", action="sarvam_translate")
    except Exception as exc:
        return _result(executor, success=False, output=f"Sarvam translation failed: {exc}", action="sarvam_translate", error=str(exc))


def sarvam_tts(executor: "ActionExecutor", text: str, target_language: str = "ta-IN", speaker: str = "anushka", output_path: str = "output_speech.wav") -> "ActionResult":
    try:
        from src.services.sarvam_service import get_sarvam_service

        audio_bytes = get_sarvam_service().text_to_speech(text, target_language_code=target_language, speaker=speaker)
        resolved = executor._resolve_path(output_path, mode="write")
        Path(resolved).write_bytes(audio_bytes)
        return _result(executor, success=True, output=f"Saved speech audio ({len(audio_bytes)} bytes) to {output_path}", action="sarvam_tts")
    except Exception as exc:
        return _result(executor, success=False, output=f"Sarvam TTS failed: {exc}", action="sarvam_tts", error=str(exc))


def sarvam_stt(executor: "ActionExecutor", audio_path: str, language_code: str = "ta-IN") -> "ActionResult":
    try:
        from src.services.sarvam_service import get_sarvam_service

        resolved = executor._resolve_path(audio_path)
        audio_bytes = Path(resolved).read_bytes()
        res = get_sarvam_service().speech_to_text(audio_bytes, language_code=language_code, filename=Path(resolved).name)
        return _result(executor, success=True, output=f"Transcription ({language_code}):\n{res.get('transcript', '')}", action="sarvam_stt")
    except Exception as exc:
        return _result(executor, success=False, output=f"Sarvam STT failed: {exc}", action="sarvam_stt", error=str(exc))


def sarvam_ocr(executor: "ActionExecutor", document_path: str) -> "ActionResult":
    try:
        from src.services.sarvam_service import get_sarvam_service

        resolved = executor._resolve_path(document_path)
        doc_bytes = Path(resolved).read_bytes()
        res = get_sarvam_service().parse_document(doc_bytes, filename=Path(resolved).name)
        return _result(executor, success=True, output=f"Sarvam document parsing result:\n{json.dumps(res, indent=2)}", action="sarvam_ocr")
    except Exception as exc:
        return _result(executor, success=False, output=f"Sarvam OCR failed: {exc}", action="sarvam_ocr", error=str(exc))
