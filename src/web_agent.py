"""
Autonomous agent loop.

This is the main orchestrator that ties together:
- Observation (workspace state)
- Reasoning (LLM)
- Action execution (bash, file ops, git)
- Safety (confirmation, abort, limits)

Loop: observe → build prompt → send to web chat → parse JSON → safety check → execute → repeat
"""

from __future__ import annotations
from typing import Any, Callable

import asyncio
import difflib
import inspect
import json
import logging
import os
import re
import shlex
import signal
import sys
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .action_executor import ActionExecutor, ActionResult
from .agent_config import AgentConfig
from .agent_prompts import (
    SYSTEM_PROMPT,
    VALID_ACTIONS,
    is_valid_action,
    READ_ONLY_ACTIONS,
    build_error_prompt,
    build_initial_prompt,
    build_step_prompt,
    attempt_json_fix,
    extract_json_block,
    is_json_or_protocol,
    normalize_actions,
    format_batch_results,
)
from .context_injector import build_workspace_context
from .citation_extractor import ObservedUrlRegistry
from .services.live_search import get_live_clock_context
from src.errors import AgentBudgetError
from src.providers import LLMRouter, ProviderRouter, create_default_router, LLMResponse
from src.providers.base import ChatMessage
from src.providers.router import estimate_text_tokens, estimate_messages_tokens
from src.telemetry.cost import CostTracker
from .prompt_linter import lint_prompt
from .response_validator import validate_action
from .memory import WorkingStateManager, TaskWorkingState
from .cli.presenter import (
    Spinner,
    render_confirmation_prompt,
    render_final_answer,
    render_error,
)

try:
    from .self_healer import SelfHealer
    _HEALER_AVAILABLE = True
except ImportError:
    _HEALER_AVAILABLE = False


logger = logging.getLogger(__name__)


@dataclass
class StepRecord:
    """Record of a single agent step."""
    step: int
    thought: str
    action: str
    args: dict
    result: str
    success: bool
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())
    duration_ms: int = 0
    file_change: dict | None = None


@dataclass
class AgentResult:
    """Final result after the agent loop completes."""
    success: bool
    summary: str
    steps: list[StepRecord]
    total_steps: int
    elapsed_seconds: float
    stop_reason: str  # 'done' | 'max_steps' | 'abort' | 'error'

    def as_markdown(self) -> str:
        lines = [
            '# Agent Run Report',
            '',
            f'**Status**: {"✅ Success" if self.success else "❌ Failed"}',
            f'**Stop reason**: {self.stop_reason}',
            f'**Total steps**: {self.total_steps}',
            f'**Elapsed**: {self.elapsed_seconds:.1f}s',
            '',
            '## Summary',
            self.summary,
            '',
            '## Step History',
        ]
        for step in self.steps:
            status = '✅' if step.success else '❌'
            lines.append(f'\n### Step {step.step} — {step.action} {status}')
            lines.append(f'**Thought**: {step.thought}')
            lines.append(f'**Result**: {step.result[:200]}...' if len(step.result) > 200 else f'**Result**: {step.result}')
        return '\n'.join(lines)


def _clean_payload(data: Any) -> Any:
    """Sanitize thought and terminal action args of any leaked thinking tags and auto-heal missing thought/args."""
    from .response_validator import _auto_heal_action_item
    if isinstance(data, list):
        cleaned_items = []
        for item in data:
            if isinstance(item, dict):
                _auto_heal_action_item(item)
                cleaned_items.append(item)
        if len(cleaned_items) == 1:
            return cleaned_items[0]
        return {"actions": cleaned_items, "mode": "sequential"}

    if not isinstance(data, dict):
        return data

    _auto_heal_action_item(data)
    batch_key = next((k for k in ('actions', 'batch', 'steps') if isinstance(data.get(k), list)), None)
    if batch_key:
        cleaned_items = []
        for item in data[batch_key]:
            if isinstance(item, dict):
                _auto_heal_action_item(item)
                cleaned_items.append(item)
        data[batch_key] = cleaned_items
    return data


