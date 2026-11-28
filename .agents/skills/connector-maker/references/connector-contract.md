# Julius Connector Manifest Contract (Schema v1.0)

This contract matches Julius's live runtime validator in `src/tui_ts/src/connectors/schema.ts`, installer in `src/tui_ts/src/connectors/installer.ts`, worker host in `src/tui_ts/src/connectors/host.ts`, and Python loaders (`src/providers/router.py`, `src/action_executor.py`, `src/tools.py`, `src/bridge/agent_ipc.py`, `src/skills/context_loader.py`).

---

## 1. Required Top-Level Fields (`connector.json`)

| Field | Type & Rule | Notes |
| --- | --- | --- |
| `schema_version` | `"1.0"` | Exact literal string `"1.0"` |
| `id` | `string` (`/^[a-z0-9][a-z0-9_-]{1,48}$/`) | Unique lowercase connector ID |
| `display_name` | `string` (`length >= 2`) | Human-readable label shown in Trust Card & `/model` |
| `version` | `string` (semver `x.y.z`) | e.g. `"1.0.0"` or `"1.0.0-rc.1"` |
| `kind` | `"provider" \| "tool" \| "mcp" \| "skill" \| "bundle"` | Choose simplest fitting kind |
| `description` | `string` (`length >= 5`) | Clear single-sentence summary |
| `trust_tier` | `"official" \| "verified" \| "community"` | Use `"community"` for generated local/repo connectors |
| `permissions` | `ConnectorPermissions` | Least-privilege security scope |
| `install` | `ConnectorInstallSpec` | File inventory, runtime, and optional bootstrap |
| `capabilities` | `ConnectorCapabilities` | Provider, tools+worker, mcp, and/or skill |

### Optional Top-Level Fields

- `$schema`: optional schema URL string
- `aliases`: `string[]` (each must match `/^[a-z0-9][a-z0-9_-]{1,48}$/`) — helpful for common spellings/typos
- `tags`: `string[]`
- `homepage`: `string` (upstream repo or project URL)
- `notice`: `string` — surface upstream ToS warnings, unofficial-API disclaimers, or account risks honestly

---

## 2. Permissions & Install Specs

### `permissions`

```json
{
  "network": ["localhost"],
  "filesystem": "none",
  "subprocess": false,
  "env_vars": []
}
```

- `network`: array of `"none" | "localhost" | "outbound-http"`.
  - Local loopback providers (`127.0.0.1` / `localhost` / `::1`) MUST include `"localhost"` (or `"outbound-http"`).
  - Remote HTTP providers MUST include `"outbound-http"`.
  - Notice: `src/action_executor.py` applies untrusted taint tracking (`spotlight_untrusted_data`) to outputs of tool connectors declaring `"outbound-http"`.
- `filesystem`: `"none" | "workspace-only" | "read-only" | "host"`.
  - Notice: `src/action_executor.py` blocks calls carrying `path`, `file_path`, or `file` arguments if `filesystem` is `"none"`, and requires explicit host approval outside accept mode if `filesystem` is `"host"`.
- `subprocess`: `boolean` (`true` if worker/MCP/lifecycle spawns child processes).
- `env_vars`: `string[]` of environment variable **names** only (never real secret values).

### `install`

```json
{
  "files": ["connector.json", "SKILL.md", "src/worker.ts"],
  "runtime": "node",
  "bootstrap_cmd": ["npm", "install", "--omit=dev", "--no-audit", "--no-fund"]
}
```

