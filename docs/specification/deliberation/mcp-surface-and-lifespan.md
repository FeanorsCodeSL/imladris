# MCP surface and lifespan
[Deliberation](README.md) · [System specification](../README.md)

Owns the `FastMCP("imladris")` stdio server startup, MCP tool and prompt signatures, protocol versus request validation boundaries, dual lifespan `httpx2.AsyncClient` pools, package version metadata, and canonical agent skill alignment. Read this before editing `orchestrator/mcp_server.py`, `orchestrator/__init__.py`, or `.agents/skills/imladris-deliberate/SKILL.md`.

## Server startup and transport

`pyproject.toml` exposes `imladris-mcp = "orchestrator.mcp_server:main"`; running `python -m orchestrator.mcp_server` invokes the same entry point.

1. `main()` calls `configure_logging()` (`orchestrator/observability.py`) so all logs emit JSON lines to `sys.stderr`, keeping `stdout` strictly for MCP stdio framing.
2. `main()` calls `load_env_file()` (`orchestrator/settings.py`, owned by [Configuration](../configuration/README.md)) to populate unset environment variables from `~/.imladris/.env`.
3. `main()` calls `mcp.run()` on `FastMCP("imladris", lifespan=_lifespan)` over stdio.

`orchestrator/__init__.py` exports `__version__` via `importlib.metadata.version("imladris")`, falling back to `"0.1.0"` on `PackageNotFoundError`. Imladris exposes no HTTP server, network listener, port, bearer token, or container runtime.

## Lifespan HTTP clients

`_lifespan(server)` (`orchestrator/mcp_server.py`) enters an `AsyncExitStack` and manages up to two `httpx2.AsyncClient` instances for the duration of the stdio server session:

1. Startup opens one shared `httpx2.AsyncClient(cookies=_NoOpCookieJar(), trust_env=True)` stored at `state["http_client"]` and initializes `state["local_http_client"] = None`.
2. `_NoOpCookieJar` (`orchestrator/panel.py`) overrides `set_cookie`, `extract_cookies`, and `add_cookie_header` as no-ops so provider `Set-Cookie` responses never persist across deliberations on the pooled client.
3. `_active_http_clients()` reads `get_context().lifespan_context` and treats any client with `is_closed == True` as unavailable. When `mcp_server.imladris()` runs directly outside a FastMCP lifespan, `get_context()` raises `RuntimeError`, returning `(None, None)` so `panel._run_deliberation()` opens and closes a per-call `build_async_http_client()` inside its own `AsyncExitStack`.
4. Before a deliberation whose effective preset (`req.preset if req.preset is not None else config.defaults.preset`) equals `"local-only"`, `_ensure_local_http_client()` lazily opens `httpx2.AsyncClient(cookies=_NoOpCookieJar(), trust_env=False)` inside the lifespan `AsyncExitStack` and caches it at `state["local_http_client"]`.
5. Lifespan shutdown closes every opened client once through `AsyncExitStack`, keeping TCP keep-alive connections pooled within a session while isolating separate event loops from closed clients.

## Tool and prompt contracts

### `imladris` tool

FastMCP enforces the `Annotated[..., Field(...)]` constraints below at the MCP protocol boundary, raising `ToolError` before the tool body executes when an argument violates them:

| Parameter | Type | Protocol-boundary constraint |
|---|---|---|
| `prompt` | `str` | Required; `min_length=1`, `max_length=200_000` |
| `context` | `str \| None` | Optional; `max_length=200_000` |
| `thread_id` | `str \| None` | Optional; regex enforced inside `DeliberateRequest`, not on the FastMCP `Field` |
| `prior_answer` | `str \| None` | Optional; `max_length=100_000` |
| `panel` | `list[str] \| None` | Optional; `min_length=1`, `max_length=8` |
| `preset` | `str \| None` | Optional; named preset key |
| `analysis_model` | `str \| None` | Optional; enabled provider ID carrying the `"judge"` role |
| `max_tokens` | `int \| None` | Optional; `ge=1` |
| `temperature` | `float \| None` | Optional; `ge=0`, `le=2` |
| `reasoning_effort` | `"low" \| "medium" \| "high" \| None` | Optional; `ReasoningEffort` literal |
| `timeout_s` | `float \| None` | Optional; `gt=0` |