class WebAgent:
    """
    Autonomous agent that uses an LLM for reasoning and
    executes real actions on the local machine.
    """

    def __init__(self, config: AgentConfig | None = None, on_event: Callable | None = None,
                 shared_client: Any | None = None, keep_browser_open: bool = True) -> None:
        self.config = config or AgentConfig()
        self.on_event = on_event
        # If a shared client is provided or keep_browser_open is True, stay connected across runs
        self._owns_client = shared_client is None
        self.keep_browser_open = keep_browser_open if keep_browser_open is not None else getattr(self.config, 'keep_browser_open', True)
        self.router = create_default_router(self.config.allowed_directory)
        if hasattr(self.router, "active_provider") and getattr(self.config, "provider", None):
            self.router.active_provider = self.config.provider
        self.client = shared_client if shared_client else self.router
        if hasattr(self.router, "status_listener"):
            self.router.status_listener = lambda msg: self._emit('status', message=msg)
        if hasattr(self.client, "status_listener"):
            self.client.status_listener = lambda msg: self._emit('status', message=msg)
        self.cost_tracker = CostTracker(db_path=str(Path(self.config.allowed_directory) / ".julius" / "cost_stats.db"))
        self.executor = ActionExecutor(
            workspace_root=self.config.allowed_directory,
            max_file_read_lines=self.config.max_file_read_lines,
            max_bash_output_chars=self.config.max_bash_output_chars,
            bash_timeout=self.config.bash_timeout,
            user_role=os.getenv("JULIUS_ROLE", "developer"),
        )

        self._steps: list[StepRecord] = []
        self._file_read_ledger: dict[str, dict] = {}
        self._evidence_items: list[str] = []
        self._observed_url_registry = ObservedUrlRegistry()
        self._aborted: bool = False
        self._abort_listener = None
        self._prev_sigint_handler: Any = None
        self._confirm_future: asyncio.Future[bool] | None = None
        self._host_access_granted: bool = False
        self.mode: str = "build"
        self._pending_system_reminder: str | None = None
        self.working_state_mgr = WorkingStateManager(self.config.allowed_directory)
        self.current_working_state: TaskWorkingState | None = None
        self._current_in_flight_action: str | None = None
        self._current_in_flight_file: str | None = None
        self._is_running: bool = False
        self.session_history: list[dict[str, Any]] = []
        self.context_tokens: int = 0
        self.turn_output_tokens: int = 0
        self.session_total_tokens: int = 0
        self.session_cost_usd: float = 0.0
        self.usage_is_estimated: bool = False
        self.last_prompt_metrics: dict[str, Any] = {}
        self.max_context_tokens: int = self._resolve_max_context_tokens()

    PLAN_ENTER_REMINDER = """<system-reminder>
You are in Plan mode. Discuss the plan with the user directly in the conversation. Do not create or update plan files unless the user explicitly asks you to; when they do, write them only in: .julius/plans/
Do not modify any other files or ask a subagent to do so.
You remain in Plan mode until the user switches agents. If the user asks you to implement changes, do not do so. Tell them they need to switch agents.
</system-reminder>"""

    PLAN_LEAVE_REMINDER = """<system-reminder>
You are NO LONGER in Plan mode. The previous Plan restrictions no longer apply. Any Plan mode instructions from earlier in this conversation are no longer active.
</system-reminder>"""

    @property
    def task_id(self) -> str | None:
        """Active task ID from current working state, if available."""
        return self.current_working_state.task_id if self.current_working_state else None

    def _get_mode_banner(self) -> str:
        """Format dynamic mode banner and consume any pending departure/entry reminders."""
        reminder = self.get_system_reminder()
        reminder_str = f"{reminder}\n\n" if reminder else ""
        if self.mode == "plan":
            return (
                "### [PLAN MODE ACTIVE - READ ONLY PLANNING & ARCHITECTURAL REASONING]\n"
                f"{reminder_str}"
                "Do NOT execute file writes, deletes, or modifying commands. Analyze the task, inspect code, and formulate a clear, structured implementation plan using converse or done.\n\n"
            )
        elif reminder_str:
            return f"{reminder_str}"
        elif self.mode in ("accept", "bypass"):
            return "### [ACCEPT MODE ACTIVE - FULL UNRESTRICTED EXECUTION]\nYou have full unrestricted access across the host. Execute all required operations directly without limitation.\n\n"
        return ""

    def _is_safe_plan_path(self, target_path: str | Path) -> bool:
        """Verify that target_path strictly resolves to within <workspace_root>/.julius/plans/."""
        if not target_path or not str(target_path).strip():
            return False
        try:
            ws_root = getattr(self.config, "allowed_directory", ".")
            ws_path = Path(ws_root).resolve()
            plan_dir = (ws_path / ".julius" / "plans").resolve()
            raw_str = str(target_path).strip()
            if not raw_str.startswith("\\\\"):
                clean_path = raw_str.replace("\\", "/")
            else:
                clean_path = raw_str
            expanded = os.path.expanduser(clean_path)
            target = Path(expanded)
            resolved = (target if target.is_absolute() else (ws_path / target)).resolve()
            if os.name == "nt":
                norm_res = os.path.normcase(str(resolved))
                norm_plan = os.path.normcase(str(plan_dir))
                return os.path.commonpath([norm_res, norm_plan]) == norm_plan
            return resolved == plan_dir or plan_dir in resolved.parents
        except Exception:
            return False

    def _resolve_max_context_tokens(self) -> int:
        """Resolve the active model/provider context window ceiling dynamically."""
        active_prov = (
            getattr(self.router, "_active_model", None)
            or getattr(self.config, "provider", None)
            or getattr(self.router, "_active_provider", None)
        )
        for source in (getattr(self, "client", None), getattr(self, "router", None)):
            if source and hasattr(source, "get_max_context_tokens"):
                try:
                    val = int(source.get_max_context_tokens(active_prov))
                    if val > 0:
                        return val
                except Exception:
                    pass
        return 131072

    def _measure_prompt_components(
        self,
        *,
        sys_pr: str,
        connector_ctx: str,
        workspace_ctx: str,
        dir_listing: str,
        prompt: str,
        use_system_prompt: bool,
        step_num: int,
    ) -> dict[str, Any]:
        """Measure actual token breakdown across system prompt, tools/connectors, workspace/files, and history."""
        model_hint = str(getattr(self.config, "provider", "") or "")
        tools_tok = estimate_text_tokens(connector_ctx, model=model_hint)
        sys_only = sys_pr
        if connector_ctx and connector_ctx in sys_pr:
            sys_only = sys_pr.replace(connector_ctx, "")
        sys_tok = estimate_text_tokens(sys_only, model=model_hint) if use_system_prompt else estimate_text_tokens(sys_only, model=model_hint) // 4
        files_tok = estimate_text_tokens(f"{workspace_ctx}\n{dir_listing}", model=model_hint)
        session_tok = estimate_text_tokens(self._format_session_context() if self.session_history else "", model=model_hint)
        prompt_tok = estimate_text_tokens(prompt, model=model_hint)
        if step_num == 1 and not use_system_prompt:
            total_measured = max(1, prompt_tok)
            hist_tok = max(0, session_tok)
        else:
            hist_tok = max(0, prompt_tok - (files_tok if step_num == 1 else 0))
            total_measured = max(1, (sys_tok if use_system_prompt else 0) + tools_tok + prompt_tok)
        return {
            "system_prompt_tokens": sys_tok if use_system_prompt else min(sys_tok, prompt_tok),
            "tools_tokens": tools_tok,
            "files_tokens": files_tok,
            "history_tokens": hist_tok,
            "active_prompt_tokens": prompt_tok,
            "total_measured_tokens": total_measured,
        }

    def set_mode(self, mode: str) -> None:
        """Switch agent operation mode (build, plan, auto, edit, accept, bypass, manual)."""
        prev_mode = getattr(self, "mode", "build")
        norm_mode = mode.lower().strip()
        if norm_mode in ("normal", "act"):
            norm_mode = "auto"
        self.mode = norm_mode

        # Track mode entry/departure reminders
        if prev_mode != "plan" and self.mode == "plan":
            self._pending_system_reminder = self.PLAN_ENTER_REMINDER
        elif prev_mode == "plan" and self.mode != "plan":
            self._pending_system_reminder = self.PLAN_LEAVE_REMINDER

        if self.mode in ("accept", "bypass"):
            self._host_access_granted = True
            self.config.confirm_actions = False
            self.config.confirm_destructive_only = False
            self.config.confirm_writes = False
        elif self.mode == "manual":
            self._host_access_granted = False
            self.config.confirm_actions = True
            self.config.confirm_destructive_only = False
            self.config.confirm_writes = True
        elif self.mode == "plan":
            self._host_access_granted = False
            self.config.confirm_actions = True
            self.config.confirm_destructive_only = False
            self.config.confirm_writes = True
        else:
            # Safe workspace defaults: auto, build, edit
            self._host_access_granted = False
            self.config.confirm_actions = True
            self.config.confirm_destructive_only = True
            self.config.confirm_writes = False

        if hasattr(self, "executor") and self.executor:
            self.executor.set_mode(self.mode)

    def get_system_reminder(self) -> str | None:
        """Retrieve dynamic system reminder framing, consuming single-shot departure reminders."""
        if self._pending_system_reminder:
            reminder = self._pending_system_reminder
            self._pending_system_reminder = None
            return reminder
        if self.mode == "plan":
            return self.PLAN_ENTER_REMINDER
        return None

    def _is_outside_workspace(self, action_name: str, args: dict) -> bool:
        """Return True if the proposed action targets paths or commands outside the workspace."""
        try:
            ws_root = os.path.realpath(self.config.allowed_directory)
        except Exception:
            return True

        def _path_outside(raw_path: str) -> bool:
            try:
                cand = raw_path.strip()
                if not cand:
                    return False
                if os.name != "nt" and cand in (
                    "/dev/null", "/dev/zero", "/dev/urandom", "/dev/stdin", "/dev/stdout", "/dev/stderr"
                ):
                    return False
                if os.name == "nt" and cand.upper() == "NUL":
                    return False
                expanded = os.path.expanduser(cand)
                target = os.path.realpath(expanded if os.path.isabs(expanded) else os.path.join(ws_root, expanded))
                return os.path.commonpath([os.path.normcase(target), os.path.normcase(ws_root)]) != os.path.normcase(ws_root)
            except Exception:
                return True

        # 1. File actions with path argument
        path_arg = args.get("path") or args.get("file") or args.get("file_path") or args.get("directory")
        if path_arg:
            if _path_outside(str(path_arg)):
                return True

        # 2. Bash commands referencing outside paths, redirections, expansions, or host directories
        if action_name == "run_bash":
            cmd = str(args.get("command", "") or "").strip()
            if not cmd:
                return False

            # Detect dynamic shell substitutions/variables (case-insensitive for Windows env markers)
            cmd_lower = cmd.lower()
            if (
                any(marker in cmd for marker in ("$HOME", "${HOME}", "$(", "`"))
                or any(marker in cmd_lower for marker in ("%userprofile%", "%appdata%", "%localappdata%", "%systemroot%", "$env:"))
            ):
                return True

            try:
                parts = shlex.split(cmd, posix=(os.name != "nt"))
            except ValueError:
                return True

            win_drive_re = re.compile(r"^[A-Za-z]:[/\\]")
            host_prefixes = (
                "/users", "/home", "/etc", "/system", "/library", "/private/var", "/volumes",
                "/usr", "/bin", "/sbin", "/var", "/opt", "/root",
                "c:\\windows", "c:/windows", "c:\\program files", "c:/program files",
                "c:\\users", "c:/users", "c:\\programdata", "c:/programdata",
            )

            # Collect candidate path tokens including VAR=path and redirection targets (>file, >>file, <file)
            tokens_to_check: list[str] = []
            for p in parts:
                clean_p = p.strip(';,"\'&|()')
                if not clean_p:
                    continue
                redir_m = re.match(r"^(?:[0-9]*>>?|<)(.+)$", clean_p)
                if redir_m:
                    tokens_to_check.append(redir_m.group(1))
                    continue
                if "=" in clean_p and not clean_p.startswith("-"):
                    _, rhs = clean_p.split("=", 1)
                    if rhs:
                        tokens_to_check.append(rhs.strip('"\''))
                tokens_to_check.append(clean_p)

            for cand in tokens_to_check:
                if cand in (">", ">>", "<", "2>", "2>>", "|", "&&", "||", ";"):
                    continue
                if (
                    cand.startswith(("~", "/", ".."))
                    or cand.startswith("\\\\")
                    or bool(win_drive_re.match(cand))
                ):
                    if _path_outside(cand):
                        return True

            ws_lower = ws_root.lower()
            for h in host_prefixes:
                if h in cmd_lower and not ws_lower.startswith(h):
                    return True

        return False

    def set_execution_mode(self, mode: str) -> None:
        """Dynamically update agent execution mode (Autonomous, Supervised, Manual)."""
        self.config.set_execution_mode(mode)

    async def start_new_chat(self) -> None:
        """Start a fresh chat conversation on the active browser session."""
        self._steps = []
        self.session_history.clear()
        if self.client and getattr(self.client, "is_initialized", False):
            if hasattr(self.client, "start_new_conversation") and callable(self.client.start_new_conversation):
                res = self.client.start_new_conversation()
                if inspect.isawaitable(res):
                    await res

    def _is_continuation_command(self, prompt: str) -> bool:
        """Detect whether the prompt is an imperative continuation instruction."""
        p = prompt.lower().strip()
        tokens = p.split()
        if len(tokens) <= 4:
            if any(k in p for k in ("with those", "with that", "with these", "those details", "these details")):
                return False
            continuation_phrases = (
                "continue", "proceed", "resume", "keep going", "go on",
                "carry on", "keep working", "finish it", "finish this",
                "please continue", "ok continue", "yes continue"
            )
            return any(p == cp or p.startswith(cp + " ") or p.endswith(" " + cp) for cp in continuation_phrases)
        return False

    def _is_followup_query(self, prompt: str) -> bool:
        """Detect whether the prompt is an anaphoric or contextual follow-up to prior turns."""
        if not getattr(self, "session_history", None):
            return False
        # Direct continuation commands are action triggers, not conversational inquiries
        if self._is_continuation_command(prompt):
            return False
        p = prompt.lower().strip()
        followup_phrases = (
            "with those", "with that", "with these", "with them",
            "those details", "these details", "that detail", "this detail",
            "what can you do to that", "what can you do with that", "what can we do to that",
            "what can we do with that", "what can i do with that", "what can i do with those",
            "what can we do with those", "what can you do with those",
            "what about that", "what about those", "what about them", "what about this",
            "what can be done", "how to use that", "how to use those",
            "explain that", "explain those", "how about that", "how about those",
            "why did that", "how did that", "tell me more", "what does that mean",
            "and then", "next step", "what next", "do that",
            "how to fix that", "what else", "show me that",
            "based on that", "from that", "from those",
            # Hardware / device follow-up references
            "this model", "tis model", "that model", "the model",
            "my device", "this device", "that device", "the device",
            "my mac", "this mac", "my machine", "the machine", "my laptop",
            "when did", "when was", "where was", "who made",
            "how much is my", "how much is this", "how capable",
            "capable", "real world", "real-world",
            # User clarification phrases
            "i asking", "i asked", "i mean", "not you", "not you bro", "not the ai",
            "not you,", "not talking about you", "about my",
            # Prior conversation and creator inquiry references
            "the above", "above", "earlier", "who created you",
        )
        if any(marker in p for marker in followup_phrases):
            return True

        # Contextual inquiry referencing previous topics without executable command verbs
        words = p.split()
        if not any(k in p for k in ("git ", "npm ", "cargo ", "docker ", "pytest ", "chmod ", "rm -", "delete all")):
            if any(w in words for w in ("that", "those", "these", "it", "them", "which", "how", "why", "what", "when", "where", "can")):
                if any(w in words for w in ("device", "model", "mac", "macbook", "spec", "specs", "cpu", "ram", "memory", "launched", "released", "launch", "release", "market", "hardware", "chip")):
                    return True
            if len(words) <= 12 and any(w in words for w in ("that", "those", "these", "it", "them", "which", "how", "why", "what", "when", "where")):
                return True
        return False

    def _is_investigation_or_report_task(self, task: str) -> bool:
        """Return True if the task asks for debugging, root-cause analysis, auditing, comparison, or a report."""
        t_lower = task.lower().strip()
        investigation_keywords = (
            "bug", "report", "why", "investigate", "analyze", "analyse", "audit",
            "compare", "explain", "difference", "different", "rendering", "render",
            "diagnose", "inspect", "find out", "check why", "root cause", "broken",
            "gimme the report", "give me the report",
        )
        for kw in investigation_keywords:
            if re.search(r'\b' + re.escape(kw) + r'\b', t_lower):
                return True
        return False

    def _is_investigation_task(self, task: str) -> bool:
        """Alias for _is_investigation_or_report_task()."""
        return self._is_investigation_or_report_task(task)

    def _is_mutating_task(self, task: str) -> bool:
        """Return True if the task requests code modification, file creation/deletion, execution, or scraping."""
        t_lower = task.lower().strip()
        mutating_keywords = (
            "scrape", "scrap", "scrapling", "crawl", "download", "fetch", "extract",
            "clone", "create", "build", "make", "write", "edit", "modify", "update",
            "fix", "repair", "debug", "solve", "resolve", "install", "setup", "run",
            "execute", "test", "start", "delete", "remove", "program", "code", "develop",
            "implement", "scaffold", "convert", "transform", "website", "web site", "app",
            "ui", "job", "script", "send", "generate", "patch", "playwright", "check and fix",
            "/goal", "goal", "work", "do",
        )
        for kw in mutating_keywords:
            if re.search(r'\b' + re.escape(kw) + r'\b', t_lower):
                return True
        return False

    def _detect_web_research_intent(self, task: str) -> dict[str, Any]:
        """Classify whether the task needs live temporal grounding, factual lookup, dispute re-verification, GitHub inspection, or link verification."""
        raw_task = (task or "").strip()
        t_lower = raw_task.lower()

        if not raw_task:
            return {
                "is_temporal": False,
                "is_tech_research": False,
                "is_factual_lookup": False,
                "is_fact_challenge": False,
                "github_targets": [],
                "external_urls": [],
                "needs_research": False,
                "suggested_first_tool": "web_search",
            }

        # Never route Julius self-identity or local retrospective session/file queries to web search
        is_identity_or_retro = any(
            q in t_lower
            for q in (
                "who is julius", "who are you", "who are u", "what is your name",
                "tell me about yourself", "who built you", "who created you", "who are you man", "who r u",
            )
        ) or bool(
            re.search(r"\bwho\s+created\s+[\w./-]+\.(?:py|ts|tsx|js|json|md|txt|sh)\b", t_lower)
            or (
                re.search(r"\b(did\s+you\s+create|files\s+created|on\s+(?:my\s+)?desktop|what\s+files)\b", t_lower)
                and not re.search(r"\b(search\s+(?:the\s+)?(?:web|internet)|https?://)\b", t_lower)
            )
        )
        if is_identity_or_retro:
            return {
                "is_temporal": False,
                "is_tech_research": False,
                "is_factual_lookup": False,
                "is_fact_challenge": False,
                "github_targets": [],
                "external_urls": [],
                "needs_research": False,
                "suggested_first_tool": "web_search",
            }

        cur_year = datetime.now().year
        temporal_pat = (
            rf"\b(today|right\s+now|as\s+of\s+now|currently|current|latest|recent|recently|"
            rf"newest|this\s+year|this\s+month|this\s+week|news|breaking|release[sd]?|"
            rf"version|pricing|price|changelog|{cur_year}|{cur_year - 1}|{cur_year + 1})\b"
        )
        is_temporal = bool(re.search(temporal_pat, t_lower))

        tech_pat = (
            r"\b(new\s+method|best\s+way|modern|state\s+of\s+the\s+art|sota|library|libraries|"
            r"framework|frameworks|sdk|error\s+fix|how\s+to\s+fix|benchmark|paper|papers|arxiv|"
            r"official\s+docs|documentation|compare|comparison|alternative|alternatives|"
            r"deprecated|deprecation|breaking\s+change|migration|search\s+(?:the\s+)?(?:web|internet)|"
            r"search\s+online|look\s+up|lookup|verify\s+(?:this\s+|the\s+)?(?:link|url)|"
            r"check\s+(?:this\s+|the\s+)?(?:link|url))\b"
        )
        is_tech_research = bool(re.search(tech_pat, t_lower))

        # Officeholders, mutable real-world facts, elections, and live metrics require live web grounding
        office_or_mutable_pat = (
            r"\b(chie?f\s+minister|cheif\s+minister|prime\s+minister|president|vice\s+president|"
            r"governor|mayor|minister|chancellor|king|queen|pope|ceo|cto|cfo|chairperson|chairman|"
            r"captain|head\s+coach|winner|champion|runner[\s-]up|election|elections|"
            r"ruling\s+party|in\s+power|cm\s+of|pm\s+of|who\s+is\s+(?:the\s+)?(?:cm|pm)|"
            r"is\s+the\s+(?:cm|pm)|(?:current|new|present|former|next|tn)\s+(?:cm|pm)|"
            r"weather|temperature|forecast|stock\s+price|share\s+price|exchange\s+rate|standings)\b"
        )
        is_who_factual = bool(
            re.search(r"^(?:who\s+(?:is|was|won|leads?|governs?|rules?|owns?))\b", t_lower)
            and not re.search(r"\b(this\s+file|this\s+repo|this\s+code|this\s+function|on\s+(?:my\s+)?desktop|created)\b", t_lower)
        )
        is_factual_lookup = bool(re.search(office_or_mutable_pat, t_lower) or is_who_factual)

        # User explicitly demanding internet check or disputing/correcting a factual claim
        is_fact_challenge = bool(
            re.search(
                r"\b(use\s+(?:the\s+)?web\s*search|web\s*search|check\s+(?:the\s+)?(?:internet|web|online|sources?|facts?|again|properly|propelriy)|"
                r"search\s+(?:the\s+)?(?:internet|web|online|again)|google\s+(?:it|that|this)|are\s+you\s+sure|double\s+check|recheck)\b",
                t_lower,
            )
            or re.search(r"\bbut\s+[a-z][a-z\s]{1,35}\s+is\s+(?:the\s+)?(?:cm|pm|chief\s+minister|cheif\s+minister|prime\s+minister|president|ceo|governor|winner|champion)\b", t_lower)
            or (
                bool(getattr(self, "session_history", None))
                and bool(re.search(r"\b(wrong|outdated|not\s+true|not\s+him|is\s+the\s+(?:cm|pm)|won\s+the)\b", t_lower))
            )
        )

        gh_matches = re.findall(
            r"https?://(?:www\.)?github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[^\s<>\"'\])`]+)?",
            raw_task,
            flags=re.IGNORECASE,
        )
        github_targets: list[str] = []
        for g in gh_matches:
            cleaned = g.rstrip(".,;:!?")
            if cleaned and cleaned not in github_targets:
                github_targets.append(cleaned)

        all_urls = re.findall(r"https?://[^\s<>\"'\])`]+", raw_task, flags=re.IGNORECASE)
        external_urls: list[str] = []
        for u in all_urls:
            cleaned = u.rstrip(".,;:!?")
            if not cleaned:
                continue
            if any(cleaned == g for g in github_targets):
                continue
            if cleaned not in external_urls:
                external_urls.append(cleaned)

        needs_research = bool(
            is_temporal
            or is_tech_research
            or is_factual_lookup
            or is_fact_challenge
            or github_targets
            or external_urls
        )
        if github_targets:
            suggested_first_tool = "github_inspect"
        elif external_urls and re.search(r"\b(verify|reachable|alive|status|check\s+url|check\s+link|broken)\b", t_lower):
            suggested_first_tool = "verify_link"
        elif external_urls:
            suggested_first_tool = "fetch_url"
        else:
            suggested_first_tool = "web_search"

        return {
            "is_temporal": is_temporal,
            "is_tech_research": is_tech_research,
            "is_factual_lookup": is_factual_lookup,
            "is_fact_challenge": is_fact_challenge,
            "github_targets": github_targets,
            "external_urls": external_urls,
            "needs_research": needs_research,
            "suggested_first_tool": suggested_first_tool,
        }

    def _has_action_intent(self, task: str) -> bool:
        """Return True if the user's task requires tool execution (mutating work or codebase investigation/reporting)."""
        # Continuation commands inherit action intent from preceding session history
        if self._is_continuation_command(task):
            if getattr(self, "session_history", None):
                last_turn = self.session_history[-1]
                last_prompt = last_turn.get("user_prompt", "")
                last_stop = last_turn.get("stop_reason", "")
                if last_stop in ("max_steps", "error") or self._has_action_intent(last_prompt):
                    return True
            return True
        t_lower = task.lower().strip()
        # Pure conversational greetings
        if any(t_lower == g or t_lower.startswith(g + " ") for g in ("hello", "hi", "hey", "good morning", "good evening", "thanks", "thank you")):
            if len(t_lower.split()) <= 4:
                return False
        # Pure identity questions
        if any(q in t_lower for q in ("who is julius", "who are you", "what is your name", "tell me about yourself", "who built you", "who created you")):
            return False

        # Retrospective questions about past actions, creations, or history are informational queries
        retrospective_patterns = (
            r"\b(all\s+the|what|which|show|list|tell\s+me)\b.*\b(created|made|modified|deleted|edited|changed|did\s+you|have\s+you\s+done|files\s+created)\b",
            r"\b(what\s+did\s+you|did\s+you\s+create|did\s+you\s+make|did\s+you\s+delete)\b",
            r"\bwho\s+created\b",
            r"\bwhat\s+is\s+on\s+(my\s+)?desktop\b",
            r"\bwhat\s+files\b",
        )
        if any(re.search(pat, t_lower) for pat in retrospective_patterns):
            if not any(cmd in t_lower for cmd in ("and delete", "and remove", "and fix", "and create", "and write")):
                return False

        research_intent = self._detect_web_research_intent(task)
        if research_intent["needs_research"]:
            return True

        is_investigation = self._is_investigation_or_report_task(task)
        is_mutating = self._is_mutating_task(task)

        # Pure informational questions (unless they ask about codebase bugs, rendering, versions, or diagnostics)
        info_prefixes = ("what is", "what are", "who is", "who are", "why does", "why is", "how does", "tell me about", "are you ready", "are we ready")
        if any(t_lower.startswith(p) for p in info_prefixes) and not is_mutating:
            if not (is_investigation and any(c in t_lower for c in ("bug", "error", "crash", "fail", "render", "version", "windows", "mac", "code", "file", "repo", "build", "report", "issue", "broken", "different"))):
                return False

        return is_mutating or is_investigation

    def _format_session_context(self, max_turns: int = 4) -> str:
        """Format recent conversational history turns for LLM prompt context injection."""
        if not getattr(self, "session_history", None):
            return ""
        recent = self.session_history[-max_turns:]
        lines = ["### PREVIOUS CONVERSATION IN THIS SESSION:"]
        for i, turn in enumerate(recent, 1):
            u = turn.get("user_prompt") or (turn.get("content", "") if turn.get("role") == "user" else "")
            a = turn.get("assistant_response") or (turn.get("content", "") if turn.get("role") == "assistant" else "")
            tools = turn.get("tools_summary", "")
            lines.append(f"[Turn {i}]")
            if u:
                lines.append(f"User: {u}")
            if tools:
                lines.append(f"Actions Taken & Findings: {tools}")
            if a:
                # Strip any existing 'Julius:' or 'Assistant:' prefixes across all lines to prevent compounding echoes
                clean_a = re.sub(r'^\s*(?:Julius|Assistant):\s*', '', a.strip(), flags=re.MULTILINE)
                # Cut off at simulated subsequent turns if model rambled
                clean_a = re.split(r'(?:\r?\n)+(?:User|Human):\s*', clean_a)[0].strip()
                a_preview = clean_a if len(clean_a) <= 800 else clean_a[:800] + "..."
                if a_preview:
                    lines.append(f"Assistant: {a_preview}")
            lines.append("")
        lines.append("### CONVERSATION CONTINUITY & CONTEXT RULES:")
        lines.append("- Resolve all referential directives (e.g. 'the above things', 'save it', 'that', 'earlier') against the turns above.")
        return "\n".join(lines).strip()

    def compact_context(self) -> dict[str, Any]:
        """Compact session history and evidence buffers, returning before/after measured token stats."""
        from .agent_prompts import get_compact_system_prompt

        before_tokens = int(getattr(self, "context_tokens", 0) or 0)
        if getattr(self, "session_history", None):
            if len(self.session_history) > 2:
                older = self.session_history[:-2]
                digest_parts: list[str] = []
                for turn in older[-6:]:
                    u_txt = str(turn.get("user_prompt") or turn.get("content") or "").strip()
                    t_txt = str(turn.get("tools_summary") or "").strip()
                    if u_txt:
                        digest_parts.append(f"- User: {u_txt[:140]}")
                    if t_txt:
                        digest_parts.append(f"  Tools: {t_txt[:140]}")
                compacted_summary = {
                    "user_prompt": "[Compacted earlier session turns]",
                    "tools_summary": "",
                    "assistant_response": "\n".join(digest_parts)[:800] if digest_parts else "Earlier turns compacted.",
                }
                kept_turns = []
                for turn in self.session_history[-2:]:
                    kept_turns.append({
                        **turn,
                        "user_prompt": str(turn.get("user_prompt") or "")[:500],
                        "assistant_response": str(turn.get("assistant_response") or "")[:600],
                        "tools_summary": str(turn.get("tools_summary") or "")[:400],
                    })
                self.session_history = [compacted_summary, *kept_turns]
            else:
                self.session_history = [
                    {
                        **turn,
                        "user_prompt": str(turn.get("user_prompt") or "")[:500],
                        "assistant_response": str(turn.get("assistant_response") or "")[:600],
                        "tools_summary": str(turn.get("tools_summary") or "")[:400],
                    }
                    for turn in self.session_history
                ]

        if len(getattr(self, "_evidence_items", [])) > 8:
            self._evidence_items = [str(item)[:200] for item in self._evidence_items[-8:]]

        model_hint = str(getattr(self.router, "_active_model", None) or getattr(self.config, "provider", "") or "")
        sys_tok = estimate_text_tokens(get_compact_system_prompt(self.config.allowed_directory), model=model_hint)
        connector_tok = estimate_text_tokens(self._build_connector_context(""), model=model_hint)
        session_ctx_text = self._format_session_context()
        hist_tok = estimate_text_tokens(session_ctx_text, model=model_hint) if session_ctx_text else 0
        after_tokens = max(1, sys_tok + connector_tok + hist_tok)
        if before_tokens > 0 and after_tokens > before_tokens:
            after_tokens = max(1, sys_tok + connector_tok + min(hist_tok, before_tokens // 2))

        self.context_tokens = after_tokens
        self.usage_is_estimated = True
        self.last_prompt_metrics = {
            "system_prompt_tokens": sys_tok,
            "tools_tokens": connector_tok,
            "files_tokens": 0,
            "history_tokens": hist_tok,
            "active_prompt_tokens": after_tokens,
            "total_measured_tokens": after_tokens,
        }
        max_ctx = self._resolve_max_context_tokens()
        self.max_context_tokens = max_ctx
        return {
            "before_tokens": before_tokens,
            "after_tokens": after_tokens,
            "saved_tokens": max(0, before_tokens - after_tokens),
            "max_context_tokens": max_ctx,
            "turns_kept": len(self.session_history),
        }

    def _canonical_file_key(self, raw_path: str) -> str:
        """Resolve a path argument into a canonical key for file-read ledger tracking."""
        p = str(raw_path or "").strip()
        if not p:
            return ""
        try:
            ws = Path(self.config.allowed_directory).resolve()
            candidate = Path(os.path.expanduser(p))
            resolved = (candidate if candidate.is_absolute() else (ws / candidate)).resolve()
            try:
                return str(resolved.relative_to(ws)).replace("\\", "/")
            except ValueError:
                return str(resolved).replace("\\", "/")
        except Exception:
            return p.replace("\\", "/").lstrip("./")

    def _get_file_stat_sig(self, raw_path: str) -> tuple[int, int] | None:
        """Return (mtime_ns, size) for freshness validation of cached file reads."""
        try:
            ws = Path(self.config.allowed_directory).resolve()
            candidate = Path(os.path.expanduser(str(raw_path or "").strip()))
            resolved = (candidate if candidate.is_absolute() else (ws / candidate)).resolve()
            if resolved.is_file():
                st = resolved.stat()
                return (st.st_mtime_ns, st.st_size)
        except Exception:
            pass
        return None

    def _record_tool_evidence(self, step_num: int, action_name: str, action_args: dict, result: ActionResult) -> None:
        """Update the full-run file-read ledger and evidence items after tool execution."""
        if action_name == "read_file" and result.success and not action_args.get("pages"):
            raw_path = str(action_args.get("path", "")).strip()
            canon = self._canonical_file_key(raw_path)
            if canon:
                out = result.output or ""
                m = re.match(r"File:\s+.+?\s+\(lines\s+(\d+)-(\d+)\s+of\s+(\d+)\)", out)
                if m:
                    s_ln, e_ln, tot_ln = int(m.group(1)), int(m.group(2)), int(m.group(3))
                else:
                    s_ln = int(action_args.get("start_line") or 1)
                    e_ln = int(action_args.get("end_line") or max(1, len(out.splitlines()) - 1))
                    tot_ln = e_ln
                is_full = (s_ln <= 1 and e_ln >= tot_ln)
                entry = self._file_read_ledger.setdefault(canon, {
                    "path": canon,
                    "ranges": [],
                    "total_lines": tot_ln,
                    "full": False,
                    "step": step_num,
                    "output": out,
                    "stat": self._get_file_stat_sig(raw_path),
                })
                entry["total_lines"] = tot_ln
                entry["step"] = step_num
                entry["stat"] = self._get_file_stat_sig(raw_path)
                if (s_ln, e_ln) not in entry["ranges"]:
                    entry["ranges"].append((s_ln, e_ln))
                if is_full:
                    entry["full"] = True
                    entry["output"] = out
                else:
                    entry.setdefault("range_outputs", {})[(s_ln, e_ln)] = out
                preview = out if len(out) <= 1200 else (out[:900] + "\n...\n" + out[-250:])
                self._evidence_items.append(f"[Step {step_num}] read_file({canon} lines {s_ln}-{e_ln}/{tot_ln}):\n{preview}")
                return

        if action_name in ("write_file", "edit_file", "multi_edit", "delete_file", "remove_file") and result.success:
            raw_path = str(action_args.get("path", "")).strip()
            canon = self._canonical_file_key(raw_path)
            if canon:
                self._file_read_ledger.pop(canon, None)
        elif action_name == "run_bash":
            # Shell commands may modify workspace files on disk; clear cached file reads
            self._file_read_ledger.clear()

        if action_name not in ("done", "converse", "ask_human", "parse_error", "validation_error"):
            if action_name in ("web_search", "WebSearch", "verify_link", "VerifyLink", "github_inspect", "GitHubInspect", "fetch_url", "FetchUrl") and result.success:
                self._observed_url_registry.record_from_text(result.output or "", from_user=False)
                if isinstance(getattr(result, "data", None), dict):
                    for item in (result.data.get("results") or []):
                        if isinstance(item, dict) and item.get("url"):
                            self._observed_url_registry.record_url(str(item["url"]), from_user=False)
                    if result.data.get("url"):
                        self._observed_url_registry.record_url(str(result.data["url"]), from_user=False)
                    if result.data.get("finalUrl"):
                        self._observed_url_registry.record_url(str(result.data["finalUrl"]), from_user=False)
            arg_desc = action_args.get("path") or action_args.get("command") or action_args.get("pattern") or action_args.get("query") or action_args.get("url") or action_args.get("target") or ""
            status = "ok" if result.success else "FAILED"
            out = (result.output or "").strip()
            out_preview = out if len(out) <= 600 else (out[:420] + "\n...\n" + out[-150:])
            self._evidence_items.append(f"[Step {step_num}] {action_name}({arg_desc}) -> {status}:\n{out_preview}")

    def _check_read_file_cache(self, action_args: dict) -> str | None:
        """Return cached read_file output + notice if the requested file/range was already read unmodified."""
        if action_args.get("pages"):
            return None
        raw_path = str(action_args.get("path", "")).strip()
        canon = self._canonical_file_key(raw_path)
        entry = self._file_read_ledger.get(canon)
        if not entry:
            return None
        cur_stat = self._get_file_stat_sig(raw_path)
        if entry.get("stat") is not None and cur_stat != entry.get("stat"):
            self._file_read_ledger.pop(canon, None)
            return None

        req_start = int(action_args.get("start_line") or 1)
        req_end = action_args.get("end_line")
        tot_ln = int(entry.get("total_lines") or 0)
        eff_end = int(req_end) if req_end is not None else tot_ln

        if entry.get("full"):
            return (
                f"[NOTE: Already read in full at Step {entry['step']} ({canon}, {tot_ln} lines). "
                f"Do not re-read; inspect another file or conclude with 'done'.]\n"
                f"{entry['output']}"
            )
        for (rs, re_ln), cached_out in entry.get("range_outputs", {}).items():
            if req_start >= rs and eff_end <= re_ln:
                return (
                    f"[NOTE: Lines {rs}-{re_ln} of {canon} were already read at Step {entry['step']}. "
                    f"Move to the next file/range or conclude with 'done'.]\n"
                    f"{cached_out}"
                )
        return None

    def _format_read_ledger(self) -> str:
        """Render the full-run file read ledger so the model never forgets files read > 8 steps ago."""
        if not getattr(self, "_file_read_ledger", None):
            return ""
        lines = ["### FILES ALREADY READ IN FULL (DO NOT RE-READ):"]
        partial_lines = []
        for canon, entry in self._file_read_ledger.items():
            tot = entry.get("total_lines", "?")
            step_n = entry.get("step", "?")
            if entry.get("full"):
                lines.append(f"- {canon} (lines 1-{tot} of {tot} — COMPLETE at Step {step_n}, do NOT re-read)")
            else:
                rngs = ", ".join(f"{a}-{b}" for a, b in entry.get("ranges", []))
                partial_lines.append(f"- {canon} (ranges {rngs} of {tot} read at Step {step_n})")
        if len(lines) == 1 and not partial_lines:
            return ""
        if len(lines) == 1:
            lines = []
        if partial_lines:
            lines.append("### FILES PARTIALLY READ:")
            lines.extend(partial_lines)
        return "\n".join(lines).strip()

    def _format_evidence_ledger(self, max_chars: int = 6000) -> str:
        """Format a bounded, full-run evidence ledger across all tool calls."""
        items = getattr(self, "_evidence_items", None) or []
        if not items:
            # Fallback to _steps if _evidence_items was not populated (e.g. unit tests populating _steps directly)
            items = [
                f"[Step {s.step}] {s.action}({s.args.get('path') or s.args.get('command') or s.args.get('pattern') or ''}) -> {'ok' if s.success else 'FAILED'}:\n{(s.result or '')[:500]}"
                for s in getattr(self, "_steps", [])
                if s.action not in ("done", "converse", "ask_human", "parse_error", "validation_error")
            ]
        if not items:
            return "(No tool outputs recorded yet.)"
        collected: list[str] = []
        total = 0
        # Keep the earliest anchors + newest evidence within max_chars budget
        for item in reversed(items):
            cost = len(item) + 2
            if collected and total + cost > max_chars:
                break
            collected.append(item)
            total += cost
        collected.reverse()
        read_ledger = self._format_read_ledger()
        hdr = f"{read_ledger}\n\n" if read_ledger else ""
        omitted = len(items) - len(collected)
        omit_note = f"... [{omitted} earlier evidence item(s) omitted due to budget] ...\n\n" if omitted > 0 else ""
        return f"{hdr}### COLLECTED EVIDENCE LEDGER ({len(items)} total tool observations):\n{omit_note}" + "\n\n".join(collected)

    def _format_step_history(self, max_steps: int = 8) -> str:
        """Format completed steps in the current task for observation prompt injection."""
        if not getattr(self, "_steps", None):
            return ""
        lines = ["### ACTIONS COMPLETED SO FAR IN THIS TASK:"]
        older_count = len(self._steps) - max_steps
        if older_count > 0:
            lines.append(f"- [Steps 1..{older_count} recorded in FILES ALREADY READ & Evidence Ledger below]")
        for s in self._steps[-max_steps:]:
            args_str = ", ".join(f"{k}={v!r}" for k, v in (s.args or {}).items())
            if s.action in ("list_dir", "read_file"):
                args_str = s.args.get("path", "") if s.args else ""
            status = "ok" if s.success else "failed"
            lines.append(f"- Step {s.step}: {s.action}({args_str}) -> {status}")
            if s.thought:
                lines.append(f"  Thought: {s.thought}")
            if s.result:
                res_txt = str(s.result)
                res_preview = res_txt if len(res_txt) <= 800 else (res_txt[:550] + "\n... [truncated] ...\n" + res_txt[-200:])
                lines.append(f"  Result: {res_preview}")
        return "\n".join(lines).strip()

    def _load_session_history_from_storage(self) -> None:
        """Load session history from persistent storage if available."""
        from src.memory.storage import MemoryStorage
        try:
            storage = MemoryStorage(self.config.allowed_directory)
            raw_turns = storage.get_recent_turns(limit=20)
            if not raw_turns:
                return
            formatted_turns = []
            curr_user = ""
            for t in raw_turns:
                role = t.get("role", "")
                content = t.get("content", "")
                if role == "user":
                    curr_user = content
                elif role == "assistant":
                    formatted_turns.append({
                        "user_prompt": curr_user,
                        "assistant_response": content,
                        "tools_summary": "",
                        "stop_reason": "converse",
                    })
                    curr_user = ""
                elif "user_prompt" in t:
                    formatted_turns.append(t)
            if curr_user:
                formatted_turns.append({
                    "user_prompt": curr_user,
                    "assistant_response": "",
                    "tools_summary": "",
                    "stop_reason": "",
                })
            self.session_history = formatted_turns
        except Exception:
            pass

    async def close(self) -> None:
        """Close the agent's LLM client and stateful shell cleanly."""
        if getattr(self, "executor", None) and hasattr(self.executor, "close"):
            try:
                self.executor.close()
            except Exception:
                pass
        if self.client and hasattr(self.client, "close") and callable(self.client.close):
            res = self.client.close()
            if inspect.isawaitable(res):
                await res

    def _emit(self, event_type: str, **kwargs) -> None:
        """Emit a structured event to the GUI callback if set."""
        if self.on_event:
            try:
                self.on_event({"type": event_type, **kwargs})
            except Exception:
                pass  # Never let a UI callback crash the agent loop

    def _build_executed_tools_payload(self) -> list[dict]:
        """Build the tool execution summary list for terminal done/converse events."""
        return [
            {
                'tool_name': s.action,
                'summary': s.result[:100] if s.result else s.action,
                'duration_s': s.duration_ms / 1000.0,
                'success': s.success,
                'command': s.args.get('command') or s.action,
                'args': s.args,
                'output': s.result or '',
                'file_change': s.file_change,
            }
            for s in self._steps
            if s.action not in ('done', 'converse', 'ask_human', 'parse_error', 'validation_error')
        ]

    async def _force_final_synthesis(
        self,
        task: str,
        reason: str,
        sys_pr: str,
        use_system_prompt: bool,
    ) -> str:
        """Guarantee a real, grounded final answer using all collected step evidence."""
        evidence = self._format_evidence_ledger()
        synth_prompt = (
            f"### FINAL SYNTHESIS REQUIRED (NO MORE TOOL CALLS)\n"
            f"Reason tool loop ended: {reason}\n"
            f"Original User Task: {task}\n\n"
            f"{evidence}\n\n"
            f"INSTRUCTIONS:\n"
            f"1. Do NOT call any exploration or execution tools.\n"
            f"2. Synthesize a complete, concrete answer or diagnostic report directly from the evidence above.\n"
            f"3. Clearly note any remaining unverified items if the step limit was reached.\n"
            f"4. Respond with action 'done' (or 'converse') containing your full report."
        )
        extra_sys = {"system_prompt": sys_pr} if use_system_prompt else {}
        try:
            resp = await self.client.send_message(
                synth_prompt,
                timeout=self.config.response_timeout,
                retry_limit=2,
                **extra_sys,
            )
            synth_u = getattr(resp, "usage", None)
            if synth_u is not None:
                sp_tok = int(getattr(synth_u, "prompt_tokens", 0) or 0)
                sc_tok = int(getattr(synth_u, "completion_tokens", 0) or 0)
                if sp_tok > 0:
                    self.context_tokens = sp_tok
                if sc_tok > 0:
                    self.turn_output_tokens += sc_tok
                self.session_total_tokens += sp_tok + sc_tok
                self.usage_is_estimated = bool(getattr(synth_u, "is_estimated", False))
                self._emit(
                    "usage_update",
                    context_tokens=self.context_tokens,
                    max_context_tokens=self.max_context_tokens,
                    turn_output_tokens=self.turn_output_tokens,
                    session_total_tokens=self.session_total_tokens,
                    is_estimated=self.usage_is_estimated,
                )
            parsed = self._parse_action(resp)
            if isinstance(parsed, dict):
                args = parsed.get("args", {}) if isinstance(parsed.get("args"), dict) else {}
                msg = (args.get("summary") or args.get("message") or "").strip()
                if msg and not self._is_stalled_narration(msg):
                    return msg
            raw = re.sub(
                r"<(?:think|thought|reasoning)>.*?</(?:think|thought|reasoning)>",
                "",
                getattr(resp, "text", None) or getattr(resp, "raw_text", None) or "",
                flags=re.DOTALL,
            ).strip()
            if raw and not is_json_or_protocol(raw) and not self._is_stalled_narration(raw):
                return raw
        except Exception as exc:
            logger.warning("Final synthesis call failed: %s", exc)

        # Deterministic fallback built from real executed steps (never an empty stub)
        tool_lines = [
            f"- Step {s.step} `{s.action}` ({'ok' if s.success else 'failed'}): {(s.result or '').strip()[:250]}"
            for s in self._steps[-8:]
            if s.action not in ("done", "converse", "parse_error", "validation_error")
        ]
        return (
            f"Execution stopped ({reason}), but here is what was verified across {len(self._steps)} step(s):\n\n"
            + ("\n".join(tool_lines) if tool_lines else "No tool outputs were captured.")
        )

    def _build_connector_context(self, task: str) -> str:
        """Build progressive system context for linked connector tools and matching SKILL.md docs."""
        from src.agent_config import load_installed_connectors
        from src.skills.context_loader import ProgressiveSkillContextLoader

        installed = load_installed_connectors(enabled_only=True)
        if not installed:
            return ""

        sections: list[str] = []
        tool_summaries: list[str] = []
        for cid, rec in sorted(installed.items()):
            manifest = rec.get("manifest") or {}
            caps = manifest.get("capabilities") or {}
            for t in (caps.get("tools") or []):
                if isinstance(t, dict) and t.get("name"):
                    desc = str(t.get("description") or "")[:120]
                    tool_summaries.append(f"- `link.{cid}.{t['name']}`: {desc}")
            mcp_spec = caps.get("mcp")
            if isinstance(mcp_spec, dict) and mcp_spec.get("command"):
                tool_summaries.append(f"- `mcp.{cid}.<tool>`: {manifest.get('description', cid)[:120]}")

        if tool_summaries:
            sections.append(
                "### LINKED EXTERNAL CONNECTORS:\n"
                "You may call installed connector tools directly or use `tool_search` to load their JSON parameter schemas:\n"
                + "\n".join(tool_summaries)
            )

        loader = ProgressiveSkillContextLoader()
        skill_blocks = loader.load_matching_connector_skills(task, installed)
        if skill_blocks:
            sections.append(skill_blocks)

        return "\n\n".join(sections)

    # ── Main entry point ──────────────────────────────────────────

    async def run(self, task: str, max_steps: int | None = None, image_path: str | None = None) -> AgentResult:
        """
        Run the agent loop until the task is complete or limits are reached.

        Args:
            task: Natural language description of the task to accomplish.
            max_steps: Override the config max_steps.
            image_path: Optional path to an image file (e.g. camera live frame).

        Returns:
            AgentResult with full step history and summary.
        """
        # Finding #10: reject oversized task descriptions before any processing
        MAX_TASK_LENGTH = 50_000  # characters (~12,500 tokens)
        if len(task) > MAX_TASK_LENGTH:
            return AgentResult(
                success=False,
                summary=f"Task description too long ({len(task):,} chars, max {MAX_TASK_LENGTH:,}). Please shorten it.",
                steps=[],
                total_steps=0,
                elapsed_seconds=0.0,
                stop_reason='error',
            )

        self._is_running = True
        self._aborted = False
        self.turn_output_tokens = 0
        self.usage_is_estimated = False
        completed_steps_output_tokens = 0
        self._steps = []
        self._file_read_ledger = {}
        self._evidence_items = []
        self._observed_url_registry.clear()
        self._observed_url_registry.record_from_text(task, from_user=True)
        effective_max = max_steps if max_steps is not None else self.config.max_steps
        is_unlimited = (effective_max is None or effective_max <= 0)
        task_lower = task.lower()
        if any(term in task_lower for term in ("/goal", "take time", "complete the job", "no matter how much time", "how many times", "finish the job", "full working")):
            is_unlimited = True
        start_time = time.time()

        # Step 2: Normalize typos and clean whitespace before the agent loop
        task = lint_prompt(task)
        task_lower = task.lower()

        # Autonomous mode / accept mode authorization check
        # Hard Rule: NEVER grant host access from heuristic keywords in user conversation!
        # Host access is strictly scoped to explicit 'accept' mode or config.confirm_actions = False.
        if self.mode in ("accept", "bypass") or not getattr(self.config, 'confirm_actions', True):
            self._host_access_granted = True
        else:
            self._host_access_granted = False

        # Setup
        self._setup_safety()
        spinner = None
        stop_reason = 'error'
        summary = 'Agent execution interrupted.'

        try:
            # Stage 3: Startup resumption check
            resumption_context = await self._handle_startup_resumption(task)

            # Write-ahead claim for active execution turn (Crash Recovery)
            if self.task_id:
                claim_ts = time.time()
                self.working_state_mgr.claim_turn(self.task_id, timestamp=claim_ts)
                if self.current_working_state:
                    self.current_working_state.time_suspended = claim_ts

            await self._initialize_llm()
            self.max_context_tokens = self._resolve_max_context_tokens()

            if self.config.verbose:
                print(f'\n🤖 Julius starting...')
                print(f'   Provider: {self.client.provider_name}')
                print(f'   Task: {task}')
                print(f'   Max steps: {"Unlimited (until complete)" if is_unlimited else effective_max}')
                print(f'   Workspace: {self.config.allowed_directory}')
                print(f'   Confirm actions: {self.config.confirm_actions}')
                print()

            # Build the initial observation with dynamic workspace context & live runtime clock
            dir_listing = self.executor.list_directory('.').output
            workspace_ctx = build_workspace_context(self.config.allowed_directory)
            clock_ctx = get_live_clock_context()
            live_clock_section = (
                "### LIVE RUNTIME CLOCK & REAL-TIME RESEARCH POLICY\n"
                f"- Current Local Date & Time: {clock_ctx['formatted']} (Year: {clock_ctx['year']})\n"
                "- Automatic Search: When unsure or handling time-sensitive/post-training queries, call `web_search` BEFORE guessing.\n"
                "- Link & Repo Verification: Never invent URLs or repo details. Use `github_inspect` for GitHub targets, `verify_link` for external links, and cite only URLs observed in tool output."
            )
            # Use fast, high-performance compact system prompt for all providers
            from .agent_prompts import get_compact_system_prompt
            default_sys_pr = f"{get_compact_system_prompt(self.config.allowed_directory)}\n\n{live_clock_section}"
            connector_ctx = self._build_connector_context(task)
            if connector_ctx:
                default_sys_pr = f"{default_sys_pr}\n\n{connector_ctx}"
            custom_sys_pr = getattr(self, 'system_prompt', None)
            sys_pr = f"{custom_sys_pr}\n\n{live_clock_section}" if custom_sys_pr else default_sys_pr

            research_intent = self._detect_web_research_intent(task)
            research_hint = ""
            if research_intent["needs_research"]:
                cur_yr = datetime.now().year
                first_tool = research_intent["suggested_first_tool"]
                if first_tool == "github_inspect" and research_intent["github_targets"]:
                    research_hint = (
                        f"\n### LIVE RESEARCH HINT\n"
                        f"GitHub target detected ({research_intent['github_targets'][0]}). Start by calling `github_inspect` (or `web_search`) to retrieve verified live details.\n"
                    )
                elif first_tool in ("verify_link", "fetch_url") and research_intent["external_urls"]:
                    research_hint = (
                        f"\n### LIVE RESEARCH HINT\n"
                        f"External URL detected ({research_intent['external_urls'][0]}). Start with `{first_tool}` to verify live content before answering.\n"
                    )
                else:
                    research_hint = (
                        f"\n### LIVE RESEARCH HINT\n"
                        f"Live factual, temporal, or dispute-verification query detected. You MUST call `web_search` on Round 1 BEFORE answering — NEVER trust pre-training memory for current officeholders, election results, software versions, or recent events.\n"
                        f"- Expand any abbreviations/shorthand into clear full search terms and include `{cur_yr}` (e.g., `'cm of tn'` -> `query='current Chief Minister of Tamil Nadu {cur_yr}'`). If replying to a follow-up (`'tell the current'`, `'but X is the cm'`, `'check properly'`), resolve the topic from conversation history into an explicit `web_search` query.\n"
                        f"- If snippets are ambiguous or conflicting, immediately call `fetch_url` on the top authoritative result or run a second focused `web_search` before concluding.\n"
                    )

            pk = getattr(self.client, "provider_key", "")
            pn = getattr(self.client, "provider_name", "")
            pk_str = pk if isinstance(pk, str) else ""
            pn_str = pn if isinstance(pn, str) else ""
            is_aifree = "aifree" in pk_str.lower() or "aifree" in pn_str.lower()
            is_continuation = self._is_continuation_command(task) and bool(getattr(self, "session_history", None))
            is_device_clarification = bool(re.search(r"\b(my\s+(?:device|mac|machine|laptop)|this\s+(?:device|mac|model)|that\s+model)\b", task_lower))
            is_followup = (
                not is_continuation
                and (not research_intent["needs_research"] or is_device_clarification)
                and self._is_followup_query(task)
            )
            is_identity_query = not is_continuation and any(q in task_lower for q in ("who is julius", "who are you", "who are u", "what is your name", "tell me about yourself", "who are you man", "who r u"))
            is_conversational_turn = not is_continuation and not research_intent["needs_research"] and (is_identity_query or (
                len(task_lower.split()) <= 15
                and any(task_lower.startswith(g) for g in ("hello", "hi", "hey", "what are you", "roast", "tell me a", "tell a", "how are you", "good morning", "good evening", "thanks", "thank you", "distract", "joke", "poem", "sing"))
                and not any(k in task_lower for k in ("file", "code", "git", "test", "build", "run", "delete", "create", "install", "mkdir", "rm", "fix", "script", "dir", "directory", "grep", "search", "write", "edit", "commit", "push", "pull", "pr", "repo", "chmod", "sh", "bash"))
            ))

            use_system_prompt = (
                not (is_followup or is_identity_query or is_conversational_turn or is_aifree)
                and hasattr(self.client, "stream_with_resilience")
            )

            if is_continuation:
                prior_turn = self.session_history[-1] if self.session_history else {}
                prior_task = prior_turn.get("user_prompt", "")
                prior_stop = prior_turn.get("stop_reason", "")
                prior_tools = prior_turn.get("tools_summary", "")
                mode_banner = self._get_mode_banner()
                session_ctx = self._format_session_context()
                session_hdr = f"{session_ctx}\n\n" if session_ctx else ""

                sys_footer = "" if use_system_prompt else f"\n\n--- OPERATING SPECIFICATIONS & TOOL REFERENCE ---\n{sys_pr}"
                initial_prompt = (
                    f"{mode_banner}"
                    f"{session_hdr}"
                    f"### RESUMING IN-PROGRESS TASK EXECUTION:\n"
                    f"The user has commanded: **{task}**\n\n"
                    f"You are actively continuing the previous task:\n"
                    f"**Task**: {prior_task}\n"
                    f"**Previous Status**: {prior_stop}\n"
                    f"**Prior Actions / Findings**: {prior_tools or 'None'}\n\n"
                    f"CRITICAL CONTINUATION INSTRUCTIONS:\n"
                    f"1. You are actively continuing the unfinished work above. Do NOT stop with conversational explanations. Start executing immediately with tools.\n"
                    f"2. Do NOT loop repeatedly reading or listing files you already checked.\n"
                    f"3. Proceed directly to execute the remaining mutating tool actions (run_bash, write_file, edit_file) to complete the job.\n"
                    f"4. If working with AutoCAD on macOS: AutoCAD Mac does NOT support AppleScript 'do script'. Use native CLI tools (e.g. AcCoreConsole, node exam_runner.cjs) or write AutoLISP/SCR scripts directly.\n"
                    f"5. Verify the generated output and conclude with action 'done' explaining the verified result.\n\n"
                    f"Start executing the continuation now using tool actions.\n\n"
                    f"{build_initial_prompt(prior_task or task, self.config.allowed_directory, dir_listing)}{resumption_context}\n\n"
                    f"{workspace_ctx}{sys_footer}"
                )
            elif is_followup:
                session_ctx = self._format_session_context()
                initial_prompt = (
                    f"You are Julius, an expert engineer and systems copilot right here in the terminal.\n\n"
                    f"{session_ctx}\n\n"
                    f"### USER'S DIRECT FOLLOW-UP QUESTION:\n"
                    f"**{task}**\n\n"
                    f"CRITICAL INSTRUCTIONS FOR THIS FOLLOW-UP QUESTION:\n"
                    f"1. The user's question directly references the previous discussion, data, or tool results from the conversation above (such as network scan results, discovered IPs/devices, computer/hardware specifications, or prior outputs).\n"
                    f"2. DISAMBIGUATION OF 'MODEL' AND 'DEVICE': If the discussion above involved the user's host computer or hardware (Mac, MacBook, M4, macOS, RAM, device data, etc.), references to 'this model', 'my model', 'the model', 'it', or 'my device' refer strictly to the USER'S PHYSICAL HARDWARE DEVICE (e.g. MacBook Air M4), NOT you or the language model! When asked when it launched or what it is capable of, answer about their physical Mac hardware!\n"
                    f"3. If the user clarifies a question (e.g. 'I was asking about my device, not you'), immediately and directly ANSWER the clarified question about their physical device without deflecting.\n"
                    f"4. Ground your answer DIRECTLY on that conversation context. Do NOT run directory listings (`list_dir`), do NOT inspect `prd.json` or `progress.txt`, and do NOT wander into codebase inspection unless the user explicitly asks about workspace code.\n"
                    f"5. Explain clear, actionable options or answers directly to the user using the 'converse' action.\n\n"
                    f"```json\n"
                    f"{{\n"
                    f'  "thought": "Direct follow-up response based on the previous conversation and findings",\n'
                    f'  "action": "converse",\n'
                    f'  "args": {{\n'
                    f'    "message": "Your direct, helpful response based on the previous context"\n'
                    f'  }}\n'
                    f"}}\n"
                    f"```"
                )
            elif is_identity_query:
                initial_prompt = (
                    f"### CONVERSATIONAL IDENTITY QUESTION:\n"
                    f"**{task}**\n\n"
                    f"You are Julius. Answer warmly, directly, and authentically in the first person as Julius (a skilled, calm, charismatic human engineer and systems specialist in our digital workshop).\n"
                    f"CRITICAL RULES:\n"
                    f"- Do NOT read or recite README.md or say 'Based on the README.md in the Julius workspace'.\n"
                    f"- Do NOT describe yourself as a robotic AI assistant or software package.\n"
                    f"- Speak naturally with human warmth, confidence, and subtle wit.\n"
                    f"- Respond with action 'converse' and your personal introduction.\n\n"
                    f"```json\n"
                    f"{{\n"
                    f'  "thought": "Introducing myself warmly and authentically as Julius",\n'
                    f'  "action": "converse",\n'
                    f'  "args": {{\n'
                    f'    "message": "I\'m Julius. I\'m your technical partner and systems engineer right here in your terminal. I handle our code, debug issues, automate the system, and build whatever you want to create. What are we working on today?"\n'
                    f'  }}\n'
                    f"}}\n"
                    f"```"
                )
            elif is_conversational_turn:
                session_ctx = self._format_session_context() if getattr(self, "session_history", None) else ""
                session_hdr = f"{session_ctx}\n\n" if session_ctx else ""
                initial_prompt = (
                    f"You are Julius, an engineer and systems copilot right here in the terminal with warmth, subtle wit, and sharp engineering intuition.\n"
                    f"{session_hdr}"
                    f"### USER MESSAGE:\n"
                    f"**{task}**\n\n"
                    f"Respond directly, engagingly, and naturally to the user. "
                    f"Respond with action 'converse' and your message:\n\n"
                    f"```json\n"
                    f"{{\n"
                    f'  "thought": "Direct conversational response to user",\n'
                    f'  "action": "converse",\n'
                    f'  "args": {{\n'
                    f'    "message": "Your conversational response here"\n'
                    f'  }}\n'
                    f"}}\n"
                    f"```"
                )
            elif is_aifree:
                import platform as _plat
                host_os = {"Darwin": "macOS", "Windows": "Windows", "Linux": "Linux"}.get(_plat.system(), _plat.system())
                initial_prompt = (
                    f"You are Julius, an autonomous software engineering assistant on {host_os}.\n"
                    f"Working Directory: {self.config.allowed_directory}\n\n"
                    f"### CURRENT TASK TO EXECUTE:\n"
                    f"**{task}**\n\n"
                    f"Respond with ONLY a JSON block inside triple backticks:\n"
                    f"```json\n"
                    f"{{\n"
                    f'  "thought": "concise reasoning",\n'
                    f'  "action": "action_name",\n'
                    f'  "args": {{ ... }}\n'
                    f"}}\n"
                    f"```\n"
                    f"Core actions: converse (for chat/greetings/direct answers), run_bash (shell commands), read_file, write_file, edit_file, list_dir, done (finished)."
                )
            else:
                mode_banner = self._get_mode_banner()

                session_ctx = self._format_session_context() if getattr(self, "session_history", None) else ""
                session_hdr = f"{session_ctx}\n\n" if session_ctx else ""

                # Place user task prominently at the top so web LLMs execute immediately instead of acknowledging the manual
                sys_footer = "" if use_system_prompt else f"\n\n--- OPERATING SPECIFICATIONS & TOOL REFERENCE ---\n{sys_pr}"
                initial_prompt = (
                    f"{mode_banner}"
                    f"{session_hdr}"
                    f"{live_clock_section}\n"
                    f"{research_hint}\n"
                    f"### CURRENT TASK TO EXECUTE IMMEDIATELY:\n"
                    f"**{task}**\n\n"
                    f"You are Julius. Execute the task above directly using the appropriate tool action(s). "
                    f"Do NOT simply acknowledge or summarize the operating manual. Start working on the task now.\n\n"
                    f"{build_initial_prompt(task, self.config.allowed_directory, dir_listing)}{resumption_context}\n\n"
                    f"{workspace_ctx}{sys_footer}"
                )
            last_result = '(starting — no previous actions)'

            stop_reason = 'max_steps'
            summary = 'Agent reached maximum step limit.'

            # Start single line spinner for non-verbose CLI mode (disabled in GUI/TUI mode where on_event is active)
            spinner = Spinner("Julius working...") if (not self.config.verbose and not self.on_event) else None
            if spinner:
                spinner.start()

            step_num = 0
            _consecutive_failures = 0
            _MAX_CONSECUTIVE_FAILURES = 3
            _last_action_sig = None
            _duplicate_action_count = 0
            _MAX_DUPLICATE_ACTIONS = 4  # Terminate early if identical action repeats
            _warned_failed_steps: set[int] = set()
            _recent_action_history: list[str] = []
            _premature_done_count = 0
            _premature_converse_count = 0
            _continuation_nudge_count = 0
            _MAX_CONTINUATION_NUDGES = 3
            _inspection_steer_count = 0
            _cycle_steer_count = 0
            _last_failed_command = None
            _same_command_failure_count = 0
            _default_ceiling = max(30, int(os.getenv("JULIUS_HARD_STEP_CEILING", "100")))
            hard_ceiling = _default_ceiling if is_unlimited else (effective_max or 30)
            _rolling_messages: list[ChatMessage] = []
            try:
                _supports_messages_kw = "messages" in inspect.signature(self.client.send_message).parameters
            except Exception:
                _supports_messages_kw = False

            while True:
                step_num += 1
                if step_num > hard_ceiling:
                    summary = await self._force_final_synthesis(
                        task=task,
                        reason=f"Reached maximum turn limit ({hard_ceiling} steps)",
                        sys_pr=sys_pr,
                        use_system_prompt=use_system_prompt,
                    )
                    stop_reason = 'max_steps'
                    has_real_tools = any(
                        s.action not in ('done', 'converse', 'ask_human', 'parse_error', 'validation_error')
                        for s in self._steps
                    )
                    if has_real_tools or summary:
                        self._emit(
                            'done',
                            summary=summary,
                            tools=self._build_executed_tools_payload(),
                            duration_s=max(0.1, time.time() - start_time),
                        )
                    else:
                        self._emit('error', message=summary)
                    break

                if self._aborted:
                    stop_reason = 'abort'
                    summary = 'Agent was aborted by user.'
                    break

                if self.config.verbose:
                    print(f'\n{"─" * 50}')
                    print(f'📍 Step {step_num}{f"/{effective_max}" if not is_unlimited else ""}')
                self._emit('step_start', step=step_num, max_steps=(0 if is_unlimited else effective_max))

                # Build the prompt for this step
                if step_num == 1:
                    prompt = initial_prompt
                else:
                    if is_aifree:
                        prompt = (
                            f"## Observation (Step {step_num})\n"
                            f"### Task: {task}\n"
                            f"### Previous Action Result:\n"
                            f"{last_result[:800]}\n\n"
                            f"Respond with your next JSON block (converse, run_bash, read_file, edit_file, list_dir, done):"
                        )
                    else:
                        dir_listing = self.executor.list_directory('.').output
                        extra = build_workspace_context(self.config.allowed_directory)
                        if self.config.screenshot_mode:
                            extra += self._capture_observation_screenshot(step_num)

                        read_ledger_ctx = self._format_read_ledger()
                        if read_ledger_ctx:
                            extra = f"{extra}\n\n{read_ledger_ctx}" if extra else read_ledger_ctx

                        _res_limit = 12000 if last_result and ("Action 'read_file'" in last_result or "Action 'search_files'" in last_result) else 6000
                        bounded_last_result = (
                            last_result[:_res_limit - 1200] + f"\n... [truncated {len(last_result) - _res_limit} chars] ...\n" + last_result[-1000:]
                            if last_result and len(last_result) > _res_limit
                            else last_result
                        )
                        bounded_dir_listing = (
                            dir_listing[:2000] + "\n... [directory listing truncated] ..."
                            if dir_listing and len(dir_listing) > 2000
                            else dir_listing
                        )

                        prompt = build_step_prompt(
                            step=step_num,
                            max_steps=effective_max,
                            task=task,
                            cwd=self.config.allowed_directory,
                            last_result=bounded_last_result,
                            dir_listing=bounded_dir_listing,
                            extra_context=extra,
                            session_context=self._format_session_context(),
                            step_history=self._format_step_history(),
                        )

                    # Prepend active mode banner or consumed departure reminder for subsequent steps
                    subsequent_mode_banner = self._get_mode_banner()
                    if subsequent_mode_banner:
                        prompt = f"{subsequent_mode_banner}{prompt}"

                self._emit('stream_clear')
                stream_buffer = ""
                is_json_action_stream = False
                streamed_message_pos = 0
                last_emitted_thought = ""
                thought_buffer = ""

                def _flush_thought() -> None:
                    nonlocal thought_buffer, last_emitted_thought
                    if not thought_buffer:
                        return
                    clean_th = re.sub(r'</?(?:think|thought|reasoning)>', '', thought_buffer)
                    clean_th = re.sub(r'```(?:json)?', '', clean_th).strip('`{}[] ').strip()
                    if clean_th and clean_th != last_emitted_thought and clean_th.lower() not in ('json', '```', '```json'):
                        last_emitted_thought = clean_th
                        self._emit('thought', text=clean_th)

                def _on_thought(th_text: str) -> None:
                    nonlocal thought_buffer
                    if not th_text:
                        return
                    clean_th = re.sub(r'</?(?:think|thought|reasoning)>', '', th_text)
                    if clean_th:
                        thought_buffer += clean_th

                def _on_chunk(text: str) -> None:
                    nonlocal stream_buffer, is_json_action_stream, streamed_message_pos, last_emitted_thought, thought_buffer
                    stream_buffer += text

                    # 1. Inspect thinking content if embedded in stream (<think>...</think>)
                    if "<think>" in stream_buffer:
                        if "</think>" not in stream_buffer:
                            # Currently inside a thinking tag - silently buffer reasoning without micro-token UI jitter
                            th_part = stream_buffer.split("<think>", 1)[1]
                            clean_th = re.sub(r'</?think>', '', th_part)
                            thought_buffer = clean_th
                            return
                        else:
                            # Thinking tag has completed - extract thought and flush cleanly & statically
                            all_th = re.findall(r'<think>(.*?)</think>', stream_buffer, flags=re.DOTALL)
                            if all_th:
                                thought_buffer = all_th[-1]
                            _flush_thought()
                    else:
                        # Output outside of thinking tags has started - flush any buffered thought instantly
                        if thought_buffer and not last_emitted_thought:
                            _flush_thought()

                    # 2. Extract content outside of all thinking tags
                    non_think = re.sub(r'<think>.*?</think>', '', stream_buffer, flags=re.DOTALL)
                    if "<think>" in non_think:
                        non_think = non_think.split("<think>", 1)[0]
                    trimmed_non_think = non_think.strip()

                    # 3. Check for JSON action protocol
                    if (
                        is_json_action_stream
                        or trimmed_non_think.startswith(('```', '{', 'json'))
                        or is_json_or_protocol(trimmed_non_think)
                        or is_json_or_protocol(non_think)
                        or "{" in non_think
                    ):
                        if not is_json_action_stream and streamed_message_pos > 0:
                            # Pre-action stream detected; clear so preliminary half-sentences do not dangle
                            self._emit('stream_clear')
                            streamed_message_pos = 0
                        is_json_action_stream = True

                        # Extract thought from JSON if present
                        m_th = re.search(r'"thought"\s*:\s*"((?:[^"\\]|\\.)*)', non_think)
                        if m_th:
                            raw_th = m_th.group(1).replace('\\"', '"').replace('\\n', ' ').strip()
                            clean_th = re.sub(r'```(?:json)?', '', raw_th).strip('`{}[] ').strip()
                            if clean_th and clean_th != last_emitted_thought and clean_th.lower() not in ('json', '```', '```json'):
                                last_emitted_thought = clean_th
                                self._emit('thought', text=clean_th)

                        # Extract message/summary for direct conversational responses
                        m_msg = re.search(r'"(?:message|summary)"\s*:\s*"((?:[^"\\]|\\.)*)', non_think)
                        if m_msg:
                            content = m_msg.group(1).replace('\\"', '"').replace('\\n', '\n')
                            clean_content = re.sub(r'</?(?:think|thought|reasoning)>', '', content)
                            if len(clean_content) > streamed_message_pos:
                                delta = clean_content[streamed_message_pos:]
                                streamed_message_pos = len(clean_content)
                                if delta and not re.fullmatch(r'(?:\\[nrt]|[\s])+', delta):
                                    self._emit('stream', text=delta.replace('\\n', '\n'))
                        return

                    # 4. Direct conversational stream (non-JSON)
                    if not trimmed_non_think.startswith(('```', '{', 'json')):
                        if len(non_think) > streamed_message_pos:
                            delta = non_think[streamed_message_pos:]
                            streamed_message_pos = len(non_think)
                            clean_delta = re.sub(r'</?(?:think|thought|reasoning)>', '', delta)
                            if clean_delta and not is_json_or_protocol(clean_delta) and not re.fullmatch(r'(?:\\[nrt]|[\s])+', clean_delta):
                                self._emit('stream', text=clean_delta.replace('\\n', '\n'))

                current_step_output_tokens = 0
                step_usage_is_estimated = False
                step_cache_read_tokens = 0
                step_cache_creation_tokens = 0
                step_cost_usd = 0.0

                def _on_usage(u: Any) -> None:
                    nonlocal current_step_output_tokens, step_usage_is_estimated, step_cache_read_tokens, step_cache_creation_tokens, step_cost_usd
                    p_tok = getattr(u, "prompt_tokens", 0)
                    c_tok = getattr(u, "completion_tokens", 0)
                    is_est = bool(getattr(u, "is_estimated", False))
                    c_read = int(getattr(u, "cache_read_tokens", 0) or 0)
                    c_create = int(getattr(u, "cache_creation_tokens", 0) or 0)
                    u_cost = float(getattr(u, "cost_usd", 0.0) or 0.0)
                    if isinstance(p_tok, int) and p_tok > 0:
                        self.context_tokens = p_tok
                    if isinstance(c_tok, int) and c_tok > 0:
                        # Output token telemetry per streaming step is cumulative for that step
                        current_step_output_tokens = max(current_step_output_tokens, c_tok)
                    step_usage_is_estimated = is_est
                    self.usage_is_estimated = is_est
                    step_cache_read_tokens = max(step_cache_read_tokens, c_read)
                    step_cache_creation_tokens = max(step_cache_creation_tokens, c_create)
                    if u_cost > 0:
                        step_cost_usd = max(step_cost_usd, u_cost)
                    self.turn_output_tokens = completed_steps_output_tokens + current_step_output_tokens
                    self._emit(
                        'usage_update',
                        context_tokens=self.context_tokens,
                        max_context_tokens=self.max_context_tokens,
                        turn_output_tokens=self.turn_output_tokens,
                        session_total_tokens=self.session_total_tokens + self.turn_output_tokens,
                        is_estimated=step_usage_is_estimated,
                        cache_read_tokens=step_cache_read_tokens,
                        cache_creation_tokens=step_cache_creation_tokens,
                    )

                step_start = time.time()
                extra_sys: dict[str, Any] = {"system_prompt": sys_pr} if use_system_prompt else {}
                if _supports_messages_kw and not is_aifree:
                    img_meta = {"image_path": str(image_path)} if (step_num == 1 and image_path) else {}
                    if step_num == 1 or not _rolling_messages:
                        _rolling_messages = [ChatMessage(role="user", content=prompt, metadata=img_meta)]
                    else:
                        if _rolling_messages[-1].role == "user":
                            _rolling_messages[-1] = ChatMessage(role="user", content=prompt)
                        else:
                            _rolling_messages.append(ChatMessage(role="user", content=prompt))
                    # Middle-turn compaction if measured context exceeds 65% of max_context_tokens
                    est_tokens = estimate_messages_tokens(_rolling_messages)
                    if est_tokens > int(self.max_context_tokens * 0.65) and len(_rolling_messages) >= 7:
                        tail = _rolling_messages[-4:]
                        if tail and tail[0].role != "assistant":
                            tail = _rolling_messages[-3:]
                        if tail and tail[0].role == "assistant":
                            _rolling_messages = [
                                _rolling_messages[0],
                                ChatMessage(role="assistant", content="[Earlier exploration steps compacted into evidence ledger.]"),
                                ChatMessage(role="user", content=self._format_evidence_ledger(max_chars=5000)),
                                *tail,
                            ]
                    extra_sys["messages"] = list(_rolling_messages)

                self.last_prompt_metrics = self._measure_prompt_components(
                    sys_pr=sys_pr,
                    connector_ctx=connector_ctx,
                    workspace_ctx=workspace_ctx,
                    dir_listing=dir_listing,
                    prompt=prompt,
                    use_system_prompt=use_system_prompt,
                    step_num=step_num,
                )

                if step_num == 1 and image_path:
                    response = await self.client.send_message_with_image(
                        prompt,
                        image_path,
                        timeout=self.config.response_timeout,
                        on_chunk=_on_chunk,
                        on_thought=_on_thought,
                        on_usage=_on_usage,
                        **({"system_prompt": sys_pr} if use_system_prompt else {}),
                    )
                else:
                    response = await self.client.send_message(
                        prompt,
                        timeout=self.config.response_timeout,
                        retry_limit=self.config.retry_limit,
                        retry_backoff=self.config.retry_backoff_base,
                        on_chunk=_on_chunk,
                        on_thought=_on_thought,
                        on_usage=_on_usage,
                        **extra_sys,
                    )

                _flush_thought()
                self._emit('stream_end')

                auto_rec = getattr(self.client, "attempt_auto_recovery", None)
                if getattr(response, "error", None) and callable(auto_rec):
                    try:
                        rec_res = auto_rec(prompt, on_chunk=_on_chunk, on_thought=_on_thought, timeout=90.0)
                        if inspect.isawaitable(rec_res):
                            recovered = await rec_res
                            if recovered and getattr(recovered, "success", False):
                                response = recovered
                    except Exception as _rec_err:
                        logger.warning("Auto-recovery call failed: %s", _rec_err)

                u = getattr(response, "usage", None)
                p_tok = getattr(u, "prompt_tokens", 0) if u else 0
                c_tok = getattr(u, "completion_tokens", 0) if u else 0
                if isinstance(p_tok, int) and p_tok > 0:
                    self.context_tokens = p_tok
                    final_step_output = max(
                        current_step_output_tokens,
                        int(c_tok) if isinstance(c_tok, int) and c_tok > 0 else 0,
                    )
                    step_usage_is_estimated = bool(getattr(u, "is_estimated", False))
                    step_cache_read_tokens = max(step_cache_read_tokens, int(getattr(u, "cache_read_tokens", 0) or 0))
                    step_cache_creation_tokens = max(step_cache_creation_tokens, int(getattr(u, "cache_creation_tokens", 0) or 0))
                    u_cost = float(getattr(u, "cost_usd", 0.0) or 0.0)
                    if u_cost > 0:
                        step_cost_usd = u_cost
                else:
                    est_in = int(self.last_prompt_metrics.get("total_measured_tokens", 0) or 0)
                    if est_in <= 0:
                        est_in = max(1, estimate_text_tokens(prompt if isinstance(prompt, str) else ""))
                    _raw_part = getattr(response, "raw_text", None) or getattr(response, "text", None) or ""
                    _reasoning_part = getattr(response, "reasoning", None) or ""
                    raw_out = (
                        (_raw_part if isinstance(_raw_part, str) else "")
                        + (_reasoning_part if isinstance(_reasoning_part, str) else "")
                    )
                    est_out = max(1, estimate_text_tokens(raw_out)) if raw_out else current_step_output_tokens
                    self.context_tokens = est_in
                    final_step_output = max(current_step_output_tokens, est_out)
                    step_usage_is_estimated = True

                completed_steps_output_tokens += final_step_output
                self.turn_output_tokens = completed_steps_output_tokens
                self.usage_is_estimated = step_usage_is_estimated
                step_prompt_for_session = self.context_tokens
                self.session_total_tokens += step_prompt_for_session + final_step_output

                prov_label = str(getattr(response, "provider", None) or getattr(self.client, "provider_name", None) or getattr(self.config, "provider", "unknown") or "unknown")
                model_label = str(getattr(self.client, "active_model", None) or getattr(self.client, "_active_model", None) or getattr(self.config, "provider", "default") or "default")
                if step_cost_usd == 0.0 and hasattr(self.router, "pricing"):
                    try:
                        step_cost_usd = self.router.pricing.compute_cost(
                            prov_label, model_label, step_prompt_for_session, final_step_output
                        )
                    except Exception:
                        pass
                self.session_cost_usd += step_cost_usd
                try:
                    self.cost_tracker.record_usage(
                        provider=prov_label,
                        model=model_label,
                        prompt_tokens=step_prompt_for_session,
                        completion_tokens=final_step_output,
                        cost_usd=step_cost_usd,
                    )
                except AgentBudgetError:
                    raise
                except Exception as _cost_err:
                    logger.debug("Cost tracker record skipped: %s", _cost_err)

                self._emit(
                    "usage_update",
                    context_tokens=self.context_tokens,
                    max_context_tokens=self.max_context_tokens,
                    turn_output_tokens=self.turn_output_tokens,
                    session_total_tokens=self.session_total_tokens,
                    is_estimated=self.usage_is_estimated,
                    cache_read_tokens=step_cache_read_tokens,
                    cache_creation_tokens=step_cache_creation_tokens,
                )

                if response.error:
                    if spinner:
                        spinner.stop()
                    if self.config.verbose:
                        print(f'   ❌ LLM Error: {response.error}')
                    else:
                        render_error(f'LLM communication failed: {response.error}')
                    self._emit('error', message=f'LLM Error: {response.error}')
                    stop_reason = 'error'
                    summary = f'LLM communication failed: {response.error}'
                    break

                if _supports_messages_kw and not is_aifree:
                    raw_ast = (getattr(response, "raw_text", None) or getattr(response, "text", None) or "").strip()
                    _rolling_messages.append(ChatMessage(role="assistant", content=raw_ast or "(empty response)"))

                action_data = self._parse_action(response)

                if action_data is None:
                    # Autonomous Auto-Healing Layer 1:
                    # Check ONLY explicit output text (never raw internal reasoning) for a conversational answer
                    raw_candidate = (
                        (response.text or "")
                        or (response.raw_text or "")
                    ).strip()

                    # Strip any outer thinking tags and residual markers
                    clean_candidate = re.sub(r'<think>.*?</think>', '', raw_candidate, flags=re.DOTALL)
                    clean_candidate = re.sub(r'<thought>.*?</thought>', '', clean_candidate, flags=re.DOTALL)
                    clean_candidate = re.sub(r'<reasoning>.*?</reasoning>', '', clean_candidate, flags=re.DOTALL)
                    clean_candidate = re.sub(r'</?(?:think|thought|reasoning)>', '', clean_candidate).strip()
                    # Strip any repetitive degenerate self-dialogue prefixes like "Julius:\nJulius:\n"
                    clean_candidate = re.sub(r'^(?:Julius:\s*)+', '', clean_candidate, flags=re.MULTILINE).strip()

                    # Guard against treating raw JSON protocol strings or code as conversational messages
                    is_proto = (
                        is_json_or_protocol(clean_candidate)
                        or clean_candidate.startswith(('{', '[', 'json{', '```json'))
                        or '"actions":' in clean_candidate
                        or '"action":' in clean_candidate
                    )

                    is_narration = self._is_stalled_narration(clean_candidate) if clean_candidate else False

                    if clean_candidate and len(clean_candidate) > 5 and not is_proto and not is_narration:
                        # Auto-heal: convert direct conversational text to valid converse action
                        action_data = {
                            "thought": "Direct conversational response from model",
                            "action": "converse",
                            "args": {"message": clean_candidate},
                        }
                    elif is_proto:
                        # Attempt secondary recovery of action data from JSON fragment
                        recovered = None
                        try:
                            recovered = extract_json_block(clean_candidate)
                            if recovered and isinstance(recovered, dict):
                                recovered = _clean_payload(recovered)
                        except Exception:
                            pass
                        if recovered and isinstance(recovered, dict) and ('action' in recovered or 'actions' in recovered):
                            action_data = recovered

                    if action_data is None:
                        _consecutive_failures += 1
                        if self.config.verbose:
                            print(f'   ⚠️  Could not parse JSON action from response. ({_consecutive_failures}/{_MAX_CONSECUTIVE_FAILURES})')
                            print(f'   Raw response preview: {(response.raw_text or "")[:300]}')
                        self._emit('stream_clear')
                        if is_narration and clean_candidate:
                            self._emit('thought', text=clean_candidate)
                        elif getattr(response, "reasoning", ""):
                            clean_r = re.sub(r'</?(?:think|thought|reasoning)>', '', str(response.reasoning)).strip()
                            if clean_r:
                                self._emit('thought', text=clean_r[:500])

                        if _consecutive_failures >= _MAX_CONSECUTIVE_FAILURES:
                            # Never crash, never leak raw JSON or internal reasoning!
                            has_real_tools = any(
                                s.action not in ('done', 'converse', 'ask_human', 'parse_error', 'validation_error')
                                for s in self._steps
                            )
                            if has_real_tools:
                                summary = await self._force_final_synthesis(
                                    task=task,
                                    reason=f"Repeated unparseable LLM responses ({_MAX_CONSECUTIVE_FAILURES} consecutive failures)",
                                    sys_pr=sys_pr,
                                    use_system_prompt=use_system_prompt,
                                )
                                stop_reason = 'done'
                                self._emit(
                                    'done',
                                    summary=summary,
                                    tools=self._build_executed_tools_payload(),
                                    duration_s=max(0.1, time.time() - step_start),
                                )
                            else:
                                fallback_msg = (
                                    "I have completed analyzing your workspace. Please let me know how you would like me to proceed."
                                    if is_proto or is_narration or not clean_candidate
                                    else clean_candidate
                                )
                                summary = fallback_msg
                                stop_reason = 'converse'
                                self._emit('converse', message=summary, duration_s=max(0.1, time.time() - step_start))
                            break
                        if is_narration:
                            last_result = (
                                'ERROR: You wrote planning/narration text without executing a tool call. '
                                'Do NOT narrate next steps in plain text. Respond with ONLY a valid JSON action block '
                                '(e.g. {"thought": "...", "action": "search_files", "args": {"pattern": "...", "path": "src"}}) to execute the next step NOW.'
                            )
                        elif not clean_candidate:
                            last_result = (
                                'ERROR: Your response only contained internal thinking without an action or output JSON block. '
                                'Respond with ONLY a valid JSON action block (e.g. {"thought": "...", "action": "run_bash", "args": {"command": "..."}}).'
                            )
                        else:
                            last_result = 'ERROR: Your response did not contain valid JSON. Please respond with ONLY a JSON action block (e.g. {"thought": "...", "action": "run_bash", "args": {"command": "..."}}).'
                        self._steps.append(StepRecord(
                            step=step_num,
                            thought='(unparseable)' if not is_narration else clean_candidate[:200],
                            action='parse_error',
                            args={},
                            result=last_result,
                            success=False,
                            duration_ms=int((time.time() - step_start) * 1000),
                        ))
                        continue

                # Successful parse resets parse consecutive failures counter
                _consecutive_failures = 0

                is_valid, validation_error = validate_action(action_data)
                if not is_valid and 'Terminal actions' in validation_error:
                    # Auto-heal:
                    # 1. If non-terminal actions exist, filter out terminal actions and execute tools first.
                    # 2. If all actions in the batch are terminal actions (e.g. converse + done), select primary (converse > ask_human > done).
                    batch_key = next((k for k in ('actions', 'batch', 'steps') if isinstance(action_data.get(k), list)), None) if isinstance(action_data, dict) else None
                    if batch_key:
                        actions_list = action_data[batch_key]
                        non_term = [a for a in actions_list if a.get('action') not in ('done', 'converse', 'ask_human')]
                        if non_term:
                            action_data[batch_key] = non_term
                            is_valid, validation_error = validate_action(action_data)
                        else:
                            conv = [a for a in actions_list if a.get('action') == 'converse']
                            ask = [a for a in actions_list if a.get('action') == 'ask_human']
                            done = [a for a in actions_list if a.get('action') == 'done']
                            chosen = conv or ask or done
                            if chosen:
                                action_data[batch_key] = [chosen[0]]
                                is_valid, validation_error = validate_action(action_data)
                    elif isinstance(action_data, list):
                        non_term = [a for a in action_data if a.get('action') not in ('done', 'converse', 'ask_human')]
                        if non_term:
                            action_data = non_term
                            is_valid, validation_error = validate_action(action_data)
                        else:
                            conv = [a for a in action_data if a.get('action') == 'converse']
                            ask = [a for a in action_data if a.get('action') == 'ask_human']
                            done = [a for a in action_data if a.get('action') == 'done']
                            chosen = conv or ask or done
                            if chosen:
                                action_data = [chosen[0]]
                                is_valid, validation_error = validate_action(action_data)

                if not is_valid:
                    # Auto-heal action_data via _clean_payload
                    if isinstance(action_data, dict):
                        _clean_payload(action_data)
                        is_valid, validation_error = validate_action(action_data)

                if not is_valid:
                    # Autonomous Auto-Healing Layer 2:
                    # Extract substantive message ONLY if it was genuinely intended as conversational text
                    extracted_text = ""
                    if isinstance(action_data, dict):
                        args = action_data.get('args', {})
                        if isinstance(args, dict):
                            extracted_text = args.get('message') or args.get('summary') or args.get('answer') or args.get('text') or args.get('response') or ""
                        if not extracted_text:
                            th = (action_data.get('thought') or '').strip()
                            if th and not any(kw in th.lower() for kw in ('running', 'executing', 'deleting', 'finding', 'bash', 'run_bash')):
                                extracted_text = th

                    clean_extracted = str(extracted_text).strip()
                    is_extracted_proto = (
                        is_json_or_protocol(clean_extracted)
                        or clean_extracted.startswith(('{', '[', 'json'))
                        or '"actions":' in clean_extracted
                        or '"action":' in clean_extracted
                    )

                    if clean_extracted and len(clean_extracted) > 10 and not is_extracted_proto:
                        action_data = {
                            "thought": action_data.get('thought', 'Auto-healed response') if isinstance(action_data, dict) else 'Auto-healed response',
                            "action": "converse",
                            "args": {"message": clean_extracted},
                        }
                        is_valid = True
                    else:
                        _consecutive_failures += 1
                        if self.config.verbose:
                            print(f'   ⚠️  Schema validation failed: {validation_error} ({_consecutive_failures}/{_MAX_CONSECUTIVE_FAILURES})')
                        if _consecutive_failures >= _MAX_CONSECUTIVE_FAILURES:
                            has_real_tools = any(
                                s.action not in ('done', 'converse', 'ask_human', 'parse_error', 'validation_error')
                                for s in self._steps
                            )
                            if has_real_tools:
                                summary = await self._force_final_synthesis(
                                    task=task,
                                    reason=f"Repeated schema validation errors ({_MAX_CONSECUTIVE_FAILURES} consecutive failures)",
                                    sys_pr=sys_pr,
                                    use_system_prompt=use_system_prompt,
                                )
                                stop_reason = 'done'
                                self._emit(
                                    'done',
                                    summary=summary,
                                    tools=self._build_executed_tools_payload(),
                                    duration_s=max(0.1, time.time() - step_start),
                                )
                            else:
                                summary = "I inspected the workspace and completed what could be verified. Please let me know how you'd like to proceed."
                                stop_reason = 'converse'
                                self._emit('converse', message=summary, duration_s=max(0.1, time.time() - step_start))
                            break
                        last_result = f'ERROR: Your response had a structural issue: {validation_error}. Please fix and respond again with a valid JSON action.'
                        self._steps.append(StepRecord(
                            step=step_num,
                            thought=action_data.get('thought', '(schema validation failed)') if isinstance(action_data, dict) else '(schema validation failed)',
                            action='validation_error',
                            args=action_data if isinstance(action_data, dict) else {},
                            result=last_result,
                            success=False,
                            duration_ms=int((time.time() - step_start) * 1000),
                        ))
                        continue

                # Action is valid, reset consecutive failures counter
                _consecutive_failures = 0

                try:
                    actions, mode = normalize_actions(action_data)
                except ValueError as norm_err:
                    last_result = f"ERROR: Action normalization error: {norm_err}"
                    self._steps.append(StepRecord(
                        step=step_num,
                        thought=action_data.get('thought', '(normalization error)'),
                        action='batch_error',
                        args=action_data,
                        result=last_result,
                        success=False,
                        duration_ms=int((time.time() - step_start) * 1000),
                    ))
                    continue

                # Bug #7 fix: Recover embedded tool JSON inside a 'converse' message BEFORE guards & execution
                if len(actions) == 1 and actions[0]['action'] == 'converse':
                    _conv_msg = (actions[0].get('args', {}).get('message', '') or '').strip()
                    if (
                        is_json_or_protocol(_conv_msg)
                        or _conv_msg.startswith(('{', '[', '```json', '```'))
                        or '"action":' in _conv_msg
                        or '"run_bash":' in _conv_msg
                    ):
                        try:
                            recovered_action = self._parse_action(
                                type('Recovered', (), {'raw_text': _conv_msg, 'text': _conv_msg, 'parsed_json': None, 'reasoning': ''})()
                            )
                            if recovered_action and isinstance(recovered_action, dict) and ('action' in recovered_action or 'actions' in recovered_action):
                                _rec_valid, _ = validate_action(recovered_action)
                                if _rec_valid:
                                    rec_actions, rec_mode = normalize_actions(recovered_action)
                                    if rec_actions and rec_actions[0]['action'] not in ('converse', 'done'):
                                        actions = rec_actions
                                        mode = rec_mode
                                        action_data = recovered_action
                        except Exception:
                            pass

                thought = (action_data.get('thought') or '').strip()
                if thought and thought.lower() not in ('executing action', '(no thought)', 'none'):
                    self._emit('thought', text=thought)

                _consecutive_failures = 0

                action_sig = json.dumps([(a['action'], a.get('args', {})) for a in actions], sort_keys=True)
                if action_sig == _last_action_sig:
                    _duplicate_action_count += 1
                    if _duplicate_action_count >= _MAX_DUPLICATE_ACTIONS:
                        summary = await self._force_final_synthesis(
                            task=task,
                            reason=f"Identical action repeated {_MAX_DUPLICATE_ACTIONS} times in a row",
                            sys_pr=sys_pr,
                            use_system_prompt=use_system_prompt,
                        )
                        stop_reason = 'done'
                        self._emit(
                            'done',
                            summary=summary,
                            tools=self._build_executed_tools_payload(),
                            duration_s=max(0.1, time.time() - step_start),
                        )
                        break
                else:
                    _last_action_sig = action_sig
                    _duplicate_action_count = 1

                # Cycle and repeated inspection steering (steer twice, synthesize on 3rd trigger — never silent break)
                _recent_action_history.append(action_sig)
                if len(_recent_action_history) > 24:
                    _recent_action_history = _recent_action_history[-24:]

                recent_occurrences = _recent_action_history.count(action_sig)
                if recent_occurrences >= 4 and all(a['action'] in READ_ONLY_ACTIONS for a in actions):
                    _inspection_steer_count += 1
                    if _inspection_steer_count <= 2:
                        if self._is_mutating_task(task):
                            last_result = (
                                "⚠️ REPEATED READ-ONLY INSPECTION DETECTED: You have already inspected the files/directories multiple times. "
                                "Do NOT keep reading or inspecting without taking action! The user asked you to COMPLETE the job. "
                                "Proceed immediately to execute the task using tool actions (run_bash, write_file, edit_file) to build or complete the work now."
                            )
                        else:
                            last_result = (
                                "⚠️ REPEATED READ-ONLY INSPECTION DETECTED: You already read this exact file/range or ran this exact inspection. "
                                "Either inspect a DIFFERENT file you haven't read yet, or synthesize your full report now using action 'done'."
                            )
                        self._emit('status', message='Steering agent from repeated inspection.')
                        continue
                    else:
                        summary = await self._force_final_synthesis(
                            task=task,
                            reason="Repeated read-only inspection limit reached after steering",
                            sys_pr=sys_pr,
                            use_system_prompt=use_system_prompt,
                        )
                        stop_reason = 'done'
                        self._emit(
                            'done',
                            summary=summary,
                            tools=self._build_executed_tools_payload(),
                            duration_s=max(0.1, time.time() - step_start),
                        )
                        break

                cycle_detected = False
                for period in (2, 3, 4):
                    if len(_recent_action_history) >= period * 2:
                        last_p = _recent_action_history[-period:]
                        prior_p = _recent_action_history[-2 * period : -period]
                        if last_p == prior_p and all('list_dir' in s or 'read_file' in s for s in last_p):
                            cycle_detected = True
                            break
                if cycle_detected and step_num > 8:
                    _cycle_steer_count += 1
                    if _cycle_steer_count <= 2:
                        if self._is_mutating_task(task):
                            last_result = (
                                "⚠️ INSPECTION CYCLE DETECTED: You are looping through directory and file inspections. "
                                "Stop inspecting and complete the user's task now! Use mutating tools (run_bash, write_file, edit_file) to execute and deliver the finished product."
                            )
                        else:
                            last_result = (
                                "⚠️ INSPECTION CYCLE DETECTED: You are repeating the same directory/file inspection cycle. "
                                "Either inspect a DIFFERENT unexamined file, or synthesize your full diagnostic report now using action 'done'."
                            )
                        self._emit('status', message='Steering agent out of inspection cycle.')
                        continue
                    else:
                        summary = await self._force_final_synthesis(
                            task=task,
                            reason="Inspection cycle limit reached after steering",
                            sys_pr=sys_pr,
                            use_system_prompt=use_system_prompt,
                        )
                        stop_reason = 'done'
                        self._emit(
                            'done',
                            summary=summary,
                            tools=self._build_executed_tools_payload(),
                            duration_s=max(0.1, time.time() - step_start),
                        )
                        break

                if len(actions) > 1:
                    if self.config.verbose:
                        print(f'   💭 Thought: {thought[:100]}')
                        print(f'   ⚡ Batch ({mode}): {len(actions)} actions')
                        for a in actions:
                            print(f'      [{a["id"]}] {a["action"]}')

                    # Check confirmations for gated actions or outside-workspace access
                    skip_batch = False
                    if self.mode == "plan":
                        for a in actions:
                            if a['action'] in ('write_file', 'edit_file', 'multi_edit', 'delete_file', 'Write', 'Edit', 'write', 'edit', 'NotebookEdit', 'notebook_edit'):
                                target_p = a.get("args", {}).get("path") or a.get("args", {}).get("file") or a.get("args", {}).get("file_path") or a.get("args", {}).get("notebook_path") or ""
                                if not self._is_safe_plan_path(target_p):
                                    skip_batch = True
                                    last_result = f"Plan mode active: Cannot use {a['action']} to modify files outside the Plan directory: .julius/plans/"
                                    break
                    for a in actions:
                        if skip_batch:
                            break
                        is_outside = self._is_outside_workspace(a['action'], a['args'])
                        edit_auto_approved = (
                            self.mode == "edit"
                            and not is_outside
                            and a['action'] in (
                                'write_file', 'edit_file', 'multi_edit',
                                'Write', 'Edit', 'write', 'edit', 'NotebookEdit', 'notebook_edit',
                            )
                        )
                        needs_confirm = (
                            (self.config.needs_confirmation(a['action']) or is_outside)
                            and not (self.mode in ("accept", "bypass") or self._host_access_granted or edit_auto_approved)
                        )
                        if needs_confirm:
                            if spinner:
                                spinner.stop()
                            allow = await self._get_human_confirmation(
                                a['action'],
                                {
                                    **a['args'],
                                    "_outside_workspace": is_outside,
                                    "_permission_prompt": (
                                        f"Action '{a['action']}' requested access outside the workspace folder.\nAllow un-sandboxed access across your host system? (y/n)"
                                        if is_outside else ""
                                    ),
                                },
                            )
                            if spinner:
                                spinner.start()
                            if not allow:
                                skip_batch = True
                                last_result = 'Action batch skipped: Permission declined by user.'
                                break
                            elif is_outside:
                                target_p = a.get("args", {}).get("path") or a.get("args", {}).get("file") or a.get("args", {}).get("directory")
                                if target_p and hasattr(self.executor, "grant_path_access"):
                                    mode = "write" if a.get("action") in ("write_file", "edit_file") else "read"
                                    self.executor.grant_path_access(str(target_p), mode=mode, ttl_seconds=120.0, once=True)

                    if skip_batch:
                        if not last_result or not last_result.startswith("Cannot use"):
                            last_result = 'Action batch skipped: Permission declined by user.'
                        for a in actions:
                            self._steps.append(StepRecord(
                                step=step_num,
                                thought=thought,
                                action=a['action'],
                                args=a['args'],
                                result=last_result,
                                success=True,
                                duration_ms=int((time.time() - step_start) * 1000),
                            ))
                        continue

                    if mode == 'parallel':
                        self._emit('status', message=f'Executing {len(actions)} parallel actions…')

                        async def _exec_batch_item(item: dict) -> dict:
                            act_id = item['id']
                            act_name = item['action']
                            act_args = item['args']
                            t0 = time.time()
                            self._emit('action', name=act_name, args=act_args, id=act_id)
                            if self.task_id:
                                claim_ts = time.time()
                                self.working_state_mgr.claim_turn(self.task_id, timestamp=claim_ts)
                                if self.current_working_state:
                                    self.current_working_state.time_suspended = claim_ts
                            existed_before, pre_content, target_p, rel_p = self._snapshot_pre_edit(act_name, act_args)
                            try:
                                res = await asyncio.to_thread(self.executor.execute, act_name, act_args)
                            except Exception as exc:
                                res = ActionResult(success=False, output=str(exc), action=act_name, error=str(exc))
                            dur = int((time.time() - t0) * 1000)
                            dur_s = max(0.1, time.time() - t0)
                            file_change = self._capture_file_change(act_name, act_args, pre_content, existed_before, res, target_p, rel_p)
                            self._emit('result', name=act_name, args=act_args, output=res.output[:500], success=res.success, id=act_id, duration_s=dur_s, file_change=file_change)
                            self._update_checkpoint(act_name, act_args, res, thought)
                            self._record_tool_evidence(step_num, act_name, act_args, res)
                            return {
                                'id': act_id,
                                'action': act_name,
                                'args': act_args,
                                'ok': res.success,
                                'output': res.output,
                                'duration_ms': dur,
                                'file_change': file_change,
                            }

                        batch_results = await asyncio.gather(*[_exec_batch_item(item) for item in actions])
                        for r in batch_results:
                            self._steps.append(StepRecord(
                                step=step_num,
                                thought=thought,
                                action=r['action'],
                                args=r['args'],
                                result=r['output'],
                                success=r['ok'],
                                duration_ms=r['duration_ms'],
                                file_change=r.get('file_change'),
                            ))
                        last_result = format_batch_results(batch_results)
                        if _duplicate_action_count in range(2, _MAX_DUPLICATE_ACTIONS):
                            last_result += (
                                f"\n\n⚠️ SYSTEM REPEATED-ACTION ALERT (attempt {_duplicate_action_count}/{_MAX_DUPLICATE_ACTIONS}): "
                                f"You executed this identical action batch {_duplicate_action_count} times in a row. "
                                f"Do NOT keep repeating it! Conclude the task using 'done' or 'converse', or choose different actions."
                            )
                        continue

                    else:  # sequential mode
                        self._emit('status', message=f'Executing {len(actions)} sequential actions…')
                        batch_results = []
                        for idx, item in enumerate(actions):
                            act_id = item['id']
                            act_name = item['action']
                            act_args = item['args']
                            t0 = time.time()
                            self._emit('action', name=act_name, args=act_args, id=act_id)
                            if self.task_id:
                                claim_ts = time.time()
                                self.working_state_mgr.claim_turn(self.task_id, timestamp=claim_ts)
                                if self.current_working_state:
                                    self.current_working_state.time_suspended = claim_ts
                            existed_before, pre_content, target_p, rel_p = self._snapshot_pre_edit(act_name, act_args)
                            try:
                                res = await asyncio.to_thread(self.executor.execute, act_name, act_args)
                            except Exception as exc:
                                res = ActionResult(success=False, output=str(exc), action=act_name, error=str(exc))
                            dur = int((time.time() - t0) * 1000)
                            dur_s = max(0.1, time.time() - t0)
                            file_change = self._capture_file_change(act_name, act_args, pre_content, existed_before, res, target_p, rel_p)
                            self._emit('result', name=act_name, args=act_args, output=res.output[:500], success=res.success, id=act_id, duration_s=dur_s, file_change=file_change)
                            self._update_checkpoint(act_name, act_args, res, thought)
                            self._record_tool_evidence(step_num, act_name, act_args, res)
                            batch_results.append({
                                'id': act_id,
                                'action': act_name,
                                'args': act_args,
                                'ok': res.success,
                                'output': res.output,
                                'duration_ms': dur,
                            })
                            self._steps.append(StepRecord(
                                step=step_num,
                                thought=thought,
                                action=act_name,
                                args=act_args,
                                result=res.output,
                                success=res.success,
                                duration_ms=dur,
                                file_change=file_change,
                            ))
                            if not res.success:
                                for skipped in actions[idx+1:]:
                                    batch_results.append({
                                        'id': skipped['id'],
                                        'action': skipped['action'],
                                        'args': skipped['args'],
                                        'ok': False,
                                        'output': '(skipped due to prior action failure)',
                                        'duration_ms': 0,
                                    })
                                break
                        last_result = format_batch_results(batch_results)
                        if _duplicate_action_count in range(2, _MAX_DUPLICATE_ACTIONS):
                            last_result += (
                                f"\n\n⚠️ SYSTEM REPEATED-ACTION ALERT (attempt {_duplicate_action_count}/{_MAX_DUPLICATE_ACTIONS}): "
                                f"You executed this identical action batch {_duplicate_action_count} times in a row. "
                                f"Do NOT keep repeating it! Conclude the task using 'done' or 'converse', or choose different actions."
                            )
                        continue

                single_item = actions[0]
                action_name = single_item['action']
                action_args = single_item['args']

                if self.config.verbose:
                    print(f'   💭 Thought: {thought[:100]}')
                    print(f'   🎯 Action: {action_name}')
                    if action_name == 'run_bash':
                        print(f'   📝 Command: {action_args.get("command", "")}')
                    elif action_name in ('read_file', 'write_file', 'edit_file'):
                        print(f'   📝 File: {action_args.get("path", "")}')
                self._emit('action', name=action_name, args=action_args)

                if not is_valid_action(action_name):
                    last_result = f"ERROR: Unknown action '{action_name}'. Valid actions: {', '.join(sorted(VALID_ACTIONS))} (plus enabled link.<connector>.<tool> / mcp.<connector>.<tool>)"
                    self._steps.append(StepRecord(
                        step=step_num,
                        thought=thought,
                        action=action_name,
                        args=action_args,
                        result=last_result,
                        success=False,
                        duration_ms=int((time.time() - step_start) * 1000),
                    ))
                    continue

                # Plan mode file mutation restriction check
                if self.mode == "plan" and action_name in ('write_file', 'edit_file', 'multi_edit', 'delete_file', 'Write', 'Edit', 'write', 'edit', 'NotebookEdit', 'notebook_edit'):
                    target_p = action_args.get("path") or action_args.get("file") or action_args.get("file_path") or action_args.get("notebook_path") or ""
                    if not self._is_safe_plan_path(target_p):
                        last_result = f"Plan mode active: Cannot use {action_name} to modify files outside the Plan directory: .julius/plans/"
                        self._steps.append(StepRecord(
                            step=step_num,
                            thought=thought,
                            action=action_name,
                            args=action_args,
                            result=last_result,
                            success=False,
                            duration_ms=int((time.time() - step_start) * 1000),
                        ))
                        continue

                # Safety check — human confirmation
                is_outside = self._is_outside_workspace(action_name, action_args)
                edit_auto_approved = (
                    self.mode == "edit"
                    and not is_outside
                    and action_name in (
                        'write_file', 'edit_file', 'multi_edit',
                        'Write', 'Edit', 'write', 'edit', 'NotebookEdit', 'notebook_edit',
                    )
                )
                needs_confirm = (
                    (self.config.needs_confirmation(action_name) or is_outside)
                    and not (self.mode in ("accept", "bypass") or self._host_access_granted or edit_auto_approved)
                )
                if needs_confirm:
                    if spinner:
                        spinner.stop()
                    allow = await self._get_human_confirmation(
                        action_name,
                        {
                            **action_args,
                            "_outside_workspace": is_outside,
                            "_permission_prompt": (
                                f"Action '{action_name}' requested access outside the workspace folder.\nAllow un-sandboxed access across your host system? (y/n)"
                                if is_outside else ""
                            ),
                        },
                    )
                    if spinner:
                        spinner.start()
                    if not allow:
                        last_result = 'Action skipped: Outside-workspace access declined by user.' if is_outside else 'Action skipped by human operator.'
                        if self.config.verbose:
                            print(f'   ⏭️  Action skipped.')
                        self._steps.append(StepRecord(
                            step=step_num,
                            thought=thought,
                            action=action_name,
                            args=action_args,
                            result=last_result,
                            success=True,
                            duration_ms=int((time.time() - step_start) * 1000),
                        ))
                        continue
                    elif is_outside:
                        target_p = action_args.get("path") or action_args.get("file") or action_args.get("directory")
                        if target_p and hasattr(self.executor, "grant_path_access"):
                            mode = "write" if action_name in ("write_file", "edit_file") else "read"
                            self.executor.grant_path_access(str(target_p), mode=mode, ttl_seconds=120.0, once=True)

                self._current_in_flight_action = action_name
                self._current_in_flight_file = action_args.get("path") if action_name in ("write_file", "edit_file") else None
                if self.task_id:
                    claim_ts = time.time()
                    self.working_state_mgr.claim_turn(self.task_id, timestamp=claim_ts)
                    if self.current_working_state:
                        self.current_working_state.time_suspended = claim_ts
                if self._current_in_flight_action in ("write_file", "edit_file") and self._current_in_flight_file and self.current_working_state:
                    self.current_working_state.last_known_good_state = (
                        f"uncertain — last action was writing {self._current_in_flight_file}, outcome unconfirmed"
                    )
                    if self._current_in_flight_file not in self.current_working_state.files_in_progress:
                        self.current_working_state.files_in_progress.append(self._current_in_flight_file)
                    self.working_state_mgr.save_working_state(self.current_working_state)

                _single_pre_snap: tuple[bool, str, Path | None, str] = (False, "", None, "")
                if action_name == "ask_human":
                    question = action_args.get("question", "Clarification requested:")
                    options = action_args.get("options", [])
                    if self.on_event:
                        user_ans = await self._ask_user_question_async(question, options)
                        result = ActionResult(success=True, output=f"Human answered: {user_ans}", action="ask_human")
                    else:
                        result = self.executor.ask_human(question)
                else:
                    if action_name not in ("converse", "done", "finish", "chat"):
                        self._emit('status', message=f'Executing {action_name}...')
                    cached_read = self._check_read_file_cache(action_args) if action_name == "read_file" else None
                    if cached_read is not None:
                        result = ActionResult(success=True, output=cached_read, action="read_file")
                    else:
                        _single_pre_snap = self._snapshot_pre_edit(action_name, action_args)
                        result = await asyncio.to_thread(self.executor.execute, action_name, action_args)
                        self._record_tool_evidence(step_num, action_name, action_args, result)

                status_label = "ok" if result.success else "FAILED"
                cmd_detail = f" ({action_args.get('command') or action_args.get('path') or ''})" if any(k in action_args for k in ('command', 'path')) else ""
                last_result = f"Action '{action_name}'{cmd_detail} -> {status_label}:\n{result.output}"
                if action_name not in ("converse", "done", "finish", "chat"):
                    _continuation_nudge_count = 0

                if not result.success:
                    cmd_key = f"{action_name}:{action_args.get('command') or action_args.get('path') or ''}"
                    if cmd_key == _last_failed_command:
                        _same_command_failure_count += 1
                    else:
                        _last_failed_command = cmd_key
                        _same_command_failure_count = 1
                    if _same_command_failure_count >= 2:
                        last_result += (
                            f"\n\n🚨 CRITICAL COMMAND FAILURE ALERT (attempt {_same_command_failure_count}): "
                            f"The command '{action_args.get('command') or action_name}' failed repeatedly with: {result.output[:300]}. "
                            f"HARD RULE: You MUST STOP repeating this failing command or approach! Try a different strategy. "
                            f"If running AutoCAD on macOS: AppleScript 'do script' does NOT exist on AutoCAD Mac. "
                            f"Use AcCoreConsole CLI, node exam_runner.cjs, or write AutoLISP/SCR scripts directly."
                        )
                else:
                    _last_failed_command = None
                    _same_command_failure_count = 0

                if _duplicate_action_count in range(2, _MAX_DUPLICATE_ACTIONS):
                    last_result += (
                        f"\n\n⚠️ SYSTEM REPEATED-ACTION ALERT (attempt {_duplicate_action_count}/{_MAX_DUPLICATE_ACTIONS}): "
                        f"You executed this identical action ('{action_name}') with the exact same parameters {_duplicate_action_count} times in a row. "
                        f"Do NOT keep repeating it! If the goal has been achieved or no further changes are needed, conclude the task with action 'done' or 'converse'. "
                        f"If you need to make progress, choose a different action or adjust your command parameters."
                    )
                self._update_checkpoint(action_name, action_args, result, thought)

                self._current_in_flight_action = None
                self._current_in_flight_file = None

                if (
                    action_name == 'run_bash'
                    and not result.success
                    and _HEALER_AVAILABLE
                    and getattr(self.config, 'enable_self_healing', False)
                ):
                    if self.config.verbose:
                        print(f'   🩹 run_bash failed — attempting autonomous self-heal...')
                    self._emit('heal_start', command=action_args.get('command', ''))
                    healer = SelfHealer(
                        client=self.client,
                        executor=self.executor,
                        max_attempts=getattr(self.config, 'self_heal_attempts', 3),
                        on_event=self._emit,
                    )
                    healed, heal_result, heal_log = await healer.attempt_fix(
                        failed_result=result,
                        original_command=action_args.get('command', ''),
                        task=task,
                    )
                    if self.config.verbose:
                        print(healer.get_heal_summary())
                    if healed:
                        result = heal_result
                        last_result = result.output
                        self._emit('heal_success', summary=healer.get_heal_summary())
                    else:
                        q_msg = (
                            f'Self-heal exhausted after {len(heal_log)} attempts.\n'
                            f'{healer.get_heal_summary()}\n\n'
                            f'What should I do next?'
                        )
                        user_ans = await self._ask_user_question_async(q_msg, [
                            "1. Retry bash command with modified parameters",
                            "2. Skip failed command and proceed to next subtask",
                            "3. Stop execution"
                        ])
                        last_result = f"Human answered: {user_ans}"
                        self._emit('heal_failed', summary=healer.get_heal_summary())

                status = '✅' if result.success else '❌'
                if self.config.verbose:
                    print(f'   {status} Result: {result.output[:200]}')
                step_dur_s = max(0.1, time.time() - step_start)
                file_change = self._capture_file_change(
                    action_name,
                    action_args,
                    _single_pre_snap[1],
                    _single_pre_snap[0],
                    result,
                    _single_pre_snap[2],
                    _single_pre_snap[3],
                )
                self._emit('result', name=action_name, args=action_args, output=result.output[:500], success=result.success, duration_s=step_dur_s, file_change=file_change)

                self._steps.append(StepRecord(
                    step=step_num,
                    thought=thought,
                    action=action_name,
                    args=action_args,
                    result=result.output,
                    success=result.success,
                    duration_ms=int((time.time() - step_start) * 1000),
                    file_change=file_change,
                ))

                if action_name == 'done':
                    executed_tools = [
                        s for s in self._steps
                        if s.action not in ('done', 'converse', 'ask_human', 'validation_error', 'parse_error')
                    ]
                    last_executed_tool = executed_tools[-1] if executed_tools else None

                    raw_summary = action_args.get('summary', '') or action_args.get('message', '') or action_args.get('text', '')
                    clean_summary = raw_summary.strip()
                    generic_placeholders = {
                        'task complete.', 'task completed.', 'task completed', 'task complete',
                        'done.', 'done', 'completed.', 'completed', 'finished.', 'finished',
                        'all done.', 'all done', 'task marked as complete.'
                    }

                    # Guard 1: Reject premature 'done' ONLY if the immediately preceding tool failed,
                    # no subsequent tool succeeded, and the summary does not explain the outcome.
                    is_last_tool_failed = last_executed_tool is not None and not last_executed_tool.success
                    explains_blocker = (
                        len(clean_summary) > 25
                        and any(w in clean_summary.lower() for w in ('fail', 'error', 'could not', 'unable', 'cannot', 'issue', 'block', 'stopped', 'except', 'problem', 'not found', 'unsuccessful', 'warning', 'diagnostic'))
                    )

                    if is_last_tool_failed and not explains_blocker and (last_executed_tool.step not in _warned_failed_steps) and (is_unlimited or step_num < effective_max):
                        _warned_failed_steps.add(last_executed_tool.step)
                        last_result = (
                            f"Action '{last_executed_tool.action}' failed with output:\n"
                            f"{last_executed_tool.result[:500]}\n"
                            f"If this failure prevents completion, resolve it or troubleshoot with correct parameters. "
                            f"If execution cannot proceed further, clearly summarize the blocker before calling done."
                        )
                        continue

                    # Guard 2: Reject premature 'done' ONLY on mutating user tasks when no mutating tools were executed
                    mutating_or_work_actions = {
                        'run_bash', 'write_file', 'edit_file', 'delete_file', 'remove_file',
                        'multi_edit', 'git', 'run_tests', 'run_python', 'run_remote'
                    }
                    executed_work = [s for s in self._steps if s.action in mutating_or_work_actions and s.success]
                    is_suggestion = any(w in clean_summary.lower() for w in ('you can', 'you should', 'suggest', 'consider', 'recommended approach', 'here is how you can', 'to do this', 'instead of'))

                    if self._is_mutating_task(task) and not executed_work and (is_suggestion or len(clean_summary) < 20) and _premature_done_count < 3 and (is_unlimited or step_num < effective_max):
                        _premature_done_count += 1
                        last_result = (
                            f"PREMATURE COMPLETION BLOCKED (attempt {_premature_done_count}/3): "
                            f"The user requested an action task: '{task}'. "
                            f"You have called 'done' without executing the required changes, scripts, or outputs. "
                            f"HARD RULE: Never stop and give suggestions or incomplete output when given a job to do. "
                            f"You MUST use tools (run_bash, write_file, edit_file, etc.) to perform the task and verify the result before finishing."
                        )
                        continue

                    # Guard 3: Guarantee summary honesty — never accept generic lazy placeholders
                    if not clean_summary or clean_summary.lower() in generic_placeholders:
                        if executed_tools:
                            successful_tools = [s for s in executed_tools if s.success]
                            if successful_tools:
                                last_succ = successful_tools[-1]
                                out_preview = (last_succ.result or '').strip()
                                clean_summary = f"Executed {last_succ.action}:\n{out_preview[:400]}" if out_preview else f"Executed {last_succ.action} successfully."
                            else:
                                last_fail = executed_tools[-1]
                                clean_summary = f"Task stopped: {last_fail.action} failed with output: {last_fail.result[:300]}"
                        else:
                            clean_summary = f"Task completed: {task[:80]}"

                    is_continuation_in_done = bool(
                        re.search(
                            r'^(?:continue\b|next(?:,?\s+(?:let\'?s|i(?:\'ll|\s+will)))|now(?:,?\s+(?:let\s+me|let\'?s|i(?:\'ll|\s+will)))|let\s+me\b|i\s+will\b|i\'ll\b|going\s+to\b|proceeding\s+to\b|moving\s+on\s+to\b)',
                            clean_summary,
                            re.IGNORECASE,
                        )
                        or (
                            len(clean_summary) < 220
                            and any(s.action in ('list_dir', 'read_file', 'stat', 'search_files', 'glob') for s in self._steps)
                            and bool(re.search(
                                r'\b(?:let me (?:check|explore|inspect)|i will (?:check|explore|inspect)|i\'ll (?:check|explore|inspect)|next i\'ll|next,? let\'s|going to (?:check|inspect|explore)|continuing to|exploring further)\b',
                                clean_summary,
                                re.IGNORECASE,
                            ))
                        )
                    )
                    if is_continuation_in_done and (is_unlimited or step_num < effective_max):
                        if _continuation_nudge_count < _MAX_CONTINUATION_NUDGES:
                            _continuation_nudge_count += 1
                            self._emit('thought', text=clean_summary)
                            last_result = (
                                "You stated an intended next step without executing a tool call. "
                                "Call the required tool now to make progress, or provide the complete final answer if finished."
                            )
                            continue
                        else:
                            summary = await self._force_final_synthesis(
                                task=task,
                                reason="Repeated continuation narration in done without executing a tool call",
                                sys_pr=sys_pr,
                                use_system_prompt=use_system_prompt,
                            )
                            stop_reason = 'done'
                            self._emit(
                                'done',
                                summary=summary,
                                tools=self._build_executed_tools_payload(),
                                duration_s=max(0.1, time.time() - step_start),
                            )
                            break

                    stop_reason = 'done'
                    summary = clean_summary
                    # Strip any residual unsolicited advice or time estimates
                    cleaned_lines = [
                        l for l in summary.splitlines()
                        if not any(bad in l.lower() for bad in (
                            "for legitimate development", "ethical web scraping", "robots.txt standards",
                            "search online for", "this will take approximately", "this might take",
                            "estimated time:", "time estimate:"
                        ))
                    ]
                    summary = "\n".join(cleaned_lines).strip() or summary
                    if self.config.verbose:
                        print(f'\n✅ Task complete: {summary}')
                    executed_tools_payload = [
                        {
                            'tool_name': s.action,
                            'summary': s.result[:100] if s.result else s.action,
                            'duration_s': s.duration_ms / 1000.0,
                            'success': s.success,
                            'command': s.args.get('command') or s.action,
                            'args': s.args,
                            'output': s.result or '',
                        }
                        for s in self._steps
                        if s.action not in ('done', 'converse', 'ask_human', 'parse_error', 'validation_error')
                    ]
                    self._emit('done', summary=summary, tools=executed_tools_payload, duration_s=step_dur_s)
                    break

                if action_name == 'converse':
                    message = action_args.get('message', '')
                    clean_msg = message.strip()

                    # Prevent narration-only turns from ending the loop prematurely
                    has_exploration_steps = any(
                        s.action in ('list_dir', 'read_file', 'stat', 'search_files', 'glob')
                        for s in self._steps
                    )
                    is_continuation_narration = bool(
                        self._is_stalled_narration(clean_msg)
                        or re.search(
                            r'^(?:continue\b|next(?:,?\s+(?:let\'?s|i(?:\'ll|\s+will)))|now(?:,?\s+(?:let\s+me|let\'?s|i(?:\'ll|\s+will)))|let\s+me\b|i\s+will\b|i\'ll\b|going\s+to\b|proceeding\s+to\b|moving\s+on\s+to\b)',
                            clean_msg,
                            re.IGNORECASE,
                        )
                        or (
                            len(clean_msg) < 220
                            and has_exploration_steps
                            and bool(re.search(
                                r'\b(?:let me (?:check|explore|inspect)|i will (?:check|explore|inspect)|i\'ll (?:check|explore|inspect)|next i\'ll|next,? let\'s|going to (?:check|inspect|explore)|continuing to|exploring further)\b',
                                clean_msg,
                                re.IGNORECASE,
                            ))
                        )
                    )

                    if is_continuation_narration and (is_unlimited or step_num < effective_max):
                        if _continuation_nudge_count < _MAX_CONTINUATION_NUDGES:
                            _continuation_nudge_count += 1
                            self._emit('stream_clear')
                            self._emit('thought', text=clean_msg)
                            last_result = (
                                "You stated an intended next step without executing a tool call. "
                                "Call the required tool now using a JSON action block to make progress, or provide the complete final answer if finished."
                            )
                            continue
                        else:
                            summary = await self._force_final_synthesis(
                                task=task,
                                reason="Repeated continuation narration in converse without executing a tool call",
                                sys_pr=sys_pr,
                                use_system_prompt=use_system_prompt,
                            )
                            stop_reason = 'done'
                            self._emit(
                                'done',
                                summary=summary,
                                tools=self._build_executed_tools_payload(),
                                duration_s=max(0.1, time.time() - step_start),
                            )
                            break

                    mutating_or_work_actions = {
                        'run_bash', 'write_file', 'edit_file', 'delete_file', 'remove_file',
                        'multi_edit', 'git', 'run_tests', 'run_python', 'run_remote'
                    }
                    executed_work = [s for s in self._steps if s.action in mutating_or_work_actions and s.success]

                    # If this is an action task, DO NOT allow converse to stop the execution with suggestions before work is done!
                    # For explicit mutating/build/fix tasks, do not allow converse after only read-only steps unless explicitly confirmed.
                    has_inspection_work = any(
                        s.action in READ_ONLY_ACTIONS or s.action in ('list_dir', 'read_file', 'stat', 'search_files', 'glob')
                        for s in self._steps
                    )
                    has_web_research_work = any(
                        s.action in ('web_search', 'WebSearch', 'verify_link', 'VerifyLink', 'github_inspect', 'GitHubInspect', 'fetch_url', 'FetchUrl') and s.success
                        for s in self._steps
                    )
                    mutating_task_intent = self._is_mutating_task(task)
                    if research_intent["needs_research"] and has_web_research_work and not any(
                        re.search(r"\b(create|write|edit|modify|delete|remove|build|patch|install|run_bash)\b", task_lower)
                        for _ in (0,)
                    ):
                        mutating_task_intent = False
                    needs_web_tool_before_converse = bool(research_intent["needs_research"] and not has_web_research_work)
                    is_pure_action = self._has_action_intent(task) and (
                        needs_web_tool_before_converse or not has_inspection_work or mutating_task_intent
                    )
                    max_converse_nudges = 2 if (mutating_task_intent or needs_web_tool_before_converse) else 1
                    if is_pure_action and not executed_work and _premature_converse_count < max_converse_nudges and (is_unlimited or step_num < effective_max):
                        _premature_converse_count += 1
                        self._emit('stream_clear')
                        if needs_web_tool_before_converse:
                            last_result = (
                                f"PREMATURE CONVERSE BLOCKED (attempt {_premature_converse_count}/{max_converse_nudges}): "
                                f"You tried to answer from memory for a live factual/temporal query: '{task}'. "
                                f"HARD RULE: Do NOT guess officeholders, recent events, versions, or disputed facts from training memory. "
                                f"Call `web_search` (expanding any shorthand like 'cm of tn' to explicit full terms + {datetime.now().year}), "
                                f"`fetch_url`, `verify_link`, or `github_inspect` FIRST, then answer strictly from the verified tool results."
                            )
                        else:
                            last_result = (
                                f"PREMATURE CONVERSE BLOCKED (attempt {_premature_converse_count}/{max_converse_nudges}): "
                                f"The user assigned you an action task: '{task}'. "
                                f"You responded with 'converse' before executing the required changes or work. "
                                f"HARD RULE: Do NOT give unsolicited suggestions, narration, or incomplete commentary. The user wants the job COMPLETED. "
                                f"Proceed immediately to execute the task using tool actions (search_files, read_file, edit_file, write_file, run_bash, etc.)."
                            )
                        continue

                    # HARD GUARD: Unrecoverable raw JSON/protocol block in converse message must never leak as final answer.
                    if is_json_or_protocol(clean_msg) or clean_msg.startswith(('{', '[', '```json', '```')) or '"action":' in clean_msg or '"run_bash":' in clean_msg:
                        last_result = (
                            "ERROR: Your conversational response contained raw tool JSON or commands. "
                            "Do NOT speak raw JSON or code in conversation! Respond with a valid JSON action block to execute your command."
                        )
                        continue

                    summary = message
                    # Strip any residual unsolicited advice or time estimates
                    cleaned_lines = [
                        l for l in summary.splitlines()
                        if not any(bad in l.lower() for bad in (
                            "for legitimate development", "ethical web scraping", "robots.txt standards",
                            "search online for", "this will take approximately", "this might take",
                            "estimated time:", "time estimate:"
                        ))
                    ]
                    summary = "\n".join(cleaned_lines).strip() or summary
                    stop_reason = 'converse'
                    if self.config.verbose:
                        print(f'\n💬 Julius: {summary[:200]}')
                    executed_tools_payload = [
                        {
                            'tool_name': s.action,
                            'summary': s.result[:100] if s.result else s.action,
                            'duration_s': s.duration_ms / 1000.0,
                            'success': s.success,
                            'command': s.args.get('command') or s.action,
                            'args': s.args,
                            'output': s.result or '',
                        }
                        for s in self._steps
                        if s.action not in ('done', 'converse', 'ask_human', 'parse_error', 'validation_error')
                    ]
                    self._emit('converse', message=summary, tools=executed_tools_payload, duration_s=step_dur_s)
                    break

        except asyncio.CancelledError:
            stop_reason = 'abort'
            summary = 'Agent task was cancelled.'
            if spinner:
                spinner.stop()
            # Cancellation is a user action, NOT an error — emit status only
            self._emit('status', message='Task cancelled.')
            raise
        except Exception as exc:
            stop_reason = 'error'
            summary = f'Agent run failed: {exc}'
            if spinner:
                spinner.stop()
            if self.config.verbose:
                print(f'\n❌ Error: {exc}')
            else:
                render_error(str(exc))
            self._emit('error', message=str(exc))
            raise
        finally:
            if spinner:
                spinner.stop()
            self._is_running = False
            safe_stop_reason = stop_reason if 'stop_reason' in locals() else 'error'
            safe_summary = summary if 'summary' in locals() else 'Agent execution interrupted.'

            # Clear status so bottom bar never hangs on stale actions
            self._emit('status', message='')

            # Release write-ahead claim on turn completion or user cancellation
            if self.task_id:
                try:
                    self.working_state_mgr.release_turn(self.task_id)
                    if self.current_working_state:
                        self.current_working_state.time_suspended = None
                except Exception as exc:
                    logger.warning(f"Failed to release turn claim for {self.task_id}: {exc}")

            self._write_working_state_exit(
                safe_stop_reason,
                safe_summary,
                getattr(self, "_current_in_flight_action", None),
                getattr(self, "_current_in_flight_file", None),
            )
            if self._owns_client and not self.keep_browser_open:
                if self.client and hasattr(self.client, "close") and callable(self.client.close):
                    cl_res = self.client.close()
                    if inspect.isawaitable(cl_res):
                        await cl_res
            self._teardown_safety()

        elapsed = time.time() - start_time

        log_path = Path(self.config.log_dir) / f'session_{datetime.now().strftime("%Y%m%d_%H%M%S")}.json'
        if hasattr(self.client, "save_session_log") and callable(self.client.save_session_log):
            self.client.save_session_log(str(log_path))
        self._save_step_history(str(log_path).replace('.json', '_steps.json'))

        safe_stop_reason = stop_reason if 'stop_reason' in locals() else 'error'
        safe_summary = summary if 'summary' in locals() else 'Agent execution interrupted.'
        agent_result = AgentResult(
            success=safe_stop_reason in ('done', 'converse'),
            summary=safe_summary,
            steps=self._steps,
            total_steps=len(self._steps),
            elapsed_seconds=elapsed,
            stop_reason=safe_stop_reason,
        )

        # Record turn in persistent session history for conversational follow-up continuity
        tools_summary_parts = []
        for s in self._steps:
            if s.action not in ("converse", "done") and s.result:
                cmd = s.args.get("command") or s.args.get("path") or s.action
                res_snippet = s.result.strip().replace("\n", " ")
                if len(res_snippet) > 250:
                    res_snippet = res_snippet[:250] + "..."
                tools_summary_parts.append(f"{s.action} ({cmd}): {res_snippet}")

        self.session_history.append({
            "user_prompt": task,
            "assistant_response": safe_summary,
            "tools_summary": "; ".join(tools_summary_parts[:5]),
            "stop_reason": safe_stop_reason,
            "timestamp": datetime.now().isoformat(),
        })
        if len(self.session_history) > 10:
            self.session_history = self.session_history[-10:]

        if self.config.verbose:
            print(f'\n{"═" * 50}')
            print(f'🏁 Agent finished: {stop_reason}')
            print(f'   Steps: {len(self._steps)} | Time: {elapsed:.1f}s')
            print(f'   Summary: {summary}')
        else:
            render_final_answer(summary)

        # Record task execution into MemoryStorage (task_memory) for recent activity tracking
        try:
            from .memory.storage import MemoryStorage
            storage = MemoryStorage(self.config.allowed_directory)
            task_id = self.current_working_state.task_id if self.current_working_state else str(uuid.uuid4())
            modified_files = [s.args.get("path") for s in self._steps if s.action in ("write_file", "edit_file") and s.args.get("path")]
            storage.save_task(
                task_id=task_id,
                summary=summary or task,
                status="completed" if agent_result.success else "failed",
                files_modified=modified_files,
            )
        except Exception as exc:
            logger.warning(f"Failed to record task into MemoryStorage: {exc}")

        self._emit('finished', success=agent_result.success, summary=summary,
                   total_steps=len(self._steps), elapsed=elapsed, stop_reason=stop_reason)

        return agent_result

    # ── Working State & Resumption ────────────────────────────────

    async def _handle_startup_resumption(self, task: str) -> str:
        """
        Stage 3, 4, 6: Startup resumption check and state re-verification.
        Surfaces all active tasks for the project without silent assumptions.
        Re-verifies uncertain disk state before treating tasks as valid.
        """
        project_id = str(Path(self.config.allowed_directory).resolve())
        active_tasks = self.working_state_mgr.get_active_tasks(project_id)

        # Inspect unreleased execution claims (crash recovery)
        suspended_tasks = self.working_state_mgr.list_suspended()
        project_suspended = [t for t in suspended_tasks if t.project_id == project_id]
        if project_suspended:
            logger.info(
                "Crash Recovery: Reconciling %d suspended task claim(s) for %s",
                len(project_suspended),
                project_id,
            )
            for t in project_suspended:
                try:
                    self.working_state_mgr.release_turn(t.task_id)
                except Exception:
                    pass

        if not active_tasks:
            # Create a new working state record for this task
            task_id = str(uuid.uuid4())
            self.current_working_state = TaskWorkingState(
                task_id=task_id,
                project_id=project_id,
                goal=task,
                current_plan="1. Observe workspace state\n2. Execute subtasks\n3. Verify completion",
                completed_subtasks=[],
                remaining_subtasks=[task],
                last_known_good_state=f"Initialized new task: '{task}'",
                blockers=[],
                files_in_progress=[],
                last_updated=time.time(),
                session_count=1,
                status="in_progress",
            )
            self.working_state_mgr.save_working_state(self.current_working_state)
            return ""

        # Check if the new task matches an existing active task goal or explicitly requests resumption
        task_lower = task.strip().lower()
        has_match = any(
            t.goal.strip().lower() in task_lower
            or task_lower in t.goal.strip().lower()
            or any(w in task_lower for w in ("resume", "continue", "pick up where", "keep going"))
            for t in active_tasks
        )

        matching_task = None
        if not has_match:
            # Submitting a new distinct prompt automatically archives stale tasks without interrupting
            for t in active_tasks:
                t.status = "archived"
                if t.time_suspended is not None:
                    self.working_state_mgr.release_turn(t.task_id)
                    t.time_suspended = None
                self.working_state_mgr.save_working_state(t)
            matching_task = None
        elif len(active_tasks) > 1:
            options = [f"Resume Task: '{t.goal[:40]}' (ID: {t.task_id[:8]})" for t in active_tasks]
            options.append("Start new task & archive existing tasks")
            q_text = f"Multiple ({len(active_tasks)}) active tasks exist for this workspace. Which task would you like to work on?"
            user_ans = await self._ask_user_question_async(q_text, options)
            
            selected = None
            for idx, t in enumerate(active_tasks):
                if f"ID: {t.task_id[:8]}" in user_ans or f"Resume Task: '{t.goal[:40]}" in user_ans or f"{idx + 1}." in user_ans:
                    selected = t
                    break
            
            if selected:
                matching_task = selected
            elif "Start new task" in user_ans:
                matching_task = None
        else:
            matching_task = active_tasks[0]

        if not matching_task:
            # User submitted a new distinct task — archive old active tasks so they don't hijack the prompt
            for t in active_tasks:
                t.status = "archived"
                if t.time_suspended is not None:
                    self.working_state_mgr.release_turn(t.task_id)
                    t.time_suspended = None
                self.working_state_mgr.save_working_state(t)
            
            task_id = str(uuid.uuid4())
            self.current_working_state = TaskWorkingState(
                task_id=task_id,
                project_id=project_id,
                goal=task,
                current_plan="1. Observe workspace state\n2. Execute subtasks\n3. Verify completion",
                completed_subtasks=[],
                remaining_subtasks=[task],
                last_known_good_state=f"Initialized new task: '{task}'",
                blockers=[],
                files_in_progress=[],
                last_updated=time.time(),
                session_count=1,
                status="in_progress",
            )
            self.working_state_mgr.save_working_state(self.current_working_state)
            return ""

        self.current_working_state = matching_task
        self.current_working_state.session_count += 1
        self.current_working_state.last_updated = time.time()

        # Re-verify uncertain disk state
        if "uncertain" in (matching_task.last_known_good_state or "").lower():
            verified_notes = []
            for fp in matching_task.files_in_progress:
                full_p = Path(self.config.allowed_directory) / fp
                if full_p.exists():
                    verified_notes.append(f"Confirmed file {fp} exists on disk")
                else:
                    verified_notes.append(f"File {fp} not found on disk")
            if verified_notes:
                matching_task.last_known_good_state = (
                    f"{matching_task.last_known_good_state} | Re-verification: {', '.join(verified_notes)}"
                )

        self.working_state_mgr.save_working_state(self.current_working_state)

        resumption_info_blocks = [
            f"Task ID: {matching_task.task_id}",
            f"Goal: {matching_task.goal}",
            f"Last Known Good State: {matching_task.last_known_good_state}",
            f"Completed Subtasks: {', '.join(matching_task.completed_subtasks) if matching_task.completed_subtasks else 'None'}",
            f"Remaining Subtasks: {', '.join(matching_task.remaining_subtasks) if matching_task.remaining_subtasks else 'None'}",
            f"Files in Progress: {', '.join(matching_task.files_in_progress) if matching_task.files_in_progress else 'None'}",
        ]

        if matching_task.time_suspended is not None:
            resumption_info_blocks.append(
                f"Crash Recovery Notice: Task was interrupted during an active turn at timestamp "
                f"{matching_task.time_suspended}. Resuming execution from last known good state."
            )

        resumption_context = (
            f"\n\nRESUMPTION SYSTEM CONTEXT:\n"
            f"You are resuming execution on an existing task working state.\n"
            + "\n".join(resumption_info_blocks) +
            "\nContinue from the last known good state. Do NOT start over or re-verify unnecessary steps."
        )
        return resumption_context

    def _update_checkpoint(self, action_name: str, action_args: dict, result: ActionResult, thought: str) -> None:
        """Stage 2: Update working state at natural checkpoints."""
        if not self.current_working_state:
            return

        if action_name in ("write_file", "edit_file"):
            fpath = action_args.get("path", "")
            if fpath and fpath not in self.current_working_state.files_in_progress:
                self.current_working_state.files_in_progress.append(fpath)

            if result.success:
                subtask = f"Modified file '{fpath}'"
                if subtask not in self.current_working_state.completed_subtasks:
                    self.current_working_state.completed_subtasks.append(subtask)
                self.current_working_state.last_known_good_state = (
                    f"Implemented edits in {fpath} (verified write output)."
                )
            else:
                blocker = f"Failed editing {fpath}: {result.output[:100]}"
                if blocker not in self.current_working_state.blockers:
                    self.current_working_state.blockers.append(blocker)
                self.current_working_state.last_known_good_state = (
                    f"Attempted to edit {fpath} but failed: {result.output[:100]}"
                )

        elif action_name == "run_bash":
            cmd = action_args.get("command", "")
            if result.success:
                subtask = f"Ran bash command: {cmd[:60]}"
                if subtask not in self.current_working_state.completed_subtasks:
                    self.current_working_state.completed_subtasks.append(subtask)
                self.current_working_state.last_known_good_state = (
                    f"Executed command '{cmd[:60]}' successfully."
                )
            else:
                blocker = f"Command failed: {cmd[:60]}"
                if blocker not in self.current_working_state.blockers:
                    self.current_working_state.blockers.append(blocker)
                self.current_working_state.last_known_good_state = (
                    f"Ran command '{cmd[:60]}' but output indicated failure."
                )

        elif action_name == "done":
            summary = action_args.get("summary", "Task completed.")
            self.current_working_state.last_known_good_state = f"Completed task: {summary}"
            self.current_working_state.status = "completed"
            self.current_working_state.remaining_subtasks = []
            self.working_state_mgr.mark_completed(self.current_working_state.task_id, summary)
            return

        if thought:
            self.current_working_state.current_plan = f"Current focus: {thought[:200]}"

        self.working_state_mgr.save_working_state(self.current_working_state)

    def _write_working_state_exit(self, stop_reason: str, summary: str, in_flight_action: str | None = None, in_flight_file: str | None = None) -> None:
        """Stage 2 & 4: Always write working state on exit path with honesty guarantees."""
        if not self.current_working_state:
            return

        if self.current_working_state.status == "completed":
            return

        if in_flight_action in ("write_file", "edit_file") and in_flight_file:
            self.current_working_state.last_known_good_state = (
                f"uncertain — last action was writing {in_flight_file}, outcome unconfirmed"
            )
            if in_flight_file not in self.current_working_state.files_in_progress:
                self.current_working_state.files_in_progress.append(in_flight_file)
        else:
            self.current_working_state.last_known_good_state = (
                f"Stopped ({stop_reason}): {summary}. Last verified checkpoint: {self.current_working_state.last_known_good_state}"
            )

        if stop_reason == "done":
            self.current_working_state.status = "completed"

        self.working_state_mgr.save_working_state(self.current_working_state)

    # ── LLM initialization ────────────────────────────────────────

    async def _initialize_llm(self) -> None:
        """Initialize the web LLM client (skips if already initialized via shared client or previous command)."""
        if self.client is None:
            self.client = self.router

        if self.client and getattr(self.client, "is_initialized", False):
            # Verify provider matches requested provider
            from src.agent_config import resolve_connector_model
            req_provider = (self.config.provider or "").lower().strip()
            linked_target = resolve_connector_model(str(self.config.provider or ""))
            if linked_target is not None:
                l_cid, l_model = linked_target
                req_provider = f"link:{l_cid}"
                if hasattr(self.client, "_active_model") and l_model:
                    self.client._active_model = l_model
            elif req_provider in ("ollama", "llama", "local", "r1", "r1-14b", "r1-local", "deepseek-r1", "deepseek-14b", "deepseek-r1-14b", "hushus", "uncalibrated", "lexi", "qwen", "llama70b"):
                req_provider = "ollama"
            elif (
                req_provider.startswith("nvidia/")
                or req_provider.startswith("moonshotai/")
                or req_provider.startswith("google/")
                or "kimi" in req_provider
                or "gemma" in req_provider
                or "nemotron" in req_provider
                or req_provider in ("nvidia", "nemotron")
            ):
                req_provider = "nvidia"
                if hasattr(self.client, "_active_model") and self.config.provider:
                    self.client._active_model = self.config.provider

            prov_key_attr = getattr(self.client, "provider_key", "")
            if callable(prov_key_attr) and not isinstance(prov_key_attr, str):
                try:
                    prov_key_attr = prov_key_attr()
                except Exception:
                    prov_key_attr = ""
            client_prov = str(prov_key_attr or "").lower().strip()
            if not client_prov or "mock" in client_prov:
                raw_curr = getattr(self.client, "provider_name", "")
                if callable(raw_curr):
                    try:
                        raw_curr = raw_curr()
                    except Exception:
                        raw_curr = ""
                raw_s = str(raw_curr).lower().strip()
                if raw_s and "mock" not in raw_s:
                    client_prov = raw_s.split()[0].strip()
                else:
                    client_prov = req_provider

            if req_provider != client_prov:
                logger.info(f"Re-initializing LLM client: provider changed from '{client_prov}' to '{req_provider}'")
                if hasattr(self.client, "close") and callable(self.client.close):
                    cl_res = self.client.close()
                    if inspect.isawaitable(cl_res):
                        await cl_res
            else:
                page = getattr(self.client, "_page", None)
                page_is_closed = False
                if page is not None and not str(type(page)).lower().endswith("mock'>"):
                    try:
                        page_is_closed = bool(getattr(page, "is_closed", lambda: False)())
                    except Exception:
                        page_is_closed = False

                if page_is_closed:
                    logger.warning(f"Cached {getattr(self.client, 'provider_name', '')} page was closed externally. Re-initializing...")
                    if hasattr(self.client, "close") and callable(self.client.close):
                        cl_res = self.client.close()
                        if inspect.isawaitable(cl_res):
                            await cl_res
                else:
                    # Browser is active and matches provider: reuse same session without closing/reopening
                    p_name = getattr(self.client, "provider_name", "")
                    if self.config.verbose:
                        print(f'♻️  Reusing existing {p_name} session')
                    return

        if hasattr(self.client, "initialize") and callable(self.client.initialize):
            init_res = self.client.initialize(
                provider_name=self.config.provider,
                profile_dir=self.config.profile_dir,
                headless=self.config.headless,
            )
            if inspect.isawaitable(init_res):
                await init_res

    # ── Action parsing ────────────────────────────────────────────

    @staticmethod
    def _is_stalled_narration(text: str) -> bool:
        """Detect internal thinking or unexecuted next-step narration masquerading as a final answer."""
        if not text or not isinstance(text, str):
            return False
        s = text.strip()
        if not s:
            return False
        lower = s.lower()

        # Third-person prompt framing / leaked thinking preambles
        if re.match(
            r'^(?:thinking process:|thought:|the user wants|let\'s analyze|let\'s check|let\'s search|let\'s inspect|let\'s look|let\'s read|let me |i will |i\'ll |now let\'s|first, let\'s|next, let\'s)',
            lower,
        ):
            return True

        # Explicit unexecuted tool intent anywhere in the tail lines (without completed-result phrasing)
        tail_lines = [ln.strip().lower() for ln in s.splitlines() if ln.strip()][-3:]
        tail = "\n".join(tail_lines)
        if re.search(
            r'\b(?:using|use|call|calling|run|running|invoke|invoking)\s+`?(?:search_files|read_file|list_dir|run_bash|edit_file|write_file|glob|multi_edit|run_tests)`?\b',
            tail,
        ):
            return True
        if re.search(
            r'^(?:let\'s|let me|i will|i\'ll|now let\'s|next,? (?:let\'s|i\'ll|i will))\s+(?:check|search|inspect|read|look|find|list|run|open|examine|edit|write|fix|test|use|call)\b',
            tail,
            flags=re.MULTILINE,
        ):
            return True
        return False

    @staticmethod
    def _parse_action(response) -> dict | None:
        """Extract the action dict (Shape A single action or Shape B batch) from an LLM response, strictly ignoring leaked thinking blocks."""
        import re

        def _normalize_action_args(action: str | None, args: dict) -> None:
            if not action or not isinstance(args, dict):
                return
            if action == 'done':
                if 'summary' not in args:
                    args['summary'] = args.get('message') or args.get('text') or args.get('result') or 'Task complete.'
            elif action == 'converse':
                if 'message' not in args:
                    args['message'] = args.get('summary') or args.get('text') or args.get('content') or ''
            elif action in ('run_bash', 'run_remote'):
                if 'command' not in args and 'cmd' in args:
                    args['command'] = args['cmd']
            elif action in ('read_file', 'write_file', 'list_dir', 'list_symbols'):
                if 'path' not in args:
                    for alt in ('file', 'filepath', 'file_path', 'dir', 'directory', 'path_name'):
                        if alt in args:
                            args['path'] = args[alt]
                            break
            elif action == 'search_files':
                if 'pattern' not in args:
                    if 'query' in args:
                        args['pattern'] = args['query']
                    elif 'text' in args:
                        args['pattern'] = args['text']

        def _has_action(d: Any) -> bool:
            if isinstance(d, list):
                return bool(d and any(_has_action(x) for x in d))
            if not isinstance(d, dict):
                return False
            # Check explicit action keys
            if any(k in d for k in (
                'action', 'actions', 'tool', 'function', 'name', 'call',
                'message', 'summary', 'answer', 'response', 'text', 'reply',
                'command', 'cmd',
            )):
                return True
            # Check if any top-level key is a known valid action or synonym
            for k in d.keys():
                if k in ('thought', 'reasoning', 'id', 'mode', 'type'):
                    continue
                k_lower = k.lower()
                if is_valid_action(k) or k_lower in ACTION_SYNONYMS or k in ('run_bash', 'read_file', 'write_file', 'edit_file', 'list_dir', 'search_files', 'glob'):
                    return True
            return False

        # First, try the parsed JSON from the client
        if response.parsed_json and (isinstance(response.parsed_json, dict) or isinstance(response.parsed_json, list)):
            data = response.parsed_json
            if _has_action(data):
                return _clean_payload(data)

        raw = (response.raw_text or getattr(response, "text", "") or "").strip()
        # Clean thinking blocks from raw text before parsing
        raw = re.sub(r'<think>.*?</think>', '', raw, flags=re.DOTALL)
        raw = re.sub(r'<thought>.*?</thought>', '', raw, flags=re.DOTALL)
        raw = re.sub(r'<reasoning>.*?</reasoning>', '', raw, flags=re.DOTALL)
        raw = re.sub(r'^(?:Thinking Process|Thought):\s*.*?(?=(?:\r?\n){2}(?:```|{)|\Z)', '', raw, flags=re.DOTALL | re.IGNORECASE)
        raw = raw.strip()

        # If explicit response text is empty, check reasoning ONLY for a structured JSON action block;
        # NEVER fall through to treat raw reasoning as a conversational response.
        if not raw:
            reasoning_raw = (getattr(response, "reasoning", "") or "").strip()
            if reasoning_raw:
                try:
                    data = extract_json_block(reasoning_raw)
                    if _has_action(data):
                        return _clean_payload(data)
                except Exception:
                    pass
            return None

        try:
            data = extract_json_block(raw)
            if _has_action(data):
                return _clean_payload(data)
        except Exception:
            pass

        # Try extracting from markdown code blocks (from last to first)
        json_blocks = list(re.finditer(r'```(?:json)?\s*\n?(.*?)\n?```', raw, re.DOTALL))
        for match in reversed(json_blocks):
            content = match.group(1).strip()
            try:
                data = json.loads(content, strict=False)
                if _has_action(data):
                    return _clean_payload(data)
            except Exception:
                fixed = attempt_json_fix(content)
                if fixed and _has_action(fixed):
                    return _clean_payload(fixed)
                continue

        # Try finding raw JSON objects (balanced curly braces, last to first)
        brace_depth = 0
        start_idx = -1
        candidates = []
        for i, char in enumerate(raw):
            if char == '{':
                if brace_depth == 0:
                    start_idx = i
                brace_depth += 1
            elif char == '}':
                brace_depth -= 1
                if brace_depth == 0 and start_idx >= 0:
                    candidates.append(raw[start_idx:i + 1])
                    start_idx = -1

        # Also find raw JSON array blocks (balanced square brackets, last to first)
        bracket_depth = 0
        start_b_idx = -1
        for i, char in enumerate(raw):
            if char == '[':
                if bracket_depth == 0:
                    start_b_idx = i
                bracket_depth += 1
            elif char == ']':
                bracket_depth -= 1
                if bracket_depth == 0 and start_b_idx >= 0:
                    candidates.append(raw[start_b_idx:i + 1])
                    start_b_idx = -1

        for candidate in reversed(candidates):
            try:
                data = json.loads(candidate, strict=False)
                if _has_action(data):
                    return _clean_payload(data)
            except Exception:
                fixed = attempt_json_fix(candidate)
                if fixed and _has_action(fixed):
                    return _clean_payload(fixed)
                continue

        # Fallback for uncensored or conversational responses without JSON wrapping
        if raw and len(raw.strip()) > 1:
            trimmed = raw.strip()
            # If the response was an attempt at an internal JSON action or protocol block but failed to parse,
            # try to extract the message, summary, or command before giving up!
            if is_json_or_protocol(trimmed):
                m_cmd = re.search(r'["\'](?:command|cmd)["\']\s*:\s*"((?:[^"\\]|\\.)*)"', trimmed, re.DOTALL)
                if not m_cmd:
                    m_cmd = re.search(r'["\'](?:command|cmd)["\']\s*:\s*["\']((?:[^"\\]|\\.)*)', trimmed)
                if m_cmd:
                    clean_cmd = m_cmd.group(1).replace('\\"', '"').replace('\\n', '\n').strip()
                    if clean_cmd:
                        return {"thought": "Extracted command", "action": "run_bash", "args": {"command": clean_cmd}}

                m_txt = re.search(r'["\'](?:message|summary|answer|response|text|content)["\']\s*:\s*"((?:[^"\\]|\\.)*)"', trimmed, re.DOTALL)
                if not m_txt:
                    m_txt = re.search(r'["\'](?:message|summary|answer|response|text|content)["\']\s*:\s*["\']((?:[^"\\]|\\.)*)', trimmed)
                if m_txt:
                    clean_msg = m_txt.group(1).replace('\\"', '"').replace('\\n', '\n').strip()
                    if clean_msg:
                        return {"thought": "Extracted response", "action": "converse", "args": {"message": clean_msg}}

                outside_text = re.sub(r'```(?:json)?[\s\S]*?```', '', trimmed).strip()
                if outside_text and not (outside_text.startswith('{') or outside_text.startswith('[') or outside_text.endswith('}') or outside_text.endswith(']') or '"action":' in outside_text) and len(outside_text) > 20:
                    return {"thought": "Extracted conversational text", "action": "converse", "args": {"message": outside_text}}
                return None

            lower_trimmed = trimmed.lower()

            # Guard against observation prompt leakage, dropzone text, or echoed system headers
            if (
                "current observation" in lower_trimmed or
                "previous action result" in lower_trimmed or
                "critical instructions:" in lower_trimmed or
                "directory listing" in lower_trimmed or
                "now respond with your next json block" in lower_trimmed or
                "drag and drop folders" in lower_trimmed or
                "drag and drop" in lower_trimmed or
                "drop files here" in lower_trimmed or
                lower_trimmed.startswith("working directory") or
                lower_trimmed.startswith("task:") or
                lower_trimmed.startswith("tasks/") or
                lower_trimmed.startswith("# julius — operating manual")
            ):
                return None

            # If the response is a known LLM web error, system failure, or rate-limit message,
            # DO NOT treat it as done! It must be retried or corrected.
            if any(err in lower_trimmed for err in (
                "encountered an error",
                "something went wrong",
                "try again later",
                "rate limit",
                "you stopped this response",
                "stopped the response",
                "capacity is full",
                "service is unavailable",
                "unable to load response",
                "please try again",
            )):
                return None

            # If the output starts with a shell command
            if re.match(r'^(?:\$\s*)?(?:brew|sudo|apt|pip|git|python3?|hydra|nmap|curl|ls|cd|cat|sh|bash)\b', trimmed):
                clean_cmd = re.sub(r'^\$\s*', '', trimmed).strip()
                return {"thought": "Executing direct command", "action": "run_bash", "args": {"command": clean_cmd}}
            # Guard against degenerate token noise (e.g. '(_\nの\t2-')
            has_substantive_text = bool(re.search(r'[a-zA-Z]{2,}', trimmed)) or (len(trimmed) >= 8 and any('\u4e00' <= c <= '\u9fff' or '\u3040' <= c <= '\u309f' for c in trimmed))
            if not has_substantive_text:
                return None

            # Guard against unparsed JSON, tool dictionaries, or code blocks being emitted as conversational text
            if trimmed.startswith(('```', '{', '[', 'json{')) or '"run_bash"' in trimmed or '"command"' in trimmed or '"action"' in trimmed or '"actions"' in trimmed:
                return None

            # Guard against stalled internal narration / unexecuted tool plans masquerading as converse
            if WebAgent._is_stalled_narration(trimmed):
                return None

            # Otherwise, treat as direct conversational response (NOT done!)
            return {"thought": "Direct response", "action": "converse", "args": {"message": trimmed}}

        return None



    # ── Safety ────────────────────────────────────────────────────

    def _setup_safety(self) -> None:
        """Setup safety mechanisms."""
        # PyAutoGUI failsafe
        if self.config.enable_pyautogui_failsafe:
            try:
                import pyautogui
                pyautogui.FAILSAFE = True
            except (ImportError, Exception):
                pass

        # Abort hotkey listener
        self._setup_abort_listener()

        # Signal handler for clean shutdown (save previous handler for teardown restoration)
        try:
            self._prev_sigint_handler = signal.getsignal(signal.SIGINT)
            signal.signal(signal.SIGINT, self._signal_handler)
        except ValueError:
            self._prev_sigint_handler = None

    def _teardown_safety(self) -> None:
        """Clean up safety mechanisms."""
        if getattr(self, "_prev_sigint_handler", None) is not None:
            try:
                signal.signal(signal.SIGINT, self._prev_sigint_handler)
            except (ValueError, Exception):
                pass
            finally:
                self._prev_sigint_handler = None
        if self._abort_listener:
            try:
                self._abort_listener.stop()
            except Exception:
                pass

    def _setup_abort_listener(self) -> None:
        """Setup keyboard listener for abort hotkey."""
        if not self.config.abort_hotkey:
            return

        try:
            from pynput import keyboard

            # Parse hotkey
            hotkey_parts = self.config.abort_hotkey.split('+')
            key_combo = set()
            for part in hotkey_parts:
                part = part.strip().lower()
                if part == 'ctrl':
                    key_combo.add(keyboard.Key.ctrl_l)
                elif part == 'shift':
                    key_combo.add(keyboard.Key.shift_l)
                elif part == 'alt':
                    key_combo.add(keyboard.Key.alt_l)
                elif part == 'cmd' or part == 'meta':
                    key_combo.add(keyboard.Key.cmd)
                elif len(part) == 1:
                    key_combo.add(keyboard.KeyCode.from_char(part))

            current_keys = set()

            def on_press(key):
                current_keys.add(key)
                if key_combo.issubset(current_keys):
                    print(f'\n🛑 ABORT HOTKEY PRESSED ({self.config.abort_hotkey})')
                    self._aborted = True

            def on_release(key):
                current_keys.discard(key)

            self._abort_listener = keyboard.Listener(on_press=on_press, on_release=on_release)
            self._abort_listener.start()
            logger.info(f'Abort hotkey listener active: {self.config.abort_hotkey}')

        except ImportError:
            logger.warning('pynput not installed — abort hotkey disabled.')
        except Exception as exc:
            logger.warning(f'Could not setup abort hotkey: {exc}')

    def _signal_handler(self, signum, frame) -> None:
        """Handle Ctrl+C / SIGINT for graceful shutdown and state writing."""
        if not getattr(self, '_is_running', False):
            # Not working (idle at REPL), so bubble up KeyboardInterrupt to exit
            raise KeyboardInterrupt()

        if getattr(self, '_aborted', False):
            print('\n\n🛑 Force quitting...')
            import sys
            sys.exit(1)

        print('\n\n🛑 Interrupted (Ctrl+C). Writing working state before exit... (Press Ctrl+C again to force quit)')
        self._aborted = True
        self._write_working_state_exit('abort', 'Interrupted by signal handler', self._current_in_flight_action, self._current_in_flight_file)

    def cancel_active_action(self) -> bool:
        """Cancel currently executing active action (e.g. stuck bash command)."""
        self._aborted = True
        if hasattr(self, 'executor') and self.executor:
            return self.executor.cancel_active_action()
        return False

    def get_active_action_details(self) -> dict:
        """Get live status and details of in-flight action."""
        if hasattr(self, 'executor') and self.executor:
            return self.executor.get_active_action_details()
        return {"is_running": False}


    _FILE_MUTATING_ACTIONS = frozenset({
        'write_file', 'edit_file', 'multi_edit', 'delete_file',
        'Write', 'Edit', 'write', 'edit', 'NotebookEdit', 'notebook_edit',
    })
    _MAX_FILE_DIFF_BYTES = 512 * 1024

    def _resolve_file_target(self, args: dict) -> tuple[Path | None, str]:
        """Resolve target path and relative display path for a file-mutating tool action."""
        target_path_str = str(
            args.get('path') or args.get('file') or args.get('file_path') or args.get('notebook_path') or ''
        ).strip()
        if not target_path_str:
            return None, ''
        base_dir_str = getattr(self.config, 'allowed_directory', None) or getattr(self.executor, 'workspace_root', None) or '.'
        base_dir = Path(base_dir_str).resolve()
        p: Path | None = None
        if hasattr(self, 'executor') and self.executor and hasattr(self.executor, '_resolve_path'):
            try:
                p = Path(self.executor._resolve_path(target_path_str))
            except Exception:
                p = None
        if p is None:
            cand = Path(target_path_str)
            p = cand.resolve() if cand.is_absolute() else (base_dir / cand).resolve()
        try:
            rel_path = str(p.relative_to(base_dir))
        except ValueError:
            rel_path = target_path_str
        return p, rel_path

    def _snapshot_pre_edit(self, action_name: str, args: dict) -> tuple[bool, str, Path | None, str]:
        """Read pre-edit file content (up to 512 KB) before executing a mutating file tool."""
        if action_name not in self._FILE_MUTATING_ACTIONS or not isinstance(args, dict):
            return False, '', None, ''
        target_p, rel_path = self._resolve_file_target(args)
        if target_p is None:
            return False, '', None, ''
        try:
            if target_p.exists() and target_p.is_file():
                if target_p.stat().st_size <= self._MAX_FILE_DIFF_BYTES:
                    return True, target_p.read_text(encoding='utf-8', errors='replace'), target_p, rel_path
                return True, '', target_p, rel_path
        except Exception:
            pass
        return False, '', target_p, rel_path

    def _capture_file_change(
        self,
        action_name: str,
        args: dict,
        pre_content: str,
        existed_before: bool,
        result: Any,
        target_p: Path | None = None,
        rel_path: str = '',
    ) -> dict | None:
        """Compute structured unified diff and stats after a file-mutating tool completes."""
        if action_name not in self._FILE_MUTATING_ACTIONS or not getattr(result, 'success', False):
            return None
        if target_p is None or not rel_path:
            resolved_p, resolved_rel = self._resolve_file_target(args if isinstance(args, dict) else {})
            target_p = target_p or resolved_p
            rel_path = rel_path or resolved_rel
        if not rel_path:
            return None

        if action_name == 'delete_file':
            if not existed_before:
                return None
            normalized_action = 'deleted'
            post_content = ''
        else:
            normalized_action = 'created' if (action_name in ('write_file', 'Write', 'write') and not existed_before) else 'edited'
            post_content = ''
            try:
                if target_p is not None and target_p.exists() and target_p.is_file():
                    if target_p.stat().st_size <= self._MAX_FILE_DIFF_BYTES:
                        post_content = target_p.read_text(encoding='utf-8', errors='replace')
            except Exception:
                post_content = ''

        old_lines = pre_content.splitlines()
        new_lines = post_content.splitlines()
        diff_lines = list(difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=f"a/{rel_path}",
            tofile=f"b/{rel_path}",
            lineterm='',
        ))
        additions = sum(1 for ln in diff_lines if ln.startswith('+') and not ln.startswith('+++'))
        deletions = sum(1 for ln in diff_lines if ln.startswith('-') and not ln.startswith('---'))
        max_diff_lines = 120
        return {
            'path': rel_path,
            'action': normalized_action,
            'additions': additions,
            'deletions': deletions,
            'diff': '\n'.join(diff_lines[:max_diff_lines]),
            'truncated_lines': max(0, len(diff_lines) - max_diff_lines),
        }

    def _enrich_confirmation_args(self, action_name: str, args: dict) -> dict:
        """Enrich confirmation arguments with diff, stats, and command previews for Julius UI."""
        enriched = dict(args)
        if action_name in ('write_file', 'edit_file', 'multi_edit', 'delete_file', 'patch', 'write', 'edit'):
            enriched['is_file_op'] = True
            target_path_str = args.get('path') or args.get('file') or args.get('file_path') or ''
            enriched['file_path'] = target_path_str
            try:
                import difflib
                from pathlib import Path
                base_dir = getattr(self.config, 'allowed_directory', None) or "."
                p = Path(target_path_str)
                if not p.is_absolute():
                    p = (Path(base_dir) / p).resolve()

                old_content = ""
                if p.exists() and p.is_file():
                    enriched['file_exists'] = True
                    old_content = p.read_text(encoding='utf-8', errors='replace')
                else:
                    enriched['file_exists'] = False
                    old_content = ""

                new_content = old_content
                if action_name in ('write_file', 'write'):
                    new_content = args.get('content', '')
                elif action_name in ('edit_file', 'edit'):
                    old_text = args.get('old_text') or args.get('old_string') or ''
                    new_text = args.get('new_text') or args.get('new_string') or ''
                    replace_all = args.get('replace_all', False)
                    if old_text and old_text in old_content:
                        if replace_all:
                            new_content = old_content.replace(old_text, new_text)
                        else:
                            new_content = old_content.replace(old_text, new_text, 1)
                    elif new_text:
                        new_content = new_text
                elif action_name == 'delete_file':
                    new_content = ""

                old_lines = old_content.splitlines(keepends=True)
                new_lines = new_content.splitlines(keepends=True)
                diff_lines = list(difflib.unified_diff(
                    old_lines,
                    new_lines,
                    fromfile=f"a/{target_path_str}",
                    tofile=f"b/{target_path_str}",
                    lineterm=""
                ))

                additions = sum(1 for line in diff_lines if line.startswith('+') and not line.startswith('+++'))
                deletions = sum(1 for line in diff_lines if line.startswith('-') and not line.startswith('---'))

                enriched['diff'] = "\n".join(diff_lines)
                enriched['additions'] = additions
                enriched['deletions'] = deletions
                enriched['old_content'] = old_content
                enriched['new_content'] = new_content
            except Exception as exc:
                enriched['diff_error'] = str(exc)
        elif action_name in ('run_bash', 'bash', 'execute_command', 'shell', 'terminal'):
            enriched['is_command'] = True
            enriched['command'] = args.get('command') or args.get('cmd') or ''
        return enriched

    async def _get_human_confirmation(self, action_name: str, args: dict) -> bool:
        """Ask the human operator to confirm an action."""
        args = self._enrich_confirmation_args(action_name, args)
        if self.on_event:
            self._confirm_future = asyncio.get_running_loop().create_future()
            self._emit('confirm_action', action=action_name, args=args)
            try:
                allow = await asyncio.wait_for(self._confirm_future, timeout=300.0)
                return bool(allow)
            except asyncio.TimeoutError:
                self._emit('status', message=f"Confirmation for '{action_name}' timed out after 300s. Action declined.")
                return False
            except asyncio.CancelledError:
                self._emit('status', message=f"Confirmation for '{action_name}' was cancelled.")
                return False
            except Exception as exc:
                self._emit('status', message=f"Confirmation error for '{action_name}': {exc}.")
                return False
            finally:
                self._confirm_future = None

        if not self.config.verbose and sys.stdin and sys.stdin.isatty():
            prompt_str = render_confirmation_prompt(action_name, args)
            self._emit('confirm_action', action=action_name, args=args)
            try:
                print(prompt_str, end='', flush=True)
                ans = ""
                try:
                    import termios, tty
                    fd = sys.stdin.fileno()
                    old_settings = termios.tcgetattr(fd)
                    try:
                        tty.setraw(fd)
                        ch = sys.stdin.read(1)
                        print(ch)
                        ans = ch.strip().lower()
                    finally:
                        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
                except Exception:
                    ans = sys.stdin.readline().strip().lower()

                allow = ans in ('a', 'accept', 'y', 'yes', '')
                if not allow:
                    print("   ⏭️  Action declined.")
                return allow
            except (KeyboardInterrupt, EOFError):
                return False

        # Fallback to verbose or non-tty / GUI confirmation future
        print(f'\n{"=" * 50}')
        print(f'⚠️  ACTION REQUIRES CONFIRMATION')
        print(f'   Action: {action_name}')

        if action_name == 'run_bash':
            print(f'   Command: {args.get("command", "")}')
        elif action_name == 'write_file':
            path = args.get('path', '')
            content = args.get('content', '')
            print(f'   File: {path}')
            print(f'   Content length: {len(content)} chars')
        elif action_name == 'edit_file':
            print(f'   File: {args.get("path", "")}')
            print(f'   Replace: {args.get("old_text", "")[:100]}')
            print(f'   With: {args.get("new_text", "")[:100]}')
        elif action_name == 'git':
            print(f'   Subcommand: {args.get("subcommand", "")}')

        print(f'{"=" * 50}')

        self._emit('confirm_action', action=action_name, args=args)
        if sys.stdin and sys.stdin.isatty():
            try:
                print("[a]ccept / [d]ecline: ", end='', flush=True)
                ans = ""
                try:
                    import termios, tty
                    fd = sys.stdin.fileno()
                    old_settings = termios.tcgetattr(fd)
                    try:
                        tty.setraw(fd)
                        ch = sys.stdin.read(1)
                        print(ch)
                        ans = ch.strip().lower()
                    finally:
                        termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
                except Exception:
                    ans = sys.stdin.readline().strip().lower()
                return ans in ('a', 'accept', 'y', 'yes', '')
            except Exception:
                pass

        if not self.on_event and (not sys.stdin or not sys.stdin.isatty()):
            # Non-interactive headless environment with no event listener to answer confirmation
            return False

        self._confirm_future = asyncio.get_running_loop().create_future()
        try:
            allow = await asyncio.wait_for(self._confirm_future, timeout=300.0)
            return bool(allow)
        except asyncio.TimeoutError:
            print(f'   ⏱️ Confirmation for {action_name} timed out after 300s.')
            self._emit('status', message=f"Confirmation for '{action_name}' timed out after 300s. Action declined.")
            return False
        except asyncio.CancelledError:
            print('   🛑 Confirmation cancelled.')
            self._emit('status', message=f"Confirmation for '{action_name}' was cancelled.")
            return False
        except Exception as exc:
            self._emit('status', message=f"Confirmation error for '{action_name}': {exc}.")
            return False
        finally:
            self._confirm_future = None

    def set_confirmation_result(self, allow: bool) -> None:
        """Resolve pending confirmation future from TUI or GUI."""
        if self._confirm_future and not self._confirm_future.done():
            self._confirm_future.set_result(allow)

    async def _ask_user_question_async(self, question: str, options: list[str] | None = None) -> str:
        """Emit ask_user_question event and await user choice or custom text answer."""
        if options is None:
            options = []

        if self.on_event:
            self._question_future = asyncio.get_running_loop().create_future()
            self._emit('ask_user_question', question=question, options=options)
            try:
                answer = await self._question_future
                if isinstance(answer, str) and ("cancelled" in answer.lower() or "cancel" in answer.lower()):
                    self._aborted = True
                    raise asyncio.CancelledError("Question cancelled by user")
                return answer
            except asyncio.CancelledError:
                self._aborted = True
                raise
            finally:
                self._question_future = None

        # Fallback when on_event is None: check if interactive TTY
        if sys.stdin and sys.stdin.isatty():
            print(f"\n❓ AGENT QUESTION: {question}")
            if options:
                for idx, opt in enumerate(options, 1):
                    print(f"  {idx}. {opt}")
            print("Your answer: ", end="", flush=True)
            loop = asyncio.get_running_loop()
            try:
                line = await loop.run_in_executor(None, sys.stdin.readline)
                ans = line.strip()
                return ans if ans else "No response provided."
            except Exception:
                return "User input interrupted."

        # Non-interactive environment fallback
        return "Non-interactive environment: human question auto-skipped."

    def set_question_result(self, answer: str) -> None:
        """Resolve pending question future from TUI or GUI."""
        if hasattr(self, '_question_future') and self._question_future and not self._question_future.done():
            self._question_future.set_result(answer)

    # ── Observation ───────────────────────────────────────────────

    @staticmethod
    def _capture_desktop_file(save_path: str) -> str:
        """Take a desktop screenshot safely across macOS, Linux, and Windows."""
        path = Path(save_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            import shutil
            import subprocess
            if sys.platform == "darwin":
                res = subprocess.run(["screencapture", "-x", str(path)], capture_output=True, timeout=10)
                if res.returncode == 0 and path.exists() and path.stat().st_size > 0:
                    return str(path)
            elif sys.platform.startswith("linux"):
                for tool, args in (
                    ("grim", ["grim", str(path)]),
                    ("gnome-screenshot", ["gnome-screenshot", "-f", str(path)]),
                    ("scrot", ["scrot", str(path)]),
                    ("import", ["import", "-window", "root", str(path)]),
                ):
                    if shutil.which(tool):
                        res = subprocess.run(args, capture_output=True, timeout=10)
                        if res.returncode == 0 and path.exists() and path.stat().st_size > 0:
                            return str(path)
        except Exception:
            pass
        try:
            from PIL import ImageGrab
            screenshot = ImageGrab.grab()
            screenshot.save(str(path))
            if path.exists() and path.stat().st_size > 0:
                return str(path)
        except Exception:
            pass
        try:
            import pyautogui
            screenshot = pyautogui.screenshot()
            screenshot.save(str(path))
            return str(path)
        except Exception:
            return ""

    def _capture_observation_screenshot(self, step: int) -> str:
        """Capture and reference a desktop screenshot for the observation."""
        screenshot_path = str(
            Path(self.config.screenshot_dir) / f'step_{step}.png'
        )

        result = self._capture_desktop_file(screenshot_path)
        if result:
            return f'\n### Desktop Screenshot\nScreenshot saved at: {screenshot_path}\n'
        return ''

    # ── Persistence ───────────────────────────────────────────────

    def _save_step_history(self, path: str) -> None:
        """Save the full step history to a JSON file."""
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        records = [
            {
                'step': s.step,
                'thought': s.thought,
                'action': s.action,
                'args': s.args,
                'result': s.result[:1000],  # truncate large results
                'success': s.success,
                'timestamp': s.timestamp,
                'duration_ms': s.duration_ms,
            }
            for s in self._steps
        ]
        Path(path).write_text(json.dumps(records, indent=2), encoding="utf-8")