- `files`: non-empty array of safe relative paths (no leading `/` or `\`, no `..`, no empty segments). MUST include `"connector.json"` and every file needed at runtime (including `SKILL.md`, `src/worker.ts`, `vendor/*`, `package.json`). Every listed file is copied and SHA-256 pinned in `~/.julius/connectors/lock.json`. Never list `node_modules`.
- `runtime`: `"none" | "node" | "python" | "binary"`. (Use `"binary"` for Go/Rust/native binaries.)
- `bootstrap_cmd`: optional non-empty `argv` array executed inside the connector install directory during `julius link` (`shell: false`). Omit when using only Node built-ins or zero-code manifests.

---

## 3. Capabilities by Connector Kind

### A. `provider` (Zero Code)

```json
{
  "schema_version": "1.0",
  "id": "local-messages-proxy",
  "display_name": "Local Messages Proxy",
  "version": "1.0.0",
  "kind": "provider",
  "description": "Connects Julius to a local messages-compatible HTTP proxy on port 8080.",
  "aliases": ["local-proxy"],
  "tags": ["provider", "localhost"],
  "homepage": "https://github.com/example/local-proxy",
  "trust_tier": "community",
  "notice": "Unofficial proxy adapter. Review upstream Terms of Service before use.",
  "permissions": {
    "network": ["localhost"],
    "filesystem": "none",
    "subprocess": false,
    "env_vars": []
  },
  "install": {
    "files": ["connector.json"],
    "runtime": "none"
  },
  "capabilities": {
    "provider": {
      "protocol": "anthropic-messages",
      "endpoint": "http://127.0.0.1:8080",
      "models_endpoint": "/v1/models",
      "default_model": "default-model",
      "models": [
        {
          "id": "default-model",
          "name": "Default Model",
          "desc": "Local proxy default model",
          "max_context": 200000
        }
      ],
      "lifecycle": {
        "start_command": ["local-proxy", "start"],
        "health_timeout_ms": 5000
      }
    }
  }
}
```

**Endpoint URL rules in Julius:**
- `protocol: "anthropic-messages"`: `src/providers/anthropic.py` appends `/v1` automatically if missing; `endpoint: "http://127.0.0.1:8080"` with `models_endpoint: "/v1/models"` works cleanly for both messages and model discovery.
- `protocol: "openai-compat"`: `src/providers/openai_compat.py` posts to `{endpoint}/chat/completions`, so include `/v1` in `endpoint` when the upstream server expects `/v1/chat/completions` (e.g., `"http://127.0.0.1:1234/v1"` with `models_endpoint: "/models"` or `"/v1/models"`).
- `protocol: "ollama"`: `src/providers/router.py` strips trailing `/v1` if present; use `"http://127.0.0.1:11434"` and `models_endpoint: "/api/tags"`.
- If the provider requires an API key, set `"api_key_env": "MY_PROVIDER_API_KEY"` and include `"MY_PROVIDER_API_KEY"` in `permissions.env_vars`. Never embed secrets.
- Linked models appear in `/model` as `link:<id>/<model_id>`.

### B. `mcp` (Zero Code)

```json
{
  "schema_version": "1.0",
  "id": "postgres-mcp",
  "display_name": "Postgres MCP",
  "version": "1.0.0",
  "kind": "mcp",
  "description": "Read-only Postgres introspection and query tools over MCP stdio.",
  "trust_tier": "community",
  "permissions": {
    "network": ["localhost"],
    "filesystem": "none",
    "subprocess": true,
    "env_vars": ["POSTGRES_URL"]
  },
  "install": {
    "files": ["connector.json"],
    "runtime": "node"
  },
  "capabilities": {
    "mcp": {
      "server_name": "postgres-mcp",
      "command": ["npx", "-y", "@modelcontextprotocol/server-postgres"]
    }
  }
}
```

- `capabilities.mcp.server_name` MUST match `/^[a-z0-9][a-z0-9_-]{1,48}$/`.
- Relative script arguments inside `command` are resolved relative to `install_dir` by `src/action_executor.py`.
- Invoked at runtime as `mcp.<id>.<tool_name>` via `src/mcp/bridge.py`.

### C. `bundle` or `tool` (TypeScript `stdio-ndjson` Worker)

```json
{
  "schema_version": "1.0",
  "id": "price-scraper",
  "display_name": "Price Scraper",
  "version": "1.0.0",
  "kind": "bundle",
  "description": "Extract structured pricing tables from product pages using bundled scraper script.",
  "aliases": ["prices", "price_scraper"],
  "tags": ["scraper", "cli"],
  "trust_tier": "community",
  "permissions": {
    "network": ["outbound-http"],
    "filesystem": "workspace-only",
    "subprocess": true,
    "env_vars": []
  },
  "install": {
    "files": ["connector.json", "SKILL.md", "src/worker.ts", "vendor/scrape_prices.py"],
    "runtime": "node"
  },
  "capabilities": {
    "tools": [
      {
        "name": "scrape_url",
        "description": "Fetch and extract structured pricing data from a target URL.",
        "input_schema": {
          "type": "object",
          "properties": {
            "url": { "type": "string", "description": "HTTP or HTTPS target URL" }
          },
          "required": ["url"]
        },
        "timeout_ms": 30000
      }
    ],
    "worker": {
      "transport": "stdio-ndjson",
      "command": ["node", "src/worker.ts"],
      "idle_ttl_seconds": 300
    },
    "skill": {
      "path": "SKILL.md"
    }
  }
}
```

- Tool `name` MUST match `/^[a-z][a-z0-9_]{1,48}$/`.
- Whenever `capabilities.tools` is non-empty (or `kind === "tool"`), `capabilities.worker` MUST define `transport: "stdio-ndjson"` and a valid `command` `argv` array.
- `ConnectorWorkerHost` (`src/tui_ts/src/connectors/host.ts`) automatically injects Julius's `tsx` loader when `command` starts with `"node"` and runs a `.ts` file.
- Invoked at runtime as `link.<id>.<tool_name>`.

### D. `skill` (Documentation / Playbook Only)

```json
{
  "schema_version": "1.0",
  "id": "review-playbook",
  "display_name": "Review Playbook",
  "version": "1.0.0",
  "kind": "skill",
  "description": "Domain engineering checklist loaded progressively for code review tasks.",
  "trust_tier": "community",
  "permissions": {
    "network": ["none"],
    "filesystem": "none",
    "subprocess": false,
    "env_vars": []
  },
  "install": {
    "files": ["connector.json", "SKILL.md"],
    "runtime": "none"
  },
  "capabilities": {
    "skill": {
      "path": "SKILL.md"
    }
  }
}
```

---

## 4. `stdio-ndjson` Worker Wire Protocol (`host.ts` & `smoke-test.ts`)

Julius's `ConnectorWorkerHost` communicates with workers over `stdin` / `stdout` using one JSON object per line (NDJSON). All worker diagnostic logging MUST go to `stderr`, never `stdout`.

**Requests sent to worker:**
- Ping (smoke-test): `{"id":"smoke-1","method":"ping"}`
- List tools (smoke-test): `{"id":"smoke-2","method":"list_tools"}`
- Call tool (`host.ts`): `{"id":"call_1","method":"call_tool","tool":"<name>","args":{...}}`
  (Workers built from `worker-template.ts` also accept `params: { name, args }`.)
- Shutdown (`host.ts`): `{"id":"shutdown","method":"shutdown"}`

**Responses expected from worker:**
- Success: `{"id":"<req_id>","ok":true,"output":"<string>","data":<optional_json>}`
  - For `list_tools`: include `"data":{"tools":[...]}` where each entry matches `capabilities.tools`.
- Failure: `{"id":"<req_id>","ok":false,"error":"<message>"}`

---

## 5. Pre-Link Security Checklist

1. Every `argv` array (`install.bootstrap_cmd`, `worker.command`, `mcp.command`, `provider.lifecycle.start_command`) is a non-empty string array with NO shell metacharacters `[;&|`$<>()\r\n]`.
2. Every subprocess call in `src/worker.ts` uses `execFile` / `spawn` with `shell: false`.
3. Every path in `install.files` and `capabilities.skill.path` is a safe relative path staying strictly inside the package directory.
4. Zero plaintext API keys, tokens, or private keys appear in any packaged file.
5. `permissions` match actual runtime needs (no unnecessary `"host"` filesystem or `"outbound-http"` network grants).
6. Upstream Terms-of-Service / disclaimer / account-risk notices appear in `notice`.
7. Zero third-party competitor branding appears in generated manifests, worker code, comments, or skill docs.
