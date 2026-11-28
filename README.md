<div align="center">
  <img src="assets/branding/logo.svg" alt="Julius Logo" width="128" />
  <h1>Julius</h1>
  <p>
    <b>Autonomous AI Agent & Systems Engineering Copilot</b><br>
    <i>Tactile TypeScript TUI · Direct 550B Streaming API · Sandboxed Execution Engine · Multi-Tier Memory</i>
  </p>

  <p>
    <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-blue.svg?style=flat-square" alt="License: MIT"></a>
    <img src="https://img.shields.io/badge/Language-TypeScript%20%7C%20Python-3178C6.svg?style=flat-square" alt="TypeScript and Python">
    <img src="https://img.shields.io/badge/Python-3.11%2B-blue.svg?style=flat-square" alt="Python 3.11+">
    <img src="https://img.shields.io/badge/Default%20Model-Nemotron%20550B%20(Free%20NIM)-76B900.svg?style=flat-square" alt="Nemotron 550B Free NIM">
  </p>

  <br>

  <img src="assets/demo.gif" alt="Julius Demo" width="100%" />
</div>

---

## Overview

Julius is an open-source autonomous AI system and coding copilot built for deep reasoning, tactile terminal responsiveness, and safe autonomous task execution.

Unlike conventional chat wrappers, Julius features a high-performance **TypeScript terminal interface (TUI)** built on React 18 and Ink 5, connects **100% directly to streaming HTTP inference APIs** (featuring free Nemotron 550B reasoning via NVIDIA Build NIM out of the box), maintains a **6-tier hierarchical memory engine and AST Project Knowledge Base (PKB)**, and executes tools inside a **cryptographic sandbox ledger** with interactive diff reviews and instant rollback capabilities.

---

## Key Capabilities

- **Direct Streaming API Architecture**: Pure HTTP streaming with sub-millisecond response latency. Runs on NVIDIA Build NIM Nemotron 550B (`nvidia/nemotron-3-ultra-550b-a55b`) with automatic sliding-window rate limiting (40 RPM, 1.5s spacing, exponential backoff). Also supports Anthropic, OpenAI, DeepSeek, Google AI, xAI, and local offline Ollama endpoints.
- **Tactile TypeScript TUI**: High-speed terminal user interface (`src/tui_ts/`) built with React and Ink. Features syntax highlighting, quiet collapsible thinking indicators, fluid transcript inspection (`Ctrl+O`), and strict cursor hygiene (solid block cursor and standard arrow pointer).
- **First-Class Planning & Swarm Coordination**: Dedicated commands (`/goal`, `/plan`, `/teamwork`) to formulate verified blueprints and delegate tasks before touching files.
- **Interactive Diff Review & Undo**: File mutations are recorded in a workspace transaction ledger with full rollback (`/undo`) and visual side-by-side diff inspection (`Ctrl+D`, `/diff`).
- **Real-Time ASCII Diagnostics & Context Telemetry**: Built-in system health inspection (`/doctor`) and contextual token distribution gauges (`/context`) formatted in clean terminal dot-typography.
- **Zero-Trust Security Sandbox**: Path allowlists, confirmation gates for destructive actions, and command audit trails.

---

## Quick Start

### 1. Clone the Repository

**Public Clone:**
```bash
git clone https://github.com/adavidjulius/julius.git
cd julius
```

**Private Repository Clone (with Personal Access Token):**
```bash
# Option A: HTTPS with GITHUB_TOKEN
git clone https://$GITHUB_TOKEN@github.com/adavidjulius/julius.git
cd julius

# Option B: SSH
git clone git@github.com:adavidjulius/julius.git
cd julius

# Option C: GitHub CLI
gh repo clone adavidjulius/julius
cd julius
```

### 2. Run the Native One-Command Installer

Julius provisions an isolated runtime environment (`.venv/`), compiles the TypeScript TUI, registers `julius` globally in your `PATH`, and launches the interactive setup wizard automatically.

**macOS & Linux:**
```bash
bash install.sh
```

**Windows (PowerShell / CMD):**
```powershell
.\setup.bat
# Or in PowerShell (bypasses execution policy / Mark-of-the-Web on ZIP downloads):
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

*Alternatively, run `.\setup.bat` (Windows CMD) or the cross-platform Python installer:*
```bash
python install.py
```

### 3. Configure API Credentials

During installation, the interactive Setup Wizard (`julius --setup`) prompts for your AI provider and saves your API key locally to `.env` and `~/.julius/.env`. You can also configure `.env` manually:

```env
# Free API key from https://build.nvidia.com
NVIDIA_API_KEY=your_api_key_here
```

### 4. Launch Julius

```bash
# Launch from any directory (global PATH command)
julius

