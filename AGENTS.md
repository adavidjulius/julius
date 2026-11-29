# Julius Workspace Guidelines

## Language Hierarchy & Development Priority (MANDATORY - TypeScript ONLY)
- **TypeScript ONLY**:
  - Whenever an agent writes or develops code in this repository, **TypeScript (`.ts` / `.tsx`) is the ONLY permitted language**.
  - Writing new Python code is STRICTLY FORBIDDEN.
  - All new user interface components, TUI widgets, frontend applications, tooling scripts, and interactive systems MUST be written in TypeScript.
  - Existing Python modules (`src/`, `.venv/`) are strictly frozen for legacy/maintenance only, pending incremental migration to TypeScript.
  - **Refactoring Exception (Structural Maintenance Only):** Structural decomposition of existing legacy Python monoliths in `src/` (and root entrypoints) into focused submodules is permitted strictly for maintenance and security hardening, provided zero net-new Python features are introduced and all new UI, tooling, and parity verification scripts remain TypeScript-only.

## Originality & Branding Hygiene (STRICT)
- **Zero Competitor Branding**:
  - NEVER insert, reference, or use third-party competitor names (specifically "Claude Code", "Claude", etc.) anywhere in code, comments, prompt templates, docstrings, commit messages, or UI components.
  - Julius is a 100% native, original AI agent system.

## Privacy, Piracy & Hardware Boundaries
- **Zero Piracy / Unauthorized Scraper Code**:
  - No tools, scripts, or extensions supporting music ripping, piracy (e.g. SpotiFLAC), or unauthorized content downloading may exist in this repository.
- **Hardware Isolation**:
  - No ad-hoc hardware forensic daemons (MediaTek BROM/Oppo A16/A56, Rockchip P200, iPad WebSocket servers).
  - Domain-specific tools (e.g. CAD/DXF generators) belong exclusively in self-contained Agent Skills (`.agents/skills/cad/`).

## Cursor & Visual Standards
- **Normal Cursor Enforcement**:
  - The cursor must ALWAYS remain a **normal arrow pointer** (`cursor: default`, escape sequence `\e]22;default\a`) and a **standard solid block text cursor** (`\e[2 q`).
  - Never allow the cursor to get stuck in an `I`-beam / text-selection shape (`cursor: text` is strictly forbidden across general window surfaces).
- **TUI & Display Standards**:
  - `ToolSummary` (`› Ran X steps · Y.Ys`) must always be rendered ABOVE the assistant's response message in conversation areas.
  - Thinking panel processes must stay strictly inside their designated collapsible indicators and never leak raw JSON, thinking tags, or markdown backticks into assistant messages.

## Core Development & Testing Rules
- **Testing Isolation**:
  - All test programs, experimental verification scripts, and test runners must reside in `Julius_Test/`.
  - The core application (`src/`, CLI, TUI, entrypoints) must never import from or depend on `Julius_Test/`.
  - Deleting `Julius_Test/` must never break the main program under any circumstances.
  - Production code logic, bug fixes, and features must be integrated directly into `src/` (main code).

## Model Architecture & Direct API Standard
- All LLM model inference runs via direct HTTP streaming APIs (Ollama HTTP, official Cloud APIs).
- Zero browser scraping or browser subprocesses are permitted for model fetching.
- Browser engines (Playwright) are reserved exclusively for agent web exploration tools (`src/browser/`) and WhatsApp messaging transport.
