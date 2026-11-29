# Julius Codebase Architecture & Developer Guide

> **Read this first** before searching the repository. It maps where every subsystem lives, how data flows across TypeScript and Python, why the architecture is split this way, and where to make edits safely to fix bugs or build new features.

---

## 1. Mandatory Workspace Rules (`AGENTS.md`)

Before writing a single line of code, follow these non-negotiable rules from [`AGENTS.md`](./AGENTS.md):

1. **TypeScript ONLY for new code**: All new UI widgets, tooling scripts, CLI utilities, and tests MUST be written in TypeScript (`.ts` / `.tsx`). Do **not** create new Python (`.py`) files. Existing Python modules in `src/` are strictly for maintenance and bug fixes while migrating incrementally to TypeScript.
2. **Zero Competitor Branding**: Never include third-party competitor product/brand names anywhere in code, comments, prompts, UI text, or docs. Keep upstream wire headers (`anthropic-version`), official API base URLs, and env keys intact inside provider transport modules only.
3. **Testing Isolation**: Keep all tests and verification harnesses inside [`Julius_Test/`](./Julius_Test/) or [`src/tui_ts/tests/`](./src/tui_ts/tests/) (existing Python unit suites live in `tests/`). Production code in `src/` must **never** import from `Julius_Test/`. Deleting `Julius_Test/` must never break Julius.
4. **Cursor & TUI Display Rules**: Keep the default pointer/solid block cursor (no stuck `I`-beam `cursor: text` surfaces), keep `ToolSummary` rendered above assistant messages, and keep raw JSON / thinking tags strictly inside the collapsible thinking panel.
5. **Direct HTTP Streaming APIs**: All LLM inference uses direct HTTP streaming (`src/providers/`). Playwright/browser code is only for web exploration and messaging transport.

---

## 2. High-Level Architecture & Why It Is Built This Way

Julius uses a **two-process split architecture**:

1. **Frontend Terminal UI (`TypeScript` + `Ink` / `React` in `src/tui_ts/`)**
   - Renders the interactive chat workspace, composer input, real-time streaming answer/thinking panels, confirmation prompts (`[Y] / [A] / [N] / [D]`), diff previews, status gauges, and modal pickers.
   - **Why TypeScript + Ink?** Complex real-time terminal state (streaming markdown, LaTeX normalization, virtualized scrollback, clean arrow/block cursor management, keyboard shortcuts like `Shift+Tab`, `Ctrl+O`, `Esc`) is dramatically faster, more responsive, and less buggy in React/Ink than Python TUI loops.
2. **Backend Agent Runtime (`Python` in `src/` via `src/bridge/agent_ipc.py`)**
   - Manages LLM HTTP streaming, multi-step reasoning (`WebAgent.run`), tool execution (`ActionExecutor`), OS sandboxing & policy checks, workspace snapshots/undo (`SQLite` ledger), context compaction, cost tracking, and connector loading.
   - **Why NDJSON IPC between them?** UI stays non-blocking at 60 FPS while Python handles async network streaming, parallel tool execution, and subprocess shells over `stdin`/`stdout` JSON lines (`NDJSON`).

### End-to-End Request Lifecycle

```text
  ./julius [flags]
     │
     ▼
  run_agent.py
     ├─ Checks if src/tui_ts/src/*.ts(x) is newer than src/tui_ts/dist/index.js
     │  (runs `npm run build` automatically if stale)
     └─ Spawns Node: src/tui_ts/dist/index.js
            │
            ├─► src/tui_ts/src/index.tsx (parses --model, --workspace, --accept, --setup)
            └─► src/tui_ts/src/App.tsx
                   │
                   └─► src/tui_ts/src/bridge/AgentBridge.ts
                          │  (spawns `.venv/bin/python -u src/bridge/agent_ipc.py`)
                          ▼  NDJSON over stdin / stdout
                       src/bridge/agent_ipc.py (AgentIPCServer)
                          │
                          ├─► Routes slash/control commands (/mode, /model, /compact, /clear, /context, /cost, /undo)
                          ├─► Handles `confirm_action` ([Y]/[A]/[N]) & `answer_question` futures
                          └─► Invokes WebAgent.run(task) in `src/web_agent.py`
                                 │
                                 ├─► Builds system prompt (`src/agent_prompts.py`)
                                 │   + workspace context (`src/context_injector.py`)
                                 │   + active runtime metadata + directory listing
                                 ├─► Streams LLM via `LLMRouter` (`src/providers/router.py`)
                                 │   └─► Emits `thought`, `stream`, `usage_update` events to TUI
                                 ├─► Parses JSON action(s) (`normalize_actions` / `extract_json_block`)
                                 ├─► Runs confirmation & outside-workspace gates
                                 └─► Calls `ActionExecutor.execute(...)` (`src/action_executor.py`)
                                        ├─► PolicyEngine (`src/policy/engine.py`)
                                        ├─► SandboxTierManager (`src/sandbox/tiers.py`)
                                        ├─► WorkspaceSandbox (`src/security/workspace_sandbox.py`)
                                        ├─► CommandPolicy (`src/security/command_policy.py`)
                                        └─► SecurityPolicy (`src/security_policy.py`)
```