# Re-run interactive setup wizard anytime
julius --setup
```

---

## Supported AI Providers

Julius connects directly to REST streaming APIs with circuit breakers and fallback management:

| Provider | Default Model | Environment Variable | Notes |
|:---|:---|:---|:---|
| **NVIDIA NIM (Default)** | `nvidia/nemotron-3-ultra-550b-a55b` | `NVIDIA_API_KEY` | Free 550B reasoning credits at build.nvidia.com |
| **Anthropic** | Anthropic API Models | `ANTHROPIC_API_KEY` | Full thinking & tool streaming support |
| **OpenAI** | `gpt-4o` | `OPENAI_API_KEY` | Native function calling & structured outputs |
| **DeepSeek** | `deepseek-chat` / `deepseek-reasoner` | `DEEPSEEK_API_KEY` | High-efficiency deep reasoning |
| **Google AI** | Dynamic API model discovery | `GEMINI_API_KEY` | Multimodal perception & large context window |
| **xAI** | `grok-2` | `XAI_API_KEY` | Real-time knowledge inference |
| **Ollama** | `llama3.1:8b` (configurable) | *None (Local)* | Offline local execution at `http://localhost:11434` |

Switch providers at any time inside the TUI by pressing `F2` or typing `/model <name>`.

---

## Operating Modes

Julius supports safe interactive operating modes cycled via `Shift+Tab`, plus an explicit CLI-only full-access mode (`julius --accept`):

1. **Manual**: Step-by-step confirmation mode. Prompts before executing tool writes or terminal commands.
2. **Auto**: Balanced autonomous operation inside the active workspace. Executes tools and solves multi-step tasks with confirmations on destructive actions.
3. **Edit**: Code development mode. Focused on precise file editing and diff generation.
4. **Plan**: Read-only planning mode. Analyzes repository code, performs research, and outputs a step-by-step blueprint without altering files.
5. **Accept (`julius --accept`)**: Explicit CLI-only full-access mode. Must be enabled at launch via `julius --accept` and cannot be toggled on from inside normal `Shift+Tab` sessions.

---

## Keyboard Shortcuts

| Shortcut | Description |
|:---|:---|
| `Ctrl+O` / `Ctrl+T` | Toggle thinking panel and execution steps (Transcript Mode) |
| `Ctrl+Y` | Copy last assistant response to clipboard |
| `Ctrl+L` | Clear screen and redraw terminal buffer cleanly |
| `Ctrl+C` / `Esc` | Interrupt active task, cancel running subprocess, or dismiss modal |
| `F2` | Open active model picker modal |
| `Ctrl+D` | Open workspace diff review modal |
| `Shift+Tab` | Cycle safe operating modes (Manual -> Auto -> Edit -> Plan) |
| `PageUp` / `PageDown` | Scroll conversation viewport up / down |
| `Home` / `End` | Jump to top / bottom of conversation |
| `Up` / `Down` Arrow | Navigate open `/` command menu or cycle through composer prompt history |
| `Left` / `Right` Arrow | Move prompt text cursor |
| `Ctrl+A` / `Ctrl+E` | Jump cursor to start / end of input line |
| `Ctrl+U` | Clear prompt input buffer |
| `Option+Delete` / `Ctrl+W` | Delete word behind cursor |
| `Tab` | Autocomplete slash command in composer |
| `Enter` | Submit prompt (pasted multiline text is reviewed before submit) |

---

## Slash Commands

Type `/` in the prompt composer to trigger auto-suggestions:

- `/help` (`/h`, `/?`): Display keyboard shortcuts and user command guide.
- `/goal <objective>` (`/g`): Set, inspect, or refine current project objective.
- `/plan <task>` (`/p`, `/pl`): Formulate structured implementation plan without modifying files.
- `/teamwork <task>` (`/tw`, `/team`): Coordinate multi-agent teamwork subagents for specialized workflows.
- `/act <task>`: Execute autonomous task directly.
- `/model [name]` (`/m`): Switch active reasoning model or open F2 selector.
- `/diff` (`/d`, `/changes`): Review file modifications in workspace ledger.
- `/doctor` (`/doc`): Run comprehensive ASCII diagnostic report on environment, runtime, and keys.
- `/context` (`/ctx`): Display workspace context, memory telemetry, and token usage gauges.
- `/cost`: Display session token usage and estimated cost.
- `/compact`: Compress conversation history to reclaim context window.
- `/status` (`/vitals`): Inspect system vitals, CPU, RAM, and disk storage.
- `/alerts`: Review proactive background daemon warnings and alerts.
- `/undo` (`/u`): Rollback last file modifications from workspace ledger.
- `/clear` (`/new`, `/reset`): Reset conversation and launch fresh session.
- `/theme`: Toggle dark / light visual theme.
- `/exit` (`/quit`, `/q`): Close Julius terminal session safely.

