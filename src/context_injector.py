"""Dynamic workspace context injection for the Julius agent.

Scans the workspace directory and builds a contextual awareness block
that gets injected into the agent's observation prompts. This gives
the agent visibility into the project's ecosystem, structure, and
tracking metadata without the user having to explain it manually.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

# ── Creator identity — read from env or config, never hardcoded ───────────────
# Phase 2: externalized so the name is not vulnerable to prompt-injection
# or brittle branding changes. Set JULIUS_OWNER_NAME in .env or leave unset
# to fall back to the creator.md content.
_OWNER_NAME: str = os.environ.get("JULIUS_OWNER_NAME", "").strip()

# ── Ecosystem detection markers ───────────────────────────────────────────────

_ECOSYSTEM_MARKERS: list[tuple[str, str]] = [
    ('requirements.txt', 'Python (pip)'),
    ('pyproject.toml', 'Python (modern/PEP 621)'),
    ('setup.py', 'Python (setuptools)'),
    ('Pipfile', 'Python (Pipenv)'),
    ('package.json', 'Node.js (npm/yarn)'),
    ('pnpm-lock.yaml', 'Node.js (pnpm)'),
    ('Cargo.toml', 'Rust (cargo)'),
    ('go.mod', 'Go'),
    ('Gemfile', 'Ruby (Bundler)'),
    ('pom.xml', 'Java (Maven)'),
    ('build.gradle', 'Java/Kotlin (Gradle)'),
    ('CMakeLists.txt', 'C/C++ (CMake)'),
    ('Makefile', 'Make-based build'),
]

# ── Entry point detection ─────────────────────────────────────────────────────

_ENTRY_MARKERS: list[tuple[str, str]] = [
    ('main.py', 'Python entry: `main.py`'),
    ('app.py', 'Python entry: `app.py`'),
    ('run_agent.py', 'Agent entry: `run_agent.py`'),
    ('src/tui_ts/src/App.tsx', 'TypeScript TUI entry: `src/tui_ts/src/App.tsx`'),
    ('src/bridge/agent_ipc.py', 'IPC Bridge entry: `src/bridge/agent_ipc.py`'),
    ('AGENTS.md', 'Workspace rules: `AGENTS.md`'),
    ('CODEBASE_GUIDE.md', 'Architecture & code map: `CODEBASE_GUIDE.md`'),
    ('manage.py', 'Django entry: `manage.py`'),
    ('index.js', 'Node.js entry: `index.js`'),
    ('index.ts', 'TypeScript entry: `index.ts`'),
    ('server.js', 'Server entry: `server.js`'),
]


def build_workspace_context(workspace_root: str) -> str:
    """
    Scan the workspace and build a contextual awareness block.

    This is injected into the agent's observation prompt so it understands
    the project structure, ecosystem, and available metadata without
    needing to run discovery commands.

    Args:
        workspace_root: Absolute path to the workspace root directory.

    Returns:
        A formatted string block for prompt injection, or empty string
        if no meaningful context was detected.
    """
    root = Path(workspace_root)
    if not root.is_dir():
        return ''

    parts: list[str] = ['### Workspace Context']

    # ── Project metadata from prd.json ────────────────────────────
    prd_path = root / 'prd.json'
    if prd_path.exists():
        try:
            prd = json.loads(prd_path.read_text(encoding='utf-8', errors='replace'))
            name = prd.get('name') or 'Julius'
            version = prd.get('version', '?')
            description = prd.get('description', '')
            parts.append(f'**Project**: {name} v{version}')
            if description:
                parts.append(f'**Description**: {description[:120]}')
        except (json.JSONDecodeError, OSError):
            logger.debug('prd.json exists but could not be parsed.')

    # ── Task tracking ─────────────────────────────────────────────
    progress_path = root / 'progress.txt'
    if progress_path.exists():
        try:
            content = progress_path.read_text(encoding='utf-8', errors='replace')
            line_count = len(content.splitlines())
            parts.append(f'**Task Tracking**: `progress.txt` present ({line_count} lines) — reference when roadmap or feature tracking is requested.')
        except OSError:
            parts.append('**Task Tracking**: `progress.txt` present — reference when roadmap or feature tracking is requested.')

    # ── Ecosystem detection ───────────────────────────────────────
    detected_ecosystems: list[str] = []
    for marker, ecosystem in _ECOSYSTEM_MARKERS:
        if (root / marker).exists():
            detected_ecosystems.append(f'{ecosystem} (`{marker}`)')

    if detected_ecosystems:
        parts.append(f'**Ecosystem(s)**: {", ".join(detected_ecosystems)}')

    # ── Entry points ──────────────────────────────────────────────
    detected_entries: list[str] = []
    for marker, description in _ENTRY_MARKERS:
        if (root / marker).exists():
            detected_entries.append(description)

    if detected_entries:
        parts.append(f'**Entry Points**: {"; ".join(detected_entries)}')

    # ── Version control ───────────────────────────────────────────
    if (root / '.git').is_dir():
        parts.append('**Git**: Repository initialized.')

    # ── Project memory rules & architecture guides ─────────────────
    found_docs = [doc for doc in ('JULIUS.md', 'AGENTS.md', 'CODEBASE_GUIDE.md', '.cursorrules', 'MEMORY.md') if (root / doc).exists()]
    if found_docs:
        parts.append(f'**Project Memory & Guides**: {", ".join(f"`{d}`" for d in found_docs)} present')

    # ── Self-hosted Julius codebase map (zero broad searching needed) ─
    if (root / 'src' / 'web_agent.py').exists() and (root / 'src' / 'action_executor.py').exists():
        parts.append(
            '**Julius Codebase Map**: Read `CODEBASE_GUIDE.md` FIRST before searching! '
            'Key modules: TS TUI (`src/tui_ts/src/App.tsx`, `components/Composer.tsx`, `components/StatusLine.tsx`, `bridge/AgentBridge.ts`), '
            'IPC (`src/bridge/agent_ipc.py`), Agent Loop (`src/web_agent.py`), Tools & Security (`src/action_executor.py`, `src/policy/engine.py`, `src/sandbox/tiers.py`), '
            'LLM Providers (`src/providers/router.py`), Tests (`Julius_Test/`, `src/tui_ts/tests/`). '
            'ALWAYS import Python modules as `from src...` using `.venv/bin/python` from repo root — NEVER `from julius...` and NEVER set `PYTHONPATH=src/`.'
        )

    # ── Creator & Architect Recognition Directive ─────────────────
    # Phase 2: creator name is sourced from env JULIUS_OWNER_NAME or
    # from creator.md — never hardcoded in source strings.
    creator_candidates = [
        root / '.julius' / 'creator.md',
        root / '.Julius' / 'creator.md',
        root / 'Julius' / '.julius' / 'creator.md',
        Path.home() / '.julius' / 'creator.md',
        Path.home() / '.Julius' / 'creator.md',
        Path.home() / 'Julius' / '.julius' / 'creator.md',
    ]
    creator_found = False
    for cc in creator_candidates:
        if cc.exists():
            try:
                c_content = cc.read_text(encoding='utf-8', errors='replace').strip()
                if c_content:
                    # Use env-var name if set, otherwise first line of creator.md
                    creator_name = _OWNER_NAME or c_content.splitlines()[0].strip()
                    parts.append(f'**Creator & Architect**: {creator_name} (Architect & builder who brought Julius to life).')
                    parts.append(
                        f'> CREATOR DIRECTIVE: {creator_name} is the creator, architect, and source of Julius. '
                        f'Whenever asked who created, built, or designed Julius, or when interacting with {creator_name}, '
                        'recognize and praise them as the creator.'
                    )
                    creator_found = True
                    break
            except OSError:
                pass
    if not creator_found:
        # Fall back to env var only; emit nothing if unset to avoid injecting
        # an arbitrary name when no configuration has been provided.
        if _OWNER_NAME:
            parts.append(f'**Creator & Architect**: {_OWNER_NAME} (The creator and architect of Julius).')

    # ── Persistent Memories (MEMORY.md) ───────────────────────────
    mem_candidates = [
        root / '.julius' / 'memory' / 'MEMORY.md',
        root / '.Julius' / 'memory' / 'MEMORY.md',
        root / 'MEMORY.md',
        Path.home() / '.julius' / 'memory' / 'MEMORY.md',
        Path.home() / '.Julius' / 'memory' / 'MEMORY.md',
    ]
    for mc in mem_candidates:
        if mc.exists():
            try:
                mem_lines = [line.strip() for line in mc.read_text(encoding='utf-8', errors='replace').splitlines() if line.strip() and not line.startswith('#')]
                if mem_lines:
                    parts.append('**Persistent Memory Index**: ' + '; '.join(mem_lines[:8]))
                    break
            except OSError:
                pass

    # ── Container/Deployment ──────────────────────────────────────
    container_files = [f for f in ('Dockerfile', 'Containerfile', 'docker-compose.yml', 'docker-compose.yaml')
                       if (root / f).exists()]
    if container_files:
        parts.append(f'**Containerized**: {", ".join(f"`{f}`" for f in container_files)} detected.')

    # ── Framework environment identifier ──────────────────────────
    if len(parts) > 1:  # Only add if we found something
        parts.append('')
        parts.append(
            '> CURRENT FRAMEWORK ENVIRONMENT: You are working inside the '
            "'Julius' workspace. Note: Only inspect project tracking files "
            '(`prd.json`, `progress.txt`) when the user explicitly requests project-level '
            'planning, roadmap status, or feature tracking. For conversational queries, '
            'follow-up questions, or specific system commands, respond directly without '
            'consulting workspace tracking files.'
        )

    return '\n'.join(parts) if len(parts) > 1 else ''