---

## 3. Repository Directory & File Map

### Entrypoints & Launchers
- [`julius`](./julius) (macOS/Linux) / [`julius.cmd`](./julius.cmd) / [`julius.ps1`](./julius.ps1): Shell wrappers that locate the repo root (`JULIUS_REPO_ROOT`), activate `.venv`, and exec `run_agent.py "$@"`.
- [`run_agent.py`](./run_agent.py): CLI bootstrapper. Auto-rebuilds TypeScript TUI if stale, handles headless/legacy flags, and launches `node src/tui_ts/dist/index.js`.
- [`src/bridge/agent_ipc.py`](./src/bridge/agent_ipc.py): **`AgentIPCServer`** — the single bridge between the TUI and Python `WebAgent`. Handles initialization, model discovery/switching, `/context`, `/cost`, `/compact`, `/clear`, `confirm_action`, `set_mode`, and streaming event forwarding.

### TypeScript Frontend (`src/tui_ts/`)
- [`src/tui_ts/package.json`](./src/tui_ts/package.json): Build/test scripts (`build`, `typecheck`, `test`, `test:all`). Build output goes to `src/tui_ts/dist/`.
- [`src/tui_ts/src/index.tsx`](./src/tui_ts/src/index.tsx): CLI flag parser, terminal cursor setup, mounts `<App />`.
- [`src/tui_ts/src/App.tsx`](./src/tui_ts/src/App.tsx): Root application state, IPC event listener (`usage_update`, `confirm_action`, `ask_user_question`, `done`, `stream`, `thought`, `action`, `result`), slash command dispatcher, confirmation keyboard handler (`Y`/`A`/`N`/`D`), and layout.
- [`src/tui_ts/src/bridge/AgentBridge.ts`](./src/tui_ts/src/bridge/AgentBridge.ts): Spawns Python IPC subprocess, buffers NDJSON events, exposes `.submitPrompt()`, `.confirmAction()`, `.setMode()`, `.setModel()`, `.compact()`, `.clearSession()`.
- **Core UI Components (`src/tui_ts/src/components/`)**:
  - [`Composer.tsx`](./src/tui_ts/src/components/Composer.tsx): Prompt input box, file/@-mention autocomplete, slash command autocomplete, image attachment chips, and right-side turn output token badge.
  - [`StatusLine.tsx`](./src/tui_ts/src/components/StatusLine.tsx): Bottom bar showing permission mode badge (`build` / `auto` / `edit` / `plan` / `accept`), context window gauge (`contextTokens / maxContextTokens`), and active tool indicator.
  - [`ConfirmationDialog.tsx`](./src/tui_ts/src/components/ConfirmationDialog.tsx): Inline permission dialog (`[Y] Allow once  [A] Always allow  [N] Deny  [D] Expand diff`).
  - [`ToolSummary.tsx`](./src/tui_ts/src/components/ToolSummary.tsx): Collapsible step summary (`› Ran X steps · Y.Ys`) rendered above assistant responses.
  - [`AssistantMessage.tsx`](./src/tui_ts/src/components/AssistantMessage.tsx) & [`UserMessage.tsx`](./src/tui_ts/src/components/UserMessage.tsx): Markdown + LaTeX message rendering and diffs (`DiffViewer.tsx`).
  - **Modals (`src/tui_ts/src/components/modals/`)**: `ModelPickerModal.tsx`, `AgentPickerModal.tsx`, `DiffReviewModal.tsx`, `HelpModal.tsx`, `ActiveActionModal.tsx`.