---

## CLI Utilities & Options

### Native Launcher: `./julius`
Runs Julius inside the project's virtual environment with isolated runtime paths:
```bash
./julius
./julius "doctor"
./julius --provider deepseek "Refactor src/router.py"
```

### Python Runner: `python run_agent.py`
Supported arguments:
```bash
python run_agent.py [task] [options]

Options:
  --version             Show Julius version and exit.
  -p, --provider PROV   Select LLM provider (nvidia, anthropic, openai, deepseek, gemini, xai, ollama).
  -m, --max-steps N     Maximum execution steps per task (0 for unlimited).
  --mode MODE           Agent mode: Autonomous, Supervised, Manual.
  -y, --no-confirm      Run autonomously without interactive confirmations.
  -v, --verbose         Enable verbose trace logging.
  --ts                  Force TypeScript React Ink TUI.
  --setup               Launch interactive first-run configuration wizard.
  --headless            Run browser automation invisibly.
```

---

## Architecture & Code Layout

```text
Julius/
├── .github/                 # GitHub Actions workflows and CI automation
├── assets/                  # Brand typography, logos, and vector assets
├── config/                  # Default agent configurations and security policies
├── docs/                    # Architectural specifications and design tokens
├── scripts/                 # System verification scripts and utilities
├── src/                     # Core Python agent engine
│   ├── action_executor.py   # Tool execution engine and action dispatch
│   ├── agent_config.py      # Runtime configuration, actions & providers
│   ├── bridge/              # Stdio JSON-RPC bridge and IPC daemon
│   ├── browser/             # Sandboxed browser automation (Playwright)
│   ├── cli/                 # CLI entrypoints, setup wizard, doctor
│   ├── memory/              # 6-tier hierarchical memory & session stores
│   ├── pkb/                 # Project Knowledge Base AST symbol graph
│   ├── providers/           # Direct HTTP REST streaming adapters (NVIDIA, Anthropic, OpenAI, etc.)
│   ├── security/            # Cryptographic audit ledger & safety guardrails
│   ├── tools/               # Autonomous OS tools (filesystem, shell, search)
│   ├── tui_ts/              # High-performance React Ink TypeScript Terminal UI
│   │   ├── package.json     # Node.js dependencies and build scripts
│   │   ├── tsconfig.json    # TypeScript compiler configuration
│   │   ├── src/             # React Ink components and application state
│   │   │   ├── App.tsx      # Main application state and event loop
│   │   │   ├── bridge/      # Stdio IPC client bridge
│   │   │   ├── components/  # Composer, VirtualConversationView, StatusLine, Modals
│   │   │   ├── theme/       # Antique gold / obsidian design tokens
│   │   │   └── types.ts     # TypeScript interface definitions
│   │   └── tests/           # TUI simulation and parity test suite
│   └── web_agent.py         # Autonomous agent core execution loop
├── tests/                   # Automated pytest suite
├── .env.example             # Clean environment configuration template
├── .gitignore               # Comprehensive production git exclusions
├── install.sh               # Native Linux and macOS installer
├── install.ps1              # Native Windows PowerShell installer
├── install.py               # Universal cross-platform Python installer
├── julius                   # Primary bash CLI launcher wrapper
├── LICENSE                  # MIT License
├── pyproject.toml           # Python package metadata and dependencies
└── run_agent.py             # Agent CLI entrypoint and runner
```

---

## Security & Sandboxing

- **Cryptographic Audit Ledger**: Every file modification and executed command is recorded with SHA-256 integrity hashes in `.julius/ledger.db`.
- **Path Isolation**: Operations are confined strictly within the project workspace unless explicitly permitted.
- **Rollback Safety**: File edits can be reviewed via `/diff` and rolled back using `/undo`.
- **Zero Competitor Telemetry**: All LLM communications occur directly between the client machine and the configured provider endpoint over encrypted HTTPS.

---

## License

Julius is open-source software licensed under the [MIT License](LICENSE).  
Copyright (c) 2026 Julius Contributors.