Execution flow inside `imladris()`:

1. Constructs `DeliberateRequest(...)` (`orchestrator/models.py`), which enforces `THREAD_ID_PATTERN = r"^[A-Za-z0-9_-]{1,64}$"` on `thread_id` and defaults internal `depth` to `0` (`depth` is not exposed as an MCP parameter).
2. Calls `load_config()` ([Configuration](../configuration/README.md)).
3. On `(ValueError, OSError, yaml.YAMLError)` from either `DeliberateRequest` (for example, an invalid `thread_id`) or `load_config()` (including `ValidationError`, `json.JSONDecodeError`, `UnicodeDecodeError`, `FileNotFoundError`, directory or permission `OSError`, and malformed YAML), returns `failure_response(prompt, failure="unexpected_error", error=safe_config_error(exc)).model_dump()` rather than raising `ToolError`. `safe_config_error()` strips secret values, header values, `api_key_env` names, raw YAML snippets, and filesystem paths.
4. Fetches `_active_http_clients()`, lazily calls `_ensure_local_http_client()` when `effective_preset == "local-only"`, awaits `run_deliberation(req, config, http_client=http_client, local_http_client=local_http_client)`, and returns `.model_dump()`.

### `imladris_status` tool

1. Calls `load_config().safe_status()`, returning `defaults`, `providers` (omitting `api_key_env`, reporting `requires_secret`, `egress` as `"on-prem"` or `"off-prem"`, and sorting `headers` to key names only), `presets`, `pricing`, and advisory `budget` computed from the on-disk model catalog cache without outbound network calls ([Configuration](../configuration/README.md), [Catalog and budget](../catalog-and-budget/README.md)).
2. On `(ValueError, OSError, yaml.YAMLError)`, returns `{"ok": False, "error": safe_config_error(exc)}`.

### `imladris_clear_sessions` tool

Calls `await clear_sessions_async(thread_id=thread_id)` ([Sessions](../sessions/README.md)) and returns `{"cleared": <int>}`. Passing an invalid `thread_id` raises `ValueError` in `validate_thread_id()`, which FastMCP surfaces as `ToolError`.

### `/council` and `/council-session` prompts

- `@mcp.prompt(name="council")` (`council_prompt(question: str)`) instructs the harness native model to call `imladris` with `question` and author the final answer from `analysis` and `raw_answers`, preserving contradictions and caveats, weighting consensus, flagging uncertainty and blind spots, and attributing contested claims.
- `@mcp.prompt(name="council-session")` (`council_session_prompt(thread_id: str, question: str)`) instructs the harness native model to call `imladris` with a stable `thread_id` matching `[A-Za-z0-9_-]{1,64}` and to pass its prior authored answer as `prior_answer` on follow-up turns before authoring the final answer.

## Canonical agent skill

[Imladris Deliberation skill](../../../.agents/skills/imladris-deliberate/SKILL.md) defines the agent workflow for `imladris`, `imladris_status`, `imladris_clear_sessions`, `/council`, and `/council-session`. Its Claude Code mirror is a generated copy configured under `generated` in `docs/knowledge-base.json` and checked for byte identity by `orchestrator/tests/test_smoke.py::test_skill_mirrors_are_byte_identical`.

## Limits

- `imladris` never calls back into the harness via MCP `sampling`; the calling native model always authors the final answer after the tool returns.
- `imladris_status` performs no provider liveness probes and reflects the local model-catalog cache state.
- `depth` is not accepted over MCP stdio; inbound tool requests always enter `run_deliberation()` with `depth = 0`.
- Out-of-range FastMCP `Field` arguments raise `ToolError`; invalid `thread_id` values and `(ValueError, OSError, yaml.YAMLError)` config-load errors return contract-stable `failure="unexpected_error"` envelopes from `imladris` and `{"ok": False, "error": "<redacted>"}` from `imladris_status`.

## Decisions

- [Lifespan-Scoped HTTP Client, Refcounted Session Locks, and Cached Catalog Index](../../adr/0003-lifespan-http-client-and-refcounted-session-locks.md)
- [Harness Native Model as Final Author and API-Side Analysis Judge](../../adr/0200-native-author-and-api-analysis-judge.md)
- [Stdio-Only MCP Transport](../../adr/0201-stdio-only-mcp-transport.md)
