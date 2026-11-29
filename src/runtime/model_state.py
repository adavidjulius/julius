"""Unified ModelStateService synchronizing active model, context limit, and persistence."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from src.config_manager import ConfigManager
from src.constants.defaults import DEFAULT_PROVIDER
from src.memory.session_manager import SessionManager
from src.telemetry.token_service import TokenService

logger = logging.getLogger(__name__)


@dataclass
class ModelSwitchResult:
    success: bool
    model: str
    provider: str
    max_context_tokens: int
    offline: bool = False
    error: str = ""


class ModelStateService:
    """Single source of truth for model selection, switching, and context window sizing."""

    def __init__(
        self,
        workspace: str | Path = ".",
        *,
        config_manager: Optional[ConfigManager] = None,
        session_manager: Optional[SessionManager] = None,
    ) -> None:
        self.workspace = str(Path(workspace or ".").resolve())
        self.config_manager = config_manager or ConfigManager(workspace=self.workspace)
        self.session_manager = session_manager or SessionManager(workspace=self.workspace)

    def resolve_initial_model(
        self,
        explicit_model: Optional[str] = None,
        *,
        session_id: Optional[str] = None,
    ) -> str:
        """Resolve initial active model: explicit arg > session DB > config.toml > preferences > default."""
        if explicit_model and explicit_model.strip():
            model = explicit_model.strip()
        elif session_id:
            sess_model = self.session_manager.get_session_model(session_id)
            model = sess_model or self.config_manager.resolve_provider(DEFAULT_PROVIDER)
        else:
            model = self.config_manager.resolve_provider(DEFAULT_PROVIDER)

        if not model or model.lower() in ("default", "nvidia"):
            return "nvidia/nemotron-3-ultra-550b-a55b"
        return model

    def persist_model(self, model_id: str, *, session_id: Optional[str] = None) -> None:
        """Persist chosen model to ~/.julius/config.toml, preferences.json, and SQLite session."""
        if not model_id:
            return
        try:
            self.config_manager.save_user_toml({"model": model_id, "onboarding_completed": True})
        except Exception as exc:
            logger.debug("Failed to persist model to config.toml: %s", exc)
        try:
            prefs_dir = self.config_manager.julius_home
            prefs_dir.mkdir(parents=True, exist_ok=True)
            prefs_file = prefs_dir / "preferences.json"
            existing: dict[str, Any] = {}
            if prefs_file.exists():
                existing = json.loads(prefs_file.read_text(encoding="utf-8", errors="replace"))
                if not isinstance(existing, dict):
                    existing = {}
            existing["last_model"] = model_id
            prefs_file.write_text(json.dumps(existing, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.debug("Failed to persist model to preferences.json: %s", exc)
        if session_id:
            try:
                self.session_manager.update_session_model(session_id, model_id)
            except Exception as exc:
                logger.debug("Failed to update session model in SQLite: %s", exc)

    @staticmethod
    def configure_router_for_model(
        router: Any,
        target: str,
        *,
        extra_connector_models: Optional[Dict[str, List[Dict[str, str]]]] = None,
        status_listener: Optional[Callable[[str], None]] = None,
    ) -> str:
        """Configure a ProviderRouter (builtin, NVIDIA NIM, Gemini, Anthropic, Ollama, link:...) for *target*."""
        from src.agent_config import resolve_connector_model
        from src.connectors.manager import resolve_connector_model
        from src.providers.nim import VALIDATED_NVIDIA_TOOL_MODELS

        if status_listener is not None and hasattr(router, "status_listener"):
            router.status_listener = status_listener

        t_lower = target.lower()
        if t_lower in ("lexi", "qwen", "llama70b") or any(k in t_lower for k in ("lexi", "qwen")):
            router._ollama_model = target

        link_ref = resolve_connector_model(target, extra_models=extra_connector_models)
        is_nvidia = (
            link_ref is None
            and (
                target in VALIDATED_NVIDIA_TOOL_MODELS
                or t_lower.startswith("nvidia/")
                or t_lower.startswith("moonshotai/")
                or t_lower.startswith("google/gemma")
                or t_lower.startswith("minimaxai/")
                or "kimi" in t_lower
                or "gemma" in t_lower
                or "nemotron" in t_lower
                or "minimax" in t_lower
                or "muse-glimmer" in t_lower
                or t_lower in ("nvidia", "nemotron")
            )
        )
        if link_ref is not None:
            l_cid, l_model = link_ref
            linked_prov = router._get_or_build_linked_provider(l_cid)
            router.active_provider = f"link:{l_cid}"
            router._active_model = l_model or getattr(linked_prov, "default_model", target)
            router._provider_key = f"link:{l_cid}"
        elif is_nvidia:
            router.active_provider = "nvidia"
            router._active_model = target if t_lower != "nvidia" else "nvidia/nemotron-3-ultra-550b-a55b"
            router._provider_key = "nvidia"
        elif t_lower.startswith("gemini-") or t_lower == "gemini":
            router.active_provider = "gemini"
            router._active_model = target
            router._provider_key = "gemini"
        elif t_lower.startswith("claude-") or t_lower in ("claude", "anthropic"):
            router.active_provider = "anthropic"
            router._active_model = target
            router._provider_key = "anthropic"
        else:
            router.active_provider = target
            router._active_model = target
            router._provider_key = target
        return str(getattr(router, "_provider_key", target) or target)

    async def switch_model_async(
        self,
        target_model: str,
        *,
        router: Any = None,
        router_factory: Optional[Callable[[], Any]] = None,
        agent: Any = None,
        agent_config: Any = None,
        session_state: Any = None,
        session_id: Optional[str] = None,
        extra_connector_models: Optional[Dict[str, List[Dict[str, str]]]] = None,
        persist: bool = True,
        offline_mode: bool = False,
    ) -> ModelSwitchResult:
        """Asynchronously switch active model across router, agent, session_state, and persisted stores."""
        clean_target = str(target_model or "").strip()
        if not clean_target:
            return ModelSwitchResult(
                success=False,
                model="",
                provider="",
                max_context_tokens=TokenService.resolve_max_context_tokens(agent=agent, router=router),
                error="Empty target model.",
            )

        if agent_config is not None:
            agent_config.provider = clean_target

        resolved_provider = clean_target
        active_router = router

        if agent is not None:
            if getattr(agent, "config", None) is not None:
                agent.config.provider = clean_target
            old_client = getattr(agent, "client", None)
            if old_client is not None and hasattr(old_client, "close"):
                try:
                    await old_client.close()
                except Exception as exc:
                    logger.debug("Ignoring error closing prior provider client: %s", exc)
            if router_factory is not None:
                active_router = router_factory()
            elif active_router is None:
                from src.providers import create_default_router

                active_router = create_default_router(self.workspace)

            resolved_provider = self.configure_router_for_model(
                active_router,
                clean_target,
                extra_connector_models=extra_connector_models,
                status_listener=lambda msg: agent._emit("status", message=msg),
            )
            agent.router = active_router
            agent.client = active_router
        elif active_router is not None:
            if hasattr(active_router, "switch_provider"):
                try:
                    ok = active_router.switch_provider(clean_target)
                    if ok is False:
                        resolved_provider = self.configure_router_for_model(
                            active_router,
                            clean_target,
                            extra_connector_models=extra_connector_models,
                        )
                    else:
                        resolved_provider = getattr(active_router, "_active_provider", clean_target) or clean_target
                except Exception:
                    resolved_provider = self.configure_router_for_model(
                        active_router,
                        clean_target,
                        extra_connector_models=extra_connector_models,
                    )
            else:
                resolved_provider = self.configure_router_for_model(
                    active_router,
                    clean_target,
                    extra_connector_models=extra_connector_models,
                )

        max_ctx = TokenService.resolve_max_context_tokens(
            clean_target,
            agent=agent,
            router=active_router,
        )

        if agent is not None and hasattr(agent, "max_context_tokens"):
            agent.max_context_tokens = max_ctx
        if session_state is not None:
            if hasattr(session_state, "active_model"):
                session_state.active_model = clean_target
            if hasattr(session_state, "max_context_tokens"):
                session_state.max_context_tokens = max_ctx

        if persist:
            self.persist_model(clean_target, session_id=session_id)

        return ModelSwitchResult(
            success=True,
            model=clean_target,
            provider=str(resolved_provider),
            max_context_tokens=max_ctx,
            offline=offline_mode,
        )

    def switch_model(
        self,
        target_model: str,
        *,
        router: Any = None,
        agent: Any = None,
        session_state: Any = None,
        session_id: Optional[str] = None,
        extra_connector_models: Optional[Dict[str, List[Dict[str, str]]]] = None,
        persist: bool = True,
        offline_mode: bool = False,
    ) -> ModelSwitchResult:
        """Synchronous helper for non-async callers switching provider/model."""
        clean_target = str(target_model or "").strip()
        if not clean_target:
            return ModelSwitchResult(
                success=False,
                model="",
                provider="",
                max_context_tokens=TokenService.resolve_max_context_tokens(agent=agent, router=router),
                error="Empty target model.",
            )
        target_router = router or (getattr(agent, "router", None) if agent is not None else None)
        resolved_provider = clean_target
        if target_router is not None:
            if hasattr(target_router, "switch_provider") and target_router.switch_provider(clean_target):
                resolved_provider = getattr(target_router, "_active_provider", clean_target) or clean_target
            else:
                resolved_provider = self.configure_router_for_model(
                    target_router,
                    clean_target,
                    extra_connector_models=extra_connector_models,
                )
        max_ctx = TokenService.resolve_max_context_tokens(clean_target, agent=agent, router=target_router)
        if agent is not None:
            if getattr(agent, "config", None) is not None:
                agent.config.provider = clean_target
            if hasattr(agent, "max_context_tokens"):
                agent.max_context_tokens = max_ctx
        if session_state is not None:
            if hasattr(session_state, "active_model"):
                session_state.active_model = clean_target
            if hasattr(session_state, "max_context_tokens"):
                session_state.max_context_tokens = max_ctx
        if persist:
            self.persist_model(clean_target, session_id=session_id)
        return ModelSwitchResult(
            success=True,
            model=clean_target,
            provider=str(resolved_provider),
            max_context_tokens=max_ctx,
            offline=offline_mode,
        )
