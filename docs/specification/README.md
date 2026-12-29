# System specification

What Imladris does, one capability per folder. A capability's `README.md` says what it owns, how it behaves, where to change it, how it is verified, its entry points and its decisions; each topic in the folder holds one rule or behavior. Terms are in the [glossary](../../GLOSSARY.md) and decisions in the [decision records](../adr/README.md).

## Journeys

### Configure a council and wire a harness

1. Install `imladris` and `imladris-mcp`, manage providers, roles, defaults, and `.env` secrets, probe endpoints, and wire Claude Code, Codex, or OpenCode ([Configurator](configurator/README.md)).
2. Validate provider schemas, presets, URL-based egress locality, and env-only secret loading ([Configuration](configuration/README.md)).
3. Resolve model context windows from the bundled seed or local models.dev cache and display advisory token-budget status ([Catalog and budget](catalog-and-budget/README.md)).

### Run a one-shot deliberation (`/council`)

1. The harness native model calls `imladris` over MCP stdio ([Deliberation](deliberation/README.md)).
2. Load and validate configuration, preset membership, and `local-only` locality before any outbound call ([Configuration](configuration/README.md)).
3. Estimate advisory per-provider context budgets ([Catalog and budget](catalog-and-budget/README.md)).
4. Fan out concurrently to 1–8 OpenAI-compatible panel providers, run the temperature-0 analysis judge on successful answers, and return `analysis`, unconditional `raw_answers`, `meta`, and Markdown `text` for the native model to author the final reply ([Deliberation](deliberation/README.md)).

### Run a stateful council session (`/council-session`)

1. The harness native model calls `imladris` with a `thread_id` and optional `prior_answer` ([Deliberation](deliberation/README.md)).
2. Acquire the refcounted per-thread lock, load `~/.imladris/sessions/<thread_id>.json`, close the prior turn, and build compacted `messages[]` within `session_max_turns` and each provider's context window ([Sessions](sessions/README.md)).
3. Fan out per-provider messages, run the analysis judge, persist the turn locally, and clear history explicitly via `imladris_clear_sessions` or `imladris clear-sessions` ([Deliberation](deliberation/README.md), [Sessions](sessions/README.md), [Configurator](configurator/README.md)).

## Capabilities

| Capability | Owns |
|---|---|
| [Engineering](engineering/README.md) | Repository conventions, Python 3.13 + `uv` packaging, CI and smoke verification, and the documentation checker |
| [Deliberation](deliberation/README.md) | Stdio MCP server surface, lifespan HTTP clients, concurrent OpenAI-compatible panel fan-out, temperature-0 analysis judge, degradation, costing, stderr logging, and canonical agent skill |
| [Sessions](sessions/README.md) | Local on-prem council-session persistence, `thread_id` validation, refcounted locking, Windows case-variant preservation, `prior_answer` replay, linear compaction, and explicit clearing |
| [Configuration](configuration/README.md) | JSON/YAML config schemas and discovery, fail-closed presets and URL-based egress locality, legacy config stripping, env-only `.env` loading, and secret-safe status/error redaction |
| [Catalog and budget](catalog-and-budget/README.md) | Offline-first bundled/cached model metadata catalog, data-only models.dev allowlist, explicit refresh, and advisory context-window/token-budget estimation |
| [Configurator](configurator/README.md) | The `imladris` CLI subcommands, full-screen Textual TUI, draft loading, pre-write validation, sequential config/`.env` persistence and pruning, provider probes, endpoint presets, harness wiring, and installers |

## Maps

- [Implementation map](implementation.md): source path → capability.
- [References](references.md): question → material.
- [User stories](stories.md): the product contracts, one per feature.
