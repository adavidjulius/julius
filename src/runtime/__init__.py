"""Unified runtime package preserving PortRuntime exports alongside new controllers."""
from __future__ import annotations

from .controller import AgentController
from .model_state import ModelStateService, ModelSwitchResult
from .port import PortRuntime, RoutedMatch, RuntimeSession
from .session_registry import (
    MASKED_SECRET_PLACEHOLDER,
    SessionRegistry,
    WebSessionRecord,
    is_masked_placeholder,
    is_sensitive_setting_key,
    mask_settings_dict,
)

__all__ = [
    "AgentController",
    "MASKED_SECRET_PLACEHOLDER",
    "ModelStateService",
    "ModelSwitchResult",
    "PortRuntime",
    "RoutedMatch",
    "RuntimeSession",
    "SessionRegistry",
    "WebSessionRecord",
    "is_masked_placeholder",
    "is_sensitive_setting_key",
    "mask_settings_dict",
]
