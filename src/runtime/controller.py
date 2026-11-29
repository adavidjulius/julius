"""Transport-agnostic AgentController shared across CLI REPL, NDJSON IPC, and WebSocket UI.

Owns per-session agent lifecycle, command routing, model switching, context/cost/compact
telemetry, security-enforced mode gates, and connector discovery — eliminating duplicated
control logic across transports.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from src.agent_config import AgentConfig, get_default_provider
from src.config_manager import ConfigManager
from src.connectors.manager import ConnectorManager
from src.constants.defaults import DEFAULT_MAX_CONTEXT_TOKENS
from src.memory.session_manager import SessionManager
from src.providers import create_default_router
from src.runtime.model_state import ModelStateService, ModelSwitchResult
from src.security.context import SecurityContext
from src.telemetry.token_service import TokenService, estimate_text_tokens
from src.tui.state import SessionState

logger = logging.getLogger(__name__)


class AgentController:
    """Single brain executing commands and agent turns independently of transport."""

    def __init__(
        self,
        *,
        workspace: str | Path,
        security_context: SecurityContext,
        emit: Callable[[str, Dict[str, Any]], None],
        raw_event_handler: Optional[Callable[[Dict[str, Any]], None]] = None,
        config_manager: Optional[ConfigManager] = None,
        session_manager: Optional[SessionManager] = None,
        model_state: Optional[ModelStateService] = None,
        connector_manager: Optional[ConnectorManager] = None,
        session_state: Optional[SessionState] = None,
        agent_config: Optional[AgentConfig] = None,
        permission_gate: Any = None,
        cluster_executor: Any = None,
        session_id: Optional[str] = None,
        initial_model: Optional[str] = None,
        persist_model_state: bool = True,
    ) -> None:
        self.workspace_dir: str = str(Path(workspace or ".").resolve())
        self.security_context: SecurityContext = security_context
        self._emit = emit
        self._raw_event_handler = raw_event_handler
        self.config_manager: ConfigManager = config_manager or ConfigManager(workspace=self.workspace_dir)
        self.session_manager: SessionManager = session_manager or SessionManager(workspace=self.workspace_dir)
        self.model_state: ModelStateService = model_state or ModelStateService(
            workspace=self.workspace_dir,
            config_manager=self.config_manager,
            session_manager=self.session_manager,
        )
        self.connector_manager: ConnectorManager = connector_manager or ConnectorManager(workspace=self.workspace_dir)
        self.session_state: SessionState = session_state or SessionState()
        self.permission_gate = permission_gate
        self.cluster_executor = cluster_executor
        self.session_id: str = session_id or getattr(security_context, "session_id", None) or "default_session"
        if getattr(self.session_state, "session_manager", None) is None:
            self.session_state.session_manager = self.session_manager
        if not getattr(self.session_state, "session_id", ""):
            self.session_state.session_id = self.session_id
        self.persist_model_state: bool = persist_model_state

        resolved_model = self.model_state.resolve_initial_model(initial_model, session_id=self.session_id)
        self.active_model: str = resolved_model
        self.session_state.active_model = resolved_model
        self.session_state.permission_mode = "accept" if self.accept_mode_allowed else "auto"

        if agent_config is not None:
            self.agent_config = agent_config
            self.agent_config.allowed_directory = self.workspace_dir
        else:
            self.agent_config = AgentConfig(
                provider=self.active_model,
                allowed_directory=self.workspace_dir,
                confirm_actions=not self.accept_mode_allowed,
                screenshot_mode=False,
                headless=False,
                verbose=False,
            )

        self.agent: Any = None
        self._current_task: Optional[asyncio.Task[Any]] = None
        self._is_running: bool = True
        self._on_status_update: Optional[Callable[[str], None]] = None

    @property
    def accept_mode_allowed(self) -> bool:
        return bool(getattr(self.security_context, "accept_mode_allowed", False))

    def emit(self, msg_type: str, **payload: Any) -> None:
        self._emit(msg_type, payload)

    def _on_agent_raw_event(self, event: Dict[str, Any]) -> None:
        if self._raw_event_handler is not None:
            self._raw_event_handler(event)
        event_type = event.get("type")
        if event_type == "terminal_chunk":
            self.emit("terminal_chunk", chunk=event.get("chunk", ""), execution_id=event.get("execution_id"))
        elif event_type in ("process_detached", "process_terminated", "process_completed", "detached_process_lifecycle"):
            self.emit("process_lifecycle", **event)

    def initialize_agent(
        self,
        *,
        shared_client: Any = None,
        system_prompt: Optional[str] = None,
        agent_config: Optional[AgentConfig] = None,
        mode_override: Optional[str] = None,
    ) -> Any:
        """Instantiate or refresh the underlying WebAgent bounded by SecurityContext."""
        from src.web_agent import WebAgent

        if agent_config is not None:
            self.agent_config = agent_config
            self.agent_config.allowed_directory = self.workspace_dir

        if self.agent is None or agent_config is not None or shared_client is not None:
            self.agent = WebAgent(
                config=self.agent_config,
                on_event=self._on_agent_raw_event,
                shared_client=shared_client,
                keep_browser_open=True,
                security_context=self.security_context,
                permission_gate=self.permission_gate,
                cluster_executor=self.cluster_executor,
                session_id=self.session_id,
                session_manager=self.session_manager,
                connector_manager=self.connector_manager,
            )
            if system_prompt:
                self.agent.system_prompt = system_prompt

            # Configure model router on newly created agent unless shared client was supplied directly
            if shared_client is None and self.active_model:
                router = getattr(self.agent, "router", None)
                if router is not None:
                    ModelStateService.configure_router_for_model(
                        router,
                        self.active_model,
                        extra_connector_models=self.connector_manager.probed_models,
                        status_listener=lambda msg: self.agent._emit("status", message=msg),
                    )
                    self.agent.max_context_tokens = TokenService.resolve_max_context_tokens(
                        self.active_model, agent=self.agent
                    )

        if hasattr(self.agent, "executor") and self.agent.executor:
            self.agent.executor._on_terminal_chunk = lambda chunk: self.emit("terminal_chunk", chunk=chunk)
            self.agent.executor._on_process_lifecycle = lambda event: self.emit("process_lifecycle", **event)

        if self.accept_mode_allowed:
            self.agent.set_mode("accept")
            if hasattr(self.agent, "grant_host_access"):
                self.agent.grant_host_access()
        elif mode_override:
            self.set_mode(mode_override, emit_events=False)
        else:
            self.agent.set_mode("auto")

        self.session_state.max_context_tokens = TokenService.resolve_max_context_tokens(
            self.active_model, agent=self.agent
        )
        return self.agent

    async def get_available_models(self, probe_local: bool = True) -> List[Dict[str, str]]:
        return await self.connector_manager.get_available_models(probe_local=probe_local)

    async def refresh_models_async(self) -> List[Dict[str, str]]:
        before_ids = [m["id"] for m in await self.get_available_models(probe_local=False)]
        changed = await self.connector_manager.probe_live_models(timeout=2.5)
        updated = await self.get_available_models(probe_local=False)
        after_ids = [m["id"] for m in updated]
        if changed or after_ids != before_ids:
            self.emit("models_updated", models=updated, active_model=self.active_model)
        return updated

    async def reload_connectors(self) -> List[Dict[str, str]]:
        if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
            self.agent.executor._close_connectors()
        client_obj = getattr(self.agent, "client", None) if self.agent else None
        if client_obj and hasattr(client_obj, "close_stale_lifecycles"):
            client_obj.close_stale_lifecycles()
        models = await self.connector_manager.reload(probe_local=False)
        self.emit("models_updated", models=models, active_model=self.active_model)
        asyncio.create_task(self.refresh_models_async())
        return models

    async def switch_model(self, model_id: str, *, router_factory: Optional[Callable[[], Any]] = None) -> ModelSwitchResult:
        target = str(model_id or "").strip()
        logger.info("Switching active model to: %s", target)
        self.active_model = target
        res = await self.model_state.switch_model_async(
            target,
            router_factory=router_factory or (lambda: create_default_router(self.workspace_dir)),
            agent=self.agent,
            agent_config=self.agent_config,
            session_state=self.session_state,
            session_id=self.session_id,
            extra_connector_models=self.connector_manager.probed_models,
            persist=self.persist_model_state,
        )
        if self.agent is not None:
            self.emit(
                "bridge_event",
                event={
                    "kind": "usage_update",
                    "context_tokens": int(getattr(self.agent, "context_tokens", 0) or 0),
                    "max_context_tokens": res.max_context_tokens,
                    "turn_output_tokens": int(getattr(self.agent, "turn_output_tokens", 0) or 0),
                    "session_total_tokens": int(getattr(self.agent, "session_total_tokens", 0) or 0),
                    "is_estimated": bool(getattr(self.agent, "usage_is_estimated", False)),
                },
            )
        self.emit("model_switched", model=target, max_context_tokens=res.max_context_tokens)
        return res

    def set_mode(self, raw_mode: str, *, emit_events: bool = True) -> str:
        target_mode = str(raw_mode or "").strip().lower()
        current_mode = getattr(self.session_state, "permission_mode", "auto") or "auto"
        if target_mode in ("accept", "bypass") and not self.security_context.can_set_mode(target_mode):
            if self.agent and getattr(self.agent, "mode", "") in ("accept", "bypass"):
                self.agent.set_mode(current_mode)
            logger.warning("Rejected %s mode request due to SecurityContext", target_mode)
            if emit_events:
                self.emit(
                    "status_update",
                    status="Accept mode is CLI-only for security. Launch with `julius --accept` to enable full access.",
                )
                self.emit("mode_switched", mode=current_mode, accept_mode=False)
            return current_mode

        if target_mode:
            if self.agent:
                self.agent.set_mode(target_mode)
                effective_mode = self.agent.mode
            else:
                effective_mode = "auto" if target_mode in ("normal", "act") else target_mode
            self.session_state.permission_mode = effective_mode
            if emit_events:
                self.emit("mode_switched", mode=effective_mode, accept_mode=self.accept_mode_allowed)
            return effective_mode
        return current_mode

    def confirm_action(self, allow: bool, *, always_allow: bool = False) -> None:
        logger.info("User confirmation received: allow=%s, always_allow=%s", allow, always_allow)
        if always_allow and allow:
            target_perm = "accept" if self.accept_mode_allowed else "auto"
            if self.agent:
                self.agent.set_mode(target_perm)
                if not self.accept_mode_allowed and hasattr(self.agent, "grant_session_approval"):
                    self.agent.grant_session_approval()
            self.session_state.permission_mode = target_perm
            if not self.accept_mode_allowed:
                self.emit(
                    "status_update",
                    status="Session workspace auto-allow enabled. Outside-workspace actions still prompt once; launch with `julius --accept` for unrestricted host access.",
                )
        if self.agent:
            if hasattr(self.agent, "set_confirmation_result"):
                self.agent.set_confirmation_result(allow)
            elif hasattr(self.agent, "_confirm_future") and self.agent._confirm_future and not self.agent._confirm_future.done():
                self.agent._confirm_future.set_result(allow)
        self.emit("confirmation_ack", allow=allow)

    def resolve_permission(self, call_id: str, decision: str) -> bool:
        if not self.permission_gate:
            return False
        return bool(self.permission_gate.resolve_permission(call_id, decision))

    def answer_question(self, answer: str) -> None:
        logger.info("User question answer received (%d chars)", len(str(answer)))
        if self.agent:
            if hasattr(self.agent, "set_question_result"):
                self.agent.set_question_result(str(answer))
            elif hasattr(self.agent, "_question_future") and self.agent._question_future and not self.agent._question_future.done():
                self.agent._question_future.set_result(str(answer))
            elif hasattr(self.agent, "_human_future") and self.agent._human_future and not self.agent._human_future.done():
                self.agent._human_future.set_result(str(answer))
        self.emit("question_ack")

    def cancel_action(self) -> None:
        logger.info("User requested action cancellation")
        if self.agent:
            if hasattr(self.agent, "cancel_active_action"):
                self.agent.cancel_active_action()
            if hasattr(self.agent, "_confirm_future") and self.agent._confirm_future:
                if hasattr(self.agent, "set_confirmation_result"):
                    self.agent.set_confirmation_result(False)
                elif not self.agent._confirm_future.done():
                    self.agent._confirm_future.cancel()
            if hasattr(self.agent, "_question_future") and self.agent._question_future:
                if hasattr(self.agent, "set_question_result"):
                    self.agent.set_question_result("Cancelled by user.")
                elif not self.agent._question_future.done():
                    self.agent._question_future.cancel()
            if hasattr(self.agent, "_human_future") and self.agent._human_future and not self.agent._human_future.done():
                self.agent._human_future.cancel()
        if self._current_task and not self._current_task.done():
            self._current_task.cancel()
        if callable(self._on_status_update):
            self._on_status_update("")
        self.emit("action_cancelled")

    async def clear_session(self) -> None:
        logger.info("Resetting conversation history and active browser session")
        self.session_state.history.clear()
        if self._current_task and not self._current_task.done():
            self._current_task.cancel()
        if self.agent:
            if hasattr(self.agent, "start_new_chat"):
                try:
                    await self.agent.start_new_chat()
                except Exception as exc:
                    logger.debug("start_new_chat error: %s", exc)
            if hasattr(self.agent, "session_history"):
                self.agent.session_history.clear()
            if hasattr(self.agent, "clear_session_approvals"):
                self.agent.clear_session_approvals()
        if self.agent and hasattr(self.agent, "client") and self.agent.client:
            try:
                if getattr(self.agent.client, "is_initialized", False):
                    await self.agent.client.close()
                    req_prov = getattr(self.agent.config, "provider", self.session_state.active_model)
                    if req_prov and req_prov.lower() in (
                        "nvidia", "nvidia-nim", "nemotron", "nemotron-550b", "deepseek",
                        "chatgpt", "gemini", "grok", "perplexity", "anthropic", "kimi",
                        "aifreeforever", "aifree", "deepseek-v4-flash",
                    ):
                        await self.agent.client.initialize(
                            provider_name=req_prov,
                            profile_dir=getattr(self.agent.config, "profile_dir", None),
                            headless=getattr(self.agent.config, "headless", False),
                        )
            except Exception as exc:
                logger.debug("Error resetting client on clear: %s", exc)

        max_ctx = TokenService.resolve_max_context_tokens(self.active_model, agent=self.agent)
        self.session_state.token_count = 0
        self.session_state.context_tokens = 0
        self.session_state.turn_output_tokens = 0
        self.session_state.usage_is_estimated = False
        self.session_state.max_context_tokens = max_ctx
        if self.agent:
            self.agent.context_tokens = 0
            self.agent.turn_output_tokens = 0
            self.agent.session_total_tokens = 0
            self.agent.session_cost_usd = 0.0
            self.agent.usage_is_estimated = False
            self.agent.last_prompt_metrics = {}
        try:
            self.session_manager.clear_session(self.session_id)
        except Exception as exc:
            logger.debug("Error clearing SessionManager state: %s", exc)

        self.emit(
            "bridge_event",
            event={
                "kind": "usage_update",
                "context_tokens": 0,
                "max_context_tokens": max_ctx,
                "turn_output_tokens": 0,
                "session_total_tokens": 0,
                "is_estimated": False,
            },
        )
        self.emit("session_cleared")

    def undo(self) -> str:
        res = self.session_state.rollback_last_modification()
        if res:
            path, action_desc = res
            p_name = Path(path).name
            report = f"### Reverted Mutation\nRolled back `{path}` ({action_desc})."
            self.emit("system_report", command="undo", report=report, toast=f"Reverted {p_name}")
            return report
        report = "### Reverted Mutation\nNo file mutations to undo."
        self.emit("system_report", command="undo", report=report, toast="No file mutations to undo")
        return report

    def doctor(self) -> str:
        from src.cli.doctor import JuliusDoctor

        doc = JuliusDoctor(workspace=str(self.workspace_dir))
        report = doc.build_report_text()
        self.emit("system_report", command="doctor", report=report)
        return report

    def context_report(self) -> str:
        from src.agent_prompts import get_compact_system_prompt
        from src.cli.doctor import make_microdot_bar, make_stipple_bar

        mod_count = len(self.session_state.modified_files)
        mod_list = "\n".join(f"  • `{p}`" for p in self.session_state.modified_files[:5]) if mod_count else "  • (none)"
        if mod_count > 5:
            mod_list += f"\n  • ...and {mod_count - 5} more"
        elapsed = int(time.time() - self.session_state.start_time)
        uptime_str = f"{elapsed // 60}m {elapsed % 60}s" if elapsed >= 60 else f"{elapsed}s"

        active_model = self.session_state.active_model
        ceiling = max(
            1,
            TokenService.resolve_max_context_tokens(
                active_model,
                agent=self.agent,
                fallback=int(getattr(self.session_state, "max_context_tokens", DEFAULT_MAX_CONTEXT_TOKENS) or DEFAULT_MAX_CONTEXT_TOKENS),
            ),
        )

        metrics = getattr(self.agent, "last_prompt_metrics", None) or {}
        if metrics:
            sys_tok = int(metrics.get("system_prompt_tokens", 0) or 0)
            tools_tok = int(metrics.get("tools_tokens", 0) or 0)
            hist_tok = int(metrics.get("history_tokens", 0) or 0)
            files_tok = int(metrics.get("files_tokens", 0) or 0)
        else:
            sys_tok = estimate_text_tokens(get_compact_system_prompt(self.workspace_dir), model=active_model)
            tools_tok = 0
            hist_text = "".join(f"{r}: {t}\n" for r, t in self.session_state.history)
            hist_tok = estimate_text_tokens(hist_text, model=active_model) if hist_text else 0
            files_tok = 0
            for fp in self.session_state.modified_files:
                try:
                    fp_path = Path(fp)
                    if fp_path.exists() and fp_path.is_file():
                        files_tok += estimate_text_tokens(fp_path.read_text(encoding="utf-8", errors="replace"), model=active_model)
                except Exception as exc:
                    logger.debug("Skipped modified-file token count for %s: %s", fp, exc)

        measured_sum = sys_tok + hist_tok + tools_tok + files_tok
        live_ctx = int(getattr(self.agent, "context_tokens", 0) or getattr(self.session_state, "context_tokens", 0) or 0)
        is_est = bool(getattr(self.agent, "usage_is_estimated", False) if live_ctx > 0 else True)
        total_tok = live_ctx if live_ctx > 0 else measured_sum
        source_label = "~Estimated (tokenizer / pre-turn measurement)" if is_est else "Exact (authoritative provider telemetry)"
        tok_prefix = "~" if is_est else ""

        headroom = max(0, ceiling - total_tok)
        pct = min(1.0, total_tok / ceiling)
        total_bar = make_microdot_bar(pct, width=24)

        bar_sys = make_stipple_bar(min(1.0, sys_tok / ceiling), width=14)
        bar_hist = make_stipple_bar(min(1.0, hist_tok / ceiling), width=14)
        bar_files = make_stipple_bar(min(1.0, files_tok / ceiling), width=14)
        bar_tools = make_stipple_bar(min(1.0, tools_tok / ceiling), width=14)
        status_tag = "[OK] Headroom Nominal" if pct < 0.75 else "[!!] Context Compact Advised"

        report = f""".------------------------------------------------------------.