- [`src/tui_ts/src/connectors/cli.ts`](./src/tui_ts/src/connectors/cli.ts): `julius` connector subcommands (`link`, `make`, `verify`, `unlink`, `list`, `search`, `update`, `enable`, `disable`).

### Python Core Runtime (`src/`)
- [`src/web_agent.py`](./src/web_agent.py): **`WebAgent`** — the agent loop (`run()`). Manages multi-step rolling messages, middle-turn & `/compact` compaction, token accounting (`context_tokens`, `turn_output_tokens`, `session_total_tokens`), read-file deduplication cache, batch/single confirmations, pre-edit snapshots/diffs, and live SSE event emission.
- [`src/action_executor.py`](./src/action_executor.py): **`ActionExecutor`** — executes all agent tools (`read_file`, `write_file`, `edit_file`, `multi_edit`, `delete_file`, `list_dir`, `search_files`, `glob`, `run_bash`, `git`, `web_search`, `fetch_url`, `verify_link`, `github_inspect`, `run_tests`, etc.), manages SQLite undo snapshots (`src/ledger.py`), and enforces the security/policy chain.
- [`src/agent_prompts.py`](./src/agent_prompts.py): Builds `get_compact_system_prompt()`, `SYSTEM_PROMPT`, `OBSERVATION_TEMPLATE`, and parses JSON tool blocks (`extract_json_block`, `normalize_actions`, `VALID_ACTIONS`).
- [`src/context_injector.py`](./src/context_injector.py): `build_workspace_context()` scans workspace markers (`package.json`, `pyproject.toml`, `.git`, `AGENTS.md`, `CODEBASE_GUIDE.md`, `.julius/creator.md`, `MEMORY.md`) to inject concise workspace awareness.
- [`src/agent_config.py`](./src/agent_config.py): `AgentConfig`, confirmation defaults (`needs_confirmation`), and connector locking/resolution.
- [`src/tools.py`](./src/tools.py): Tool schemas (`CORE_TOOL_SCHEMAS`, `DEFERRED_TOOL_SCHEMAS`) and deferred tool search (`resolve_tool_search`).
- **TUI State & Event Translator (`src/tui/`)**:
  - [`src/tui/state.py`](./src/tui/state.py): `SessionState` tracking live history, `context_tokens`, `turn_output_tokens`, `token_count`, `permission_mode`.
  - [`src/tui/event_bridge.py`](./src/tui/event_bridge.py): Converts internal `WebAgent` events into normalized IPC events consumed by the TypeScript UI.

### LLM Providers & Token Estimation (`src/providers/`)
- [`src/providers/router.py`](./src/providers/router.py): **`LLMRouter`**, `PricingCatalog`, `CircuitBreaker`, `estimate_text_tokens` (uses `tiktoken` if installed else calibrated subword heuristic), `estimate_messages_tokens`, `send_message`, `stream_with_resilience`, and `get_max_context_tokens`.
- [`src/providers/base.py`](./src/providers/base.py): Core datatypes (`ChatMessage`, `ChatRequest`, `TextDelta`, `ToolCallDelta`, `Usage`, `Finish`, `ProviderCapabilities`, `LLMProvider`).
- Transport implementations: [`openai_compat.py`](./src/providers/openai_compat.py), [`anthropic.py`](./src/providers/anthropic.py), [`nim.py`](./src/providers/nim.py), [`gemini.py`](./src/providers/gemini.py), [`ollama.py`](./src/providers/ollama.py), [`openai.py`](./src/providers/openai.py), [`deepseek.py`](./src/providers/deepseek.py), [`moonshot.py`](./src/providers/moonshot.py), [`xai.py`](./src/providers/xai.py), [`perplexity.py`](./src/providers/perplexity.py).

### Security, Sandboxing & Permissions
Permissions are intentionally defense-in-depth across four layers:
1. **`WebAgent` + `AgentIPCServer` Confirmation Layer**:
   - Decides when to pause and ask the user (`[Y] Allow once`, `[A] Always allow`, `[N] Deny`) via `self.config.needs_confirmation(action)` and `self._is_outside_workspace(action, args)`.
   - `--accept` (`accept` mode) grants host access (`_host_access_granted = True`, `user_role = "admin"`). In regular launches (`accept_mode_allowed = False`), `[A]` grants **session workspace auto-allow** (`_session_workspace_auto_allow = True`) or **scoped outside-workspace path grants** (`_session_outside_grants`) while keeping `mode = "auto"` so `--accept` cannot be escalated unintentionally.
