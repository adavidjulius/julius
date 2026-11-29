---
name: connector-maker
description: Turn any GitHub repository, local project folder, CLI tool, or single script file into a verified, production-grade Julius connector (provider, tool, mcp, skill, or bundle) and link it into Julius via julius link. Trigger whenever the user shares a GitHub URL, repo, tool, or file and asks to make it a connector, wrap it for Julius, connect it to Julius, or publish it to julius-connector.
compatibility: "Julius Workspace, Node.js 20+, TypeScript"
license: MIT
---

# Universal Connector Maker

Convert **any** GitHub repository, local folder, or single script file into an isolated, schema-valid, smoke-tested Julius connector package without modifying a single line of Julius core (`src/`).

## Hard Rules (Never Violate)

1. **Zero Core Edits**: NEVER hardcode connector names, ports, URLs, or wrapper logic inside `Julius/src/`. Everything lives inside the generated connector package and attaches through `julius link`.
2. **TypeScript Only for Generated Bridges**: Any generated worker (`src/worker.ts`) or helper MUST be written in TypeScript using [references/worker-template.ts](references/worker-template.ts) with erasable TypeScript syntax (`interface`, `type`, `import type`; no `enum` or constructor parameter properties) so it runs seamlessly under both Node's native TypeScript execution and Julius's bundled `tsx` loader.
3. **Zero-Code First**: If the target already exposes an AI HTTP protocol (`anthropic-messages`, `openai-compat`, `ollama`) or MCP server interface, build a **pure declarative `connector.json`** with ZERO custom wrapper code.
4. **Never Link Unverified Code**: You MUST run `scripts/smoke-test.ts` and get exit code `0` before running `julius link`.
5. **Security & Transparency**:
   - Execute all commands via `argv` arrays (`shell: false`). Reject shell metacharacters (`;`, `&`, `|`, `` ` ``, `$`, `<`, `>`, `(`, `)`).
   - Never write real API keys, tokens, or credentials into `connector.json` or worker files (declare env var names in `permissions.env_vars` / `api_key_env`).
   - Surface any upstream Terms-of-Service, unofficial-API, account-risk, or licensing warnings in `connector.json`'s `notice` field so the Trust Card displays them honestly.
   - Maintain strict Julius branding hygiene in generated code, comments, and docs.

---

## Script Execution Note

Run the TypeScript helper scripts directly on Node 22.18+ LTS / 23.6+ (or with `--experimental-strip-types` on Node 22.6–22.17, or Julius's bundled `tsx` loader on Node 20+):

```bash
# Node 22.18+ LTS / 23.6+ / 24+ / 26+
node .agents/skills/connector-maker/scripts/<script>.ts ...

# Node 22.6–22.17
node --experimental-strip-types .agents/skills/connector-maker/scripts/<script>.ts ...

# Node 20+ fallback using Julius's bundled tsx loader
node --import ./src/tui_ts/node_modules/tsx/dist/esm/index.mjs .agents/skills/connector-maker/scripts/<script>.ts ...
```

---

## 5-Stage Pipeline

### Stage 1: Safe Isolated Inspection (Never Guess from Memory)

Run the deterministic inspector on the user's GitHub URL, directory, or file:

```bash
node .agents/skills/connector-maker/scripts/inspect-target.ts "<github-url-or-local-path>"
```

- GitHub URLs are shallow-cloned (`git clone --depth 1`) into `/tmp/julius-connector-build/<slug>-<hex>` so the active workspace stays untouched.
- Local directories and single files are inspected in place without moving user files.
- The script outputs a structured JSON blueprint (`slug`, `detected_kind`, `protocol_hint`, `http_routes`, `detected_port`, `mcp_detected`, `runtime`, `entrypoints`, `cli_bins`, `cli_flags`, `env_vars`, `license`, `warnings`, `top_files`).

After running `inspect-target.ts`, read key files inside `staging_source` (`README.md`, `package.json` / `pyproject.toml`, and main server or CLI entrypoints) to verify exact endpoints, ports, models, CLI flags, and setup prerequisites.

### Stage 2: Classify Using the 4-Path Matrix (Zero-Code First)

Pick the simplest matching path from the table below:

| Detected Signature | Chosen `kind` | What You Generate | Examples |
| --- | --- | --- | --- |
| Exposes HTTP `/v1/messages`, `/v1/chat/completions`, `/v1/models`, `/api/chat`, or `/api/tags` | **`provider`** | **Zero code** — pure `connector.json` targeting `anthropic-messages`, `openai-compat`, or `ollama` + optional `lifecycle` | Local AI proxies, LiteLLM, LM Studio, vLLM, Ollama |
| Imports MCP SDK (`@modelcontextprotocol/sdk`, `fastmcp`, `mcp`) or defines an MCP server entry | **`mcp`** | **Zero code** — pure `connector.json` wired via `capabilities.mcp` to `src/mcp/bridge.py` | GitHub MCP, Playwright MCP, Postgres MCP |
| Single script file, CLI tool, web scraper, or library with no AI HTTP or MCP interface | **`bundle`** (`tools` + `worker` + `skill`) | `connector.json` + thin `src/worker.ts` (from [references/worker-template.ts](references/worker-template.ts)) invoking the CLI/script/lib with `shell: false` + `SKILL.md` | Scrapers, PDF converters, standalone `.ts`/`.py`/`.sh` tools |
| Documentation, rules, checklists, or prompt playbooks only | **`skill`** | `connector.json` + `SKILL.md` loaded lazily by `src/skills/context_loader.py` | Style guides, domain playbooks, workflows |

> Use `kind: "tool"` only when a worker tool needs no `SKILL.md` guidance; otherwise prefer `kind: "bundle"` so Julius gets both `link.<id>.<tool>` schemas and progressive `SKILL.md` instructions.

### Stage 3: Build the Self-Contained Package in Staging

Write all package files into an isolated staging directory `/tmp/julius-connector-pkg/<id>/` (strictly following [references/connector-contract.md](references/connector-contract.md)):

- `connector.json` — complete Schema v1.0 manifest (`schema_version`, `id`, `display_name`, `version`, `kind`, `description`, `trust_tier`, `permissions`, `install`, `capabilities`, plus `aliases`, `tags`, `homepage`, and `notice` when applicable).
- `SKILL.md` — concise usage guide teaching Julius *when* and *how* to call the connector (required for `skill`, strongly recommended for `bundle`).
- `src/worker.ts` (and `package.json` only if third-party npm packages are needed) — for `tool` / `bundle`. If using only Node built-ins (`node:*`), omit `package.json` and `bootstrap_cmd` so linking is instant.
- `vendor/<file>` — when wrapping a standalone local script file (e.g., `./scrape_prices.py`), copy it into `vendor/` inside the package and list `vendor/<file>` in `install.files` so the installed connector is self-contained and SHA-256 locked (only reference a workspace path directly if the user explicitly asks for live-edited linkage).

Double-check that **every** deliverable file inside `/tmp/julius-connector-pkg/<id>/` is explicitly listed in `install.files` (and never list `node_modules/`). Keep packages lean within Schema v1.0 budgets (`<= 250 KB` total install size, `<= 2,000` tokens for `capabilities.tools`, `<= 12 KB` for `SKILL.md` starting with `---` YAML frontmatter). You can also inspect the machine-readable spec in `adavidjulius/julius-connector/llms.txt` or generate a baseline with `julius make <target>`!

### Stage 4: Mandatory Self-Verification Gate (`smoke-test.ts`)

Run the smoke-tester before linking:

```bash
node .agents/skills/connector-maker/scripts/smoke-test.ts "/tmp/julius-connector-pkg/<id>"
```

It enforces:
- Full Schema v1.0 validation matching `src/tui_ts/src/connectors/schema.ts`
- File existence & path-traversal containment checks for every entry in `install.files` and `capabilities.skill.path`
- Shell metacharacter rejection on all `argv` arrays, secret-leak scanning across package files, and `shell: false` enforcement on generated workers
- Live protocol handshake:
  - `tool` / `bundle`: spawns `src/worker.ts`, verifies `ping`, `list_tools` (matching all declared `capabilities.tools`), and clean `shutdown` exit `0`
  - `mcp`: runs MCP JSON-RPC `initialize` + `notifications/initialized` + `tools/list` when binary and required env vars are present (or reports `needs_user_setup`)
  - `provider`: verifies `lifecycle.start_command` binary availability and probes the endpoint (`live_online`, `offline_binary_found`, or `offline_needs_user_setup`)
  - `skill`: verifies readable non-empty markdown entrypoint

If `smoke-test.ts` exits non-zero, read the exact diagnostic output, fix `/tmp/julius-connector-pkg/<id>/`, and re-run `smoke-test.ts` (up to 3 self-heal loops). **Never run `julius link` until `smoke-test.ts` exits `0`.**

### Stage 5: Atomic Link, Hot-Reload & Cleanup

Link the verified staging directory into Julius (`~/.julius/connectors/packages/<id>/`):

```bash
# Non-interactive automated link after smoke test passes (or omit -y for interactive CLI prompt)
julius link "/tmp/julius-connector-pkg/<id>" -y
```

Inside an interactive Julius TUI session, `/link /tmp/julius-connector-pkg/<id>` displays the interactive Trust Card and immediately triggers `reloadConnectors()`. Running `julius link` atomically installs the package, pins SHA-256 digests in `~/.julius/connectors/lock.json`, updates `installed.json` (which Julius hot-reloads via stat-cached reads), and exposes the new provider models (`link:<id>/<model>`) or tools (`link.<id>.<tool>` / `mcp.<id>.<tool>`).

### Stage 6: Mandatory Live Registration Verification (Required Before Reporting Success)

NEVER manually copy files directly into `~/.julius/connectors/<id>/` bypassing `julius link`; always install through `julius link "/tmp/julius-connector-pkg/<id>" -y`. Before reporting completion to the user, verify Julius actually loads and surfaces the linked connector:

```bash
# For provider / bundle connectors: verify live model discovery
python3 -c "import asyncio; from src.bridge.agent_ipc import AgentIPCServer; s = AgentIPCServer('.'); ms = asyncio.run(s.get_available_models()); print('TOTAL MODELS:', len(ms)); print([m['id'] for m in ms if 'Linked' in m.get('desc','')])"

# For tool / bundle / mcp connectors: verify ActionExecutor / ToolSearch registration
python3 -c "from src.tools import resolve_tool_search; print(resolve_tool_search('<id>'))"
```

Clean up temporary staging files once verified:

```bash
rm -rf /tmp/julius-connector-build/* /tmp/julius-connector-pkg/<id>
```

---

## Final Report & Optional Community Publish

In your final reply to the user, clearly summarize:

1. **Connector ID & Kind** (e.g., `local-proxy · provider` or `price-scraper · bundle`).
2. **Exposed Capabilities & How to Use Them** (e.g., `/model` -> `link:<id>/<model>`, or tool calls `link.<id>.<tool>` / `mcp.<id>.<tool>`).
3. **One-Time User Setup (if any)** — e.g., installing an upstream CLI binary, starting a local daemon, or exporting an env var listed in `permissions.env_vars` / `api_key_env`.
4. **Optional Publish Offer** — mention that if the user wants to share it in their `adavidjulius/julius-connector` catalog repository, the verified package can be placed in `<julius-connector>/connectors/<id>/`, verified with `node scripts/verify.ts connectors/<id>`, and indexed via `node scripts/build-index.ts`.