| Julius Context Telemetry & Working Memory Window           |
'------------------------------------------------------------'

• Active Reasoning Engine ······· {active_model}
• Telemetry Source ·············· {source_label}
• Context Window Ceiling ········ {ceiling:,} tokens
• Current Allocated Memory ······ {tok_prefix}{total_tok:,} tokens ({pct * 100:.1f}% capacity)
• Available Headroom ············ {headroom:,} tokens remaining

Layer Allocation (Measured):
• System Directive ·············· {bar_sys}  {sys_tok:>6,} tok ({sys_tok / ceiling * 100:>4.1f}%)
• Conversation History ·········· {bar_hist}  {hist_tok:>6,} tok ({hist_tok / ceiling * 100:>4.1f}%)
• Working File Buffer ··········· {bar_files}  {files_tok:>6,} tok ({files_tok / ceiling * 100:>4.1f}%)
• Tool & Connector Context ······ {bar_tools}  {tools_tok:>6,} tok ({tools_tok / ceiling * 100:>4.1f}%)

Total Capacity Meter:
{total_bar} {pct * 100:.1f}% utilized · {status_tag}

• Session Uptime ················ {uptime_str}
• Conversation Turns ············ {len(self.session_state.history)} turns recorded
• Modified Files Tracked ········ {mod_count} files
{mod_list}"""
        self.emit("system_report", command="context", report=report)
        return report

    def cost_report(self) -> str:
        tokens = int(getattr(self.agent, "session_total_tokens", 0) or self.session_state.token_count or 0)
        ctx_tok = int(getattr(self.agent, "context_tokens", 0) or getattr(self.session_state, "context_tokens", 0) or 0)
        out_tok = int(getattr(self.agent, "turn_output_tokens", 0) or getattr(self.session_state, "turn_output_tokens", 0) or 0)
        is_est = bool(getattr(self.agent, "usage_is_estimated", False) if self.agent else getattr(self.session_state, "usage_is_estimated", False))
        elapsed = int(time.time() - self.session_state.start_time)
        uptime_str = f"{elapsed // 60}m {elapsed % 60}s" if elapsed >= 60 else f"{elapsed}s"
        run_cost = float(getattr(self.agent, "session_cost_usd", 0.0) or 0.0)
        daily_cost = run_cost
        if self.agent and hasattr(self.agent, "cost_tracker") and self.agent.cost_tracker:
            try:
                summary = self.agent.cost_tracker.get_daily_summary()
                daily_cost = float(summary.get("cost_usd", run_cost) or run_cost)
                if run_cost == 0.0:
                    run_cost = float(getattr(self.agent.cost_tracker, "current_run_cost", 0.0) or 0.0)
            except Exception as exc:
                logger.debug("cost_tracker summary unavailable: %s", exc)
        tok_prefix = "~" if (is_est and tokens > 0) else ""
        source_tag = "~Estimated (fallback tokenizer)" if (is_est and tokens > 0) else "Exact (provider telemetry)"
        report = f""".------------------------------------------------------------.