2. **[`src/policy/engine.py`](./src/policy/engine.py) (`PolicyEngine`)**:
   - Evaluates role allow/deny/require_approval rules (`user`, `developer`, `admin`, `fs.write_outside_workspace`).
   - `ActionExecutor.execute(..., approved_by_human=...)` checks `approved_by_human`, `--accept` (`_host_access_allowed`), or active scoped grants (`_tier_manager.has_active_grant`) before rejecting interactively approved outside writes.
3. **[`src/sandbox/tiers.py`](./src/sandbox/tiers.py) (`SandboxTierManager`)**:
   - Manages Tier 0 (Read-only), Tier 1 (Workspace), Tier 2 (Docker), Tier 3 (Host reads) plus time-boxed scoped outside-workspace path grants (`grant_path_access`, `check_path_access`, `has_active_grant`) with hard-deny segments (`.ssh`, `.git/hooks`, credentials).
4. **[`src/security/workspace_sandbox.py`](./src/security/workspace_sandbox.py), [`src/security/command_policy.py`](./src/security/command_policy.py), [`src/security_policy.py`](./src/security_policy.py)**:
   - Symlink-safe path canonicalization (`os.path.realpath` + `commonpath`), dangerous shell command blocking (`rm -rf /`, pipe-to-shell, `sudo`), and environment variable sanitization.

---

## 4. Crucial Traps & Gotchas (Save Yourself 10 Turns of Debugging)

### Pitfall 1: NEVER set `PYTHONPATH=src/` and NEVER `import julius.*`
- Python code in this repository lives under **`src/`** (`from src.web_agent import WebAgent`, `from src.providers.router import LLMRouter`). There is **no** top-level `julius` package containing `providers/` or `web_agent/`.
- There **is** a directory [`src/types/`](./src/types/). If you put `src/` directly on `PYTHONPATH` (`PYTHONPATH=src`), Python imports `src/types/` instead of the Python standard library `types` module and immediately crashes!
- **Always run Python from the repo root** with `.venv/bin/python`:
  ```bash
  .venv/bin/python -m pytest Julius_Test/...
  .venv/bin/python -c "from src.web_agent import WebAgent; print('ok')"
  ```

### Pitfall 2: TypeScript Build Output (`src/tui_ts/dist/`)
- Running `./julius` launches the compiled bundle `src/tui_ts/dist/index.js`.
- If you edit `.ts` or `.tsx` files under `src/tui_ts/src/`, always run:
  ```bash
  npm --prefix src/tui_ts run typecheck && npm --prefix src/tui_ts run build
  ```

### Pitfall 3: `read_file` and `edit_file` Parameter Names
- `ActionExecutor.dispatch` supports BOTH native parameter names and aliases:
  - `read_file` & `Read`: accepts `path` / `file_path` / `file`, `start_line` & `end_line`, **or** `offset` & `limit`, plus `pages` (for `.pdf`, e.g., `"1-5"`). Note `WebAgent._check_read_file_cache` also normalizes `offset`/`limit`.
  - `edit_file` & `Edit`: accepts `path` / `file_path` / `file`, `old_text` / `old_string`, `new_text` / `new_string`, and `replace_all: true`.

### Pitfall 4: How Token Counting Works End-to-End
Two distinct numbers are shown in the TUI — **never mix them up**:
- **Bottom bar gauge (`StatusLine.tsx` -> `contextTokens / maxContextTokens`)**:
  - Measures the **current request's context size** (system prompt + rolling messages in this turn + current observation).
  - Updated at `step_num == 1` pre-flight (measured estimate before network wait, so Turn 2 doesn't briefly display Turn 1's large multi-step context before snapping to Turn 2's fresh prompt size!), then replaced by exact `usage.prompt_tokens` from provider streaming `_on_usage`, and measured across ALL `_rolling_messages` if a provider omits `usage.prompt_tokens` on fallback.
- **Composer badge (`Composer.tsx` -> `turnOutputTokens`)**:
  - Shows **output tokens generated in the current turn** (`completed_steps_output_tokens + current_step_output_tokens`).
  - Must reset to `0` whenever a prompt starts (including `/goal`, `/teamwork`, `/plan <arg>`, `/act <arg>`). When `turnOutputTokens === 0`, `Composer` must **not** fall back to cumulative `tokenCount` (`session_total_tokens`) — otherwise it flashes cumulative session tokens (e.g. `45K`) and abruptly converts to `7.5K` / `200` seconds later once streaming begins.
- **Cumulative session counter (`tokenCount` / `session_total_tokens`)**:
  - Used for `/cost` and session totals: `completed_steps_total + current_step_prompt + current_step_output` (each completed step adds `step_prompt + final_step_output` once, with zero double-counting of prior steps).

---

## 5. How-To Playbook: Fixing Bugs & Adding New Features

### A. Adding a New UI Feature or Slash Command
1. **UI component / modal**: Create a new `.tsx` file in `src/tui_ts/src/components/` (or `modals/`) and wire state in [`src/tui_ts/src/App.tsx`](./src/tui_ts/src/App.tsx).
2. **If it needs a backend command**:
   - Add suggestion metadata in [`src/tui_ts/src/components/CommandSuggestions.tsx`](./src/tui_ts/src/components/CommandSuggestions.tsx).
   - Add the command handler in `App.tsx` calling `bridge?.sendCommand({ action: 'your_cmd', ... })` (and add a helper method on [`AgentBridge.ts`](./src/tui_ts/src/bridge/AgentBridge.ts) if reusable).
   - Handle `elif action == "your_cmd":` in [`src/bridge/agent_ipc.py`](./src/bridge/agent_ipc.py) and reply via `send_ipc_message("system_report", ...)` or `"bridge_event"`.
3. **Verify**: Run `npm --prefix src/tui_ts run typecheck && npm --prefix src/tui_ts run build && npm --prefix src/tui_ts run test:all`.

### B. Adding a New Agent Tool
1. Implement the execution method on **`ActionExecutor`** in [`src/action_executor.py`](./src/action_executor.py) (use `self._resolve_path(path, mode="read"|"write")` for file paths and respect `self._check_plan_mode_restriction(...)` for mutating tools).
2. Register it in `ActionExecutor.execute()`'s `dispatch` map and canonical policy mapping (`canonical_to_policy` in [`src/action_executor.py`](./src/action_executor.py), plus allow rules in [`src/policy/engine.py`](./src/policy/engine.py) if needed).
3. Register the action name & schema in:
   - [`src/agent_prompts.py`](./src/agent_prompts.py) (`VALID_ACTIONS`, `normalize_actions`, and `get_compact_system_prompt()`).
   - [`src/tools.py`](./src/tools.py) (`CORE_TOOL_SCHEMAS` or `DEFERRED_TOOL_SCHEMAS`).
   - [`src/agent_config.py`](./src/agent_config.py) (`needs_confirmation` if destructive/host-level).
4. Add a TypeScript test in [`Julius_Test/`](./Julius_Test/).

### C. Adding or Debugging an LLM Provider
1. Implement `LLMProvider` (`stream`, `count_tokens`, `healthcheck`, `capabilities`) in `src/providers/` (or configure an OpenAI-compatible subclass using [`openai_compat.py`](./src/providers/openai_compat.py)). Ensure `Usage` emits cumulative per-request `prompt_tokens` and `completion_tokens` with accurate `is_estimated`.
2. Register the provider in [`src/providers/router.py`](./src/providers/router.py) (including context limit in `PricingCatalog` / `get_max_context_tokens` and pricing if applicable) and [`src/tui/components/modals/model_picker.py`](./src/tui/components/modals/model_picker.py) / [`src/tui_ts/src/components/modals/ModelPickerModal.tsx`](./src/tui_ts/src/components/modals/ModelPickerModal.tsx).

---

## 6. Essential Verification Commands

```bash
# TypeScript TUI: typecheck, compile dist/, run TUI test suite
npm --prefix src/tui_ts run typecheck
npm --prefix src/tui_ts run build
npm --prefix src/tui_ts run test:all

# Core brand hygiene, permission/security & token accounting integration tests
npx --prefix src/tui_ts tsx Julius_Test/verify_modules_1_to_5.ts

# Python unit & security suites
.venv/bin/pytest tests/test_action_executor_security.py tests/test_context_injector.py tests/test_permission_gate.py
```