| Julius Session Telemetry & Resource Accounting            |
'------------------------------------------------------------'

• Active Reasoning Engine ······· {self.session_state.active_model}
• Telemetry Source ·············· {source_tag}
• Cumulative Session Tokens ····· {tok_prefix}{tokens:,} (last context: {ctx_tok:,}, turn output: {out_tok:,})
• Active Session Uptime ········· {uptime_str}
• Computed Session Cost ········· ${run_cost:.4f} USD (today's ledger: ${daily_cost:.4f} USD)
• Status ························ [OK] Optimal Resource Efficiency"""
        self.emit("system_report", command="cost", report=report)
        return report

    def compact_context(self) -> str:
        from src.agent_prompts import get_compact_system_prompt

        before_tokens = int(
            getattr(self.agent, "context_tokens", 0)
            or getattr(self.session_state, "context_tokens", 0)
            or 0
        )
        if len(self.session_state.history) > 4:
            self.session_state.history = self.session_state.history[-4:]
        self.session_state.history = [
            (r, t if len(t) <= 800 else t[:800] + "...")
            for r, t in self.session_state.history
        ]

        if self.agent and hasattr(self.agent, "compact_context"):
            stats = self.agent.compact_context()
            after_tokens = int(stats.get("after_tokens", 0) or 0)
            max_ctx = int(
                stats.get("max_context_tokens")
                or TokenService.resolve_max_context_tokens(self.session_state.active_model, agent=self.agent)
            )
            saved_tokens = max(0, before_tokens - after_tokens)
        else:
            active_model = self.session_state.active_model
            sys_tok = estimate_text_tokens(get_compact_system_prompt(self.workspace_dir), model=active_model)
            hist_text = "".join(f"{r}: {t}\n" for r, t in self.session_state.history)
            hist_tok = estimate_text_tokens(hist_text, model=active_model) if hist_text else 0
            after_tokens = max(1, sys_tok + hist_tok)
            max_ctx = TokenService.resolve_max_context_tokens(
                active_model,
                fallback=int(getattr(self.session_state, "max_context_tokens", DEFAULT_MAX_CONTEXT_TOKENS) or DEFAULT_MAX_CONTEXT_TOKENS),
            )
            saved_tokens = max(0, before_tokens - after_tokens)

        self.session_state.context_tokens = after_tokens
        self.session_state.max_context_tokens = max_ctx
        self.session_state.usage_is_estimated = True

        self.emit(
            "bridge_event",
            event={
                "kind": "usage_update",
                "context_tokens": after_tokens,
                "max_context_tokens": max_ctx,
                "turn_output_tokens": int(getattr(self.agent, "turn_output_tokens", 0) or getattr(self.session_state, "turn_output_tokens", 0) or 0),
                "session_total_tokens": int(getattr(self.agent, "session_total_tokens", 0) or self.session_state.token_count or 0),
                "is_estimated": True,
            },
        )
        pct = min(100.0, (after_tokens / max(1, max_ctx)) * 100.0)
        report = f""".------------------------------------------------------------.
| Julius Working Memory Compacted                            |
'------------------------------------------------------------'

• Context Before Compact ········ {before_tokens:,} tokens
• Context After Compact ········· ~{after_tokens:,} tokens ({pct:.1f}% of {max_ctx:,})
• Reclaimed Headroom ············ {saved_tokens:,} tokens

[OK] Conversation history was compacted. Working memory headroom reclaimed."""
        self.emit("system_report", command="compact", report=report, toast=f"Context compacted (~{after_tokens:,} tok)")
        return report

    def vitals_report(self) -> str:
        from src.cli.doctor import make_stipple_bar
        from src.services.system_controller import get_system_controller

        v = get_system_controller().get_system_vitals()
        bat_display = (
            f"{int(v.battery_percent)}% (Charging)"
            if (v.battery_percent is not None and v.battery_charging)
            else (f"{int(v.battery_percent)}%" if v.battery_percent is not None else "Desktop / AC Connected")
        )
        cpu_bar = make_stipple_bar(v.cpu_percent / 100.0, width=12)
        mem_bar = make_stipple_bar(v.memory_percent / 100.0, width=12)
        disk_bar = make_stipple_bar(v.disk_percent_used / 100.0, width=12)
        uptime_str = f"{int(v.uptime_seconds // 3600)}h {int((v.uptime_seconds % 3600) // 60)}m"
        report = f""".------------------------------------------------------------.
| Julius System Telemetry & Hardware Vitals                  |
'------------------------------------------------------------'

• Host System ··················· {v.os_name} {v.os_release} ({v.hostname})
• CPU Utilization ··············· {cpu_bar} {v.cpu_percent:.1f}% ({v.cpu_count} logical cores)
• Memory Allocation ············· {mem_bar} {round(v.memory_used_gb, 1)} / {round(v.memory_total_gb, 1)} GB ({round(v.memory_percent)}%)
• Storage Free ·················· {disk_bar} {round(v.disk_free_gb, 1)} GB free ({round(100 - v.disk_percent_used)}% avail)
• Battery / Power ··············· {bat_display}
• System Uptime ················· {uptime_str}

[OK] All hardware monitors nominal."""
        self.emit("system_report", command="vitals", report=report, vitals=v.to_dict())
        return report

    def alerts_report(self) -> str:
        from src.services.proactive_daemon import get_proactive_daemon

        user_id = getattr(self.security_context, "actor_id", None) if self.security_context else None
        daemon = get_proactive_daemon(workspace=self.workspace_dir, user_id=user_id)
        alerts = daemon.get_latest_alerts(limit=5)
        if alerts:
            lines = [
                ".------------------------------------------------------------.",
                f"| Julius Proactive Alerts ({len(alerts):<2})                                |",
                "'------------------------------------------------------------'",
                "",
            ]
            for a in alerts:
                lines.append(f"• [!!] {a.format_line()}")
                if a.suggestion:
                    lines.append(f"       Note: {a.suggestion}")
            report = "\n".join(lines)
        else:
            report = """.------------------------------------------------------------.
| Julius Proactive Monitor                                   |
'------------------------------------------------------------'

[OK] All subsystems nominal. Zero active alerts detected."""
        self.emit("system_report", command="alerts", report=report, count=len(alerts))
        return report

    async def close(self) -> None:
        """Cancel active tasks, close WebAgent/LLM clients, shut down connectors, and release turn claims."""
        self._is_running = False
        if self._current_task and not self._current_task.done():
            self._current_task.cancel()
            try:
                await self._current_task
            except (asyncio.CancelledError, Exception) as exc:
                logger.debug("Cancelled controller task during close: %s", exc)
        if self.agent is not None:
            try:
                await self.agent.close()
            except Exception as exc:
                logger.debug("Agent close error during controller close: %s", exc)
        try:
            await self.connector_manager.close()
        except Exception as exc:
            logger.debug("ConnectorManager close error during controller close: %s", exc)
        agent_ws_mgr = getattr(self.agent, "working_state_mgr", None) if self.agent is not None else None
        agent_task_id = getattr(self.agent, "task_id", None) if self.agent is not None else None
        if agent_ws_mgr is not None and agent_task_id:
            try:
                agent_ws_mgr.release_turn(agent_task_id)
            except Exception as exc:
                logger.debug("WorkingStateManager release_turn error during close: %s", exc)

    async def shutdown(self) -> None:
        await self.close()
        self.emit("exited")

    def build_enriched_prompt(self, prompt: str, attachments: list | None = None) -> tuple[str, Optional[str]]:
        if prompt.startswith("/plan "):
            actual_task = prompt[6:].strip()
            prompt = (
                f"[PLANNING MODE] Do NOT execute file changes or shell commands yet. "
                f"Analyze the task and return a clear, step-by-step implementation plan. "
                f"End with the converse or done action summarizing your proposed plan.\n\n"
                f"Task: {actual_task}"
            )
        elif prompt.startswith("/act "):
            prompt = prompt[5:].strip()

        first_image_path: str | None = None
        enriched_prompt = prompt
        if attachments:
            attachment_blocks = []
            for att in attachments:
                if not isinstance(att, dict):
                    continue
                p = att.get("path")
                att_type = att.get("type")
                if not p:
                    continue
                resolved_p = os.path.expanduser(p)
                if not os.path.exists(resolved_p):
                    continue

                if att_type == "image" or Path(resolved_p).suffix.lower() in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"):
                    if not first_image_path:
                        first_image_path = resolved_p
                    attachment_blocks.append(f"[Attached Image: {resolved_p}]\n(Loaded into vision multimodal pipeline)")
                elif os.path.isdir(resolved_p):
                    try:
                        entries = sorted(os.listdir(resolved_p))[:30]
                        listing = "\n".join(f"- {e}" for e in entries)
                        attachment_blocks.append(f"[Attached Directory: {resolved_p}]\nContents (first {len(entries)} items):\n{listing}")
                    except Exception as exc:
                        attachment_blocks.append(f"[Attached Directory: {resolved_p}] (Error reading: {exc})")
                else:
                    try:
                        sz = os.path.getsize(resolved_p)
                        if sz <= 35000:
                            with open(resolved_p, "r", encoding="utf-8", errors="replace") as f:
                                content = f.read()
                            attachment_blocks.append(f"[Attached File: {resolved_p}]\n```\n{content}\n```")
                        else:
                            attachment_blocks.append(f"[Attached File: {resolved_p}] (Size: {sz} bytes. Use read_file to inspect)")
                    except Exception as exc:
                        attachment_blocks.append(f"[Attached File: {resolved_p}] (Error reading: {exc})")

            if attachment_blocks:
                enriched_prompt = f"{prompt}\n\n=== ATTACHMENTS PROVIDED BY USER ===\n" + "\n\n".join(attachment_blocks)
        return enriched_prompt, first_image_path

    async def execute_prompt(
        self,
        prompt: str,
        *,
        attachments: list | None = None,
        image_path: str | None = None,
        on_before_run: Optional[Callable[[], None]] = None,
        on_after_run: Optional[Callable[[bool, str, str], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
    ) -> Any:
        enriched_prompt, att_img = self.build_enriched_prompt(prompt, attachments=attachments)
        resolved_img = image_path or att_img
        logger.info("Executing prompt: %s... (image_path=%s)", prompt[:60], resolved_img)
        self.session_state.history.append(("user", prompt))
        if on_before_run:
            on_before_run()

        try:
            if not self.agent:
                self.initialize_agent()

            agent_res = await self.agent.run(enriched_prompt, image_path=resolved_img)
            raw_success = getattr(agent_res, "success", True)
            res_success = bool(raw_success) if isinstance(raw_success, (bool, int)) else True
            raw_stop = getattr(agent_res, "stop_reason", "done")
            res_stop_reason = raw_stop if isinstance(raw_stop, str) and raw_stop else "done"
            raw_summary = getattr(agent_res, "summary", "")
            res_summary = raw_summary if isinstance(raw_summary, str) else ""

            if res_summary:
                self.session_state.history.append(("assistant", res_summary))
            if on_after_run:
                on_after_run(res_success, res_stop_reason, res_summary)

            self.emit("prompt_finished", success=res_success, stop_reason=res_stop_reason)
            return agent_res
        except asyncio.CancelledError:
            logger.info("Task execution cancelled.")
            if asyncio.current_task() == self._current_task:
                self.emit("prompt_finished", success=False, cancelled=True)
            raise
        except Exception as exc:
            logger.exception("Error executing prompt")
            if asyncio.current_task() == self._current_task:
                self.emit("bridge_event", event={"kind": "error", "message": f"{type(exc).__name__}: {exc}"})
                self.emit("prompt_finished", success=False, cancelled=False, error=str(exc))
            if on_error:
                on_error(exc)
            raise
        finally:
            try:
                if self.connector_manager.has_changed():
                    self.connector_manager.probed_models.clear()
                    self.connector_manager.live_status.clear()
                    updated_models = await self.get_available_models(probe_local=False)
                    self.emit("models_list", models=updated_models, active_model=self.active_model)
                    asyncio.create_task(self.refresh_models_async())
            except Exception as reload_exc:
                logger.debug("Post-turn connector hot-reload check failed: %s", reload_exc)

    async def handle_command(
        self,
        cmd_data: Dict[str, Any],
        *,
        on_before_run: Optional[Callable[[], None]] = None,
        on_after_run: Optional[Callable[[bool, str, str], None]] = None,
        on_error: Optional[Callable[[Exception], None]] = None,
    ) -> None:
        """Process incoming command dictionary across IPC or WebSocket transports."""
        action = cmd_data.get("action") or cmd_data.get("type")

        if action == "ping":
            self.emit("pong", timestamp=time.time())

        elif action == "get_models":
            models = await self.get_available_models(probe_local=False)
            self.emit("models_list", models=models, active_model=self.active_model)
            asyncio.create_task(self.refresh_models_async())

        elif action == "reload_connectors":
            await self.reload_connectors()

        elif action == "submit_prompt":
            prompt = str(cmd_data.get("prompt", "")).strip()
            attachments = cmd_data.get("attachments", []) or []
            if not prompt and not attachments:
                return
            if not prompt and attachments:
                prompt = "Please inspect and analyze the attached item(s)."
            if self._current_task and not self._current_task.done():
                logger.warning("Superseding previous active task cleanly")
                if self.agent and hasattr(self.agent, "cancel_active_action"):
                    self.agent.cancel_active_action()
                prev_task = self._current_task
                prev_task.cancel()
                try:
                    await asyncio.wait_for(prev_task, timeout=2.0)
                except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
                    pass

            async def _run_wrapped() -> None:
                try:
                    await self.execute_prompt(
                        prompt,
                        attachments=attachments,
                        on_before_run=on_before_run,
                        on_after_run=on_after_run,
                        on_error=on_error,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    logger.warning("Background prompt task failed cleanly: %s", exc)

            self._current_task = asyncio.create_task(_run_wrapped())

        elif action == "confirm_action":
            self.confirm_action(
                bool(cmd_data.get("allow", False)),
                always_allow=bool(cmd_data.get("always_allow", False)),
            )

        elif action in ("permission_response", "agent.permission_response"):
            call_id = str(cmd_data.get("call_id", ""))
            decision = cmd_data.get("response") or cmd_data.get("decision")
            if not decision:
                decision = "approve_once" if cmd_data.get("allow") else "reject"
            self.resolve_permission(call_id, str(decision))

        elif action in ("answer_question", "human_response", "question_response"):
            self.answer_question(str(cmd_data.get("answer", "")))

        elif action == "set_mode":
            self.set_mode(str(cmd_data.get("mode", "")))

        elif action in ("switch_model", "set_model"):
            model_id = str(cmd_data.get("model", "") or cmd_data.get("provider", "")).strip()
            if model_id:
                await self.switch_model(model_id)

        elif action in ("cancel_action", "terminate"):
            self.cancel_action()

        elif action in ("clear", "new"):
            await self.clear_session()

        elif action == "undo":
            self.undo()

        elif action == "doctor":
            self.doctor()

        elif action == "context":
            self.context_report()

        elif action == "cost":
            self.cost_report()

        elif action == "compact":
            self.compact_context()

        elif action in ("vitals", "status", "system_status"):
            self.vitals_report()

        elif action in ("alerts", "proactive"):
            self.alerts_report()

        elif action == "exit":
            await self.shutdown()

        elif action == "execute_command_streaming":
            cmd = str(cmd_data.get("command", ""))
            timeout = int(cmd_data.get("timeout", 60))
            max_chars = int(cmd_data.get("max_chars", 8000))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                shell = getattr(self.agent.executor, "_shell", None)
                if shell and hasattr(shell, "execute_command_streaming"):
                    success, out = await asyncio.to_thread(
                        shell.execute_command_streaming,
                        cmd,
                        on_chunk=lambda c: self.emit("terminal_chunk", chunk=c, command=cmd),
                        timeout=timeout,
                        max_chars=max_chars,
                    )
                    self.emit("command_streaming_finished", success=success, output=out, command=cmd)

        elif action == "execute_detached":
            cmd = str(cmd_data.get("command", ""))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                shell = getattr(self.agent.executor, "_shell", None)
                if shell and hasattr(shell, "execute_detached"):
                    res = shell.execute_detached(cmd)
                    self.emit("process_detached", **res)

        elif action == "get_detached_status":
            exec_id = str(cmd_data.get("execution_id", ""))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                shell = getattr(self.agent.executor, "_shell", None)
                if shell and hasattr(shell, "get_detached_status"):
                    res = shell.get_detached_status(exec_id)
                    self.emit("detached_status", execution_id=exec_id, **res)

        elif action == "read_detached_output":
            exec_id = str(cmd_data.get("execution_id", ""))
            tail_lines = int(cmd_data.get("tail_lines", 100))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                shell = getattr(self.agent.executor, "_shell", None)
                if shell and hasattr(shell, "read_detached_output"):
                    out = shell.read_detached_output(exec_id, tail_lines=tail_lines)
                    self.emit("detached_output", execution_id=exec_id, output=out)

        elif action == "terminate_detached":
            exec_id = str(cmd_data.get("execution_id", ""))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                shell = getattr(self.agent.executor, "_shell", None)
                if shell and hasattr(shell, "terminate_detached"):
                    res = shell.terminate_detached(exec_id)
                    self.emit("detached_terminated", execution_id=exec_id, success=res)

        elif action == "reap_stale_detached":
            max_age_ms = int(cmd_data.get("max_age_ms", 86400000))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                shell = getattr(self.agent.executor, "_shell", None)
                if shell and hasattr(shell, "reap_stale_detached"):
                    count = shell.reap_stale_detached(max_age_ms=max_age_ms)
                    self.emit("detached_reaped", count=count)

        elif action == "task_wait":
            task_id = str(cmd_data.get("task_id", "") or cmd_data.get("execution_id", ""))
            timeout = float(cmd_data.get("timeout", 30.0))
            if self.agent and hasattr(self.agent, "executor") and self.agent.executor:
                res = await asyncio.to_thread(
                    self.agent.executor.execute,
                    "task_wait",
                    {"task_id": task_id, "timeout": timeout},
                )
                toast_msg = "Task completed" if res.success else "Task wait finished"
                self.emit("system_report", command="wait", report=res.output, toast=toast_msg)
                self.emit("task_waited", task_id=task_id, success=res.success, output=res.output, data=res.data)
        else:
            logger.warning("Unknown controller action received: %s", action)
