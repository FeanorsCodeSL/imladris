# Deliberation
[System specification](../README.md)

The stdio MCP server surface, lifespan HTTP clients, concurrent OpenAI-compatible panel fan-out, temperature-0 analysis judge, degradation, costing, stderr observability, and canonical agent skill. Terms are in the [glossary](../../../GLOSSARY.md); the decisions that govern this capability are listed under `Architectural decisions`.

## What it owns

Deliberation owns the end-to-end runtime pipeline invoked over MCP stdio:

- The `FastMCP("imladris")` stdio server, console entry point `imladris-mcp`, MCP tools (`imladris`, `imladris_status`, `imladris_clear_sessions`), MCP prompts (`/council`, `/council-session`), and lifespan-scoped `httpx2.AsyncClient` pools (`orchestrator/mcp_server.py`, `orchestrator/__init__.py`).
- Pre-flight validation, effective panel and judge resolution, `local-only` client verification, concurrent panel fan-out, degradation envelopes, and Markdown rendering (`orchestrator/panel.py`).
- The single OpenAI-compatible provider implementation, provider factory, owned retry/backoff loop, `ChatProvider` protocol seam, and deterministic `FakeChatProvider` test double (`orchestrator/providers/`, `orchestrator/interfaces.py`, `orchestrator/fakes.py`).
- The API-side temperature-0 analysis judge, `Analysis` and request/response Pydantic contracts, and lenient JSON extraction (`orchestrator/judge.py`, `orchestrator/models.py`, `orchestrator/json_utils.py`).
- Advisory USD cost estimation and stderr-only structured JSON logging (`orchestrator/costing.py`, `orchestrator/observability.py`).
- The canonical agent skill (`.agents/skills/imladris-deliberate/SKILL.md`).

Adjacent capabilities own council-session storage and compaction ([Sessions](../sessions/README.md)), config schemas, discovery, presets, URL locality, and `.env` secrets ([Configuration](../configuration/README.md)), model metadata catalog and advisory context budgets ([Catalog and budget](../catalog-and-budget/README.md)), the `imladris` CLI/TUI configurator and harness wiring ([Configurator](../configurator/README.md)), and repository packaging, CI, and verification conventions ([Engineering](../engineering/README.md)).

## How it behaves

- `imladris-mcp` configures stderr-only structured logging, loads unset environment variables from `~/.imladris/.env`, serves `FastMCP("imladris")` over stdio only, and manages a shared `trust_env=True` lifespan `httpx2.AsyncClient` plus a lazy `trust_env=False` client for `local-only`, both with no-op cookie storage ([MCP surface and lifespan](mcp-surface-and-lifespan.md)).
- `imladris` enforces input bounds at the MCP boundary, validates `DeliberateRequest` and configuration before contacting providers, and delegates to `run_deliberation()`, which verifies recursion depth, preset membership, panel roles, and `local-only` URL/client isolation before touching session state ([MCP surface and lifespan](mcp-surface-and-lifespan.md), [Panel fan-out and providers](panel-fanout-and-providers.md)).
- Panel fan-out queries 1–8 enabled OpenAI-compatible providers concurrently under one shared overall deadline, using an owned retry loop (with OpenAI SDK retries disabled) that retries `408`/`409`/`425`/`429`/`>=500` and connection/timeout errors with deadline-bounded exponential backoff and jitter ([Panel fan-out and providers](panel-fanout-and-providers.md)).
- When at least one panelist succeeds, the analysis judge runs once at `temperature=0` over real provider IDs, parses lenient JSON into the strict non-empty `Analysis` schema, and returns both `analysis` and all successful `raw_answers` unconditionally so the harness native model authors the final answer ([Analysis judge and degradation](analysis-judge-and-degradation.md)).
- Partial panel failures, judge failures, malformed JSON, recursion caps, `(ValueError, OSError, yaml.YAMLError)` config/request load errors, and pre-flight errors degrade into contract-stable envelopes with deterministic `FailureKind` classification, advisory `cost_estimate_usd` / `cost_basis` excluding failed calls, and redacted stderr logs ([Analysis judge and degradation](analysis-judge-and-degradation.md)).

## Where to change it

| Change | Start in |
|---|---|
| MCP tools, prompts, protocol `Field` bounds, lifespan HTTP clients, or `imladris-mcp` startup | `orchestrator/mcp_server.py` |
| Pre-flight checks, panel/judge resolution, `local-only` client validation, fan-out, failure envelopes, or Markdown rendering | `orchestrator/panel.py` |
| Provider factory, `/chat/completions` payload mapping, retry statuses, or backoff and jitter | `orchestrator/providers/factory.py`, `orchestrator/providers/openai_compatible.py` |
| Analysis judge system prompt, temperature-0 execution, or judge deadline/error handling | `orchestrator/judge.py` |
| Lenient extraction of the last acceptable JSON object | `orchestrator/json_utils.py` |
| Request/response models, `Analysis` schema, `THREAD_ID_PATTERN`, or `FailureKind` | `orchestrator/models.py` |
| `ChatProvider` protocol seam or offline test double | `orchestrator/interfaces.py`, `orchestrator/fakes.py` |
| Advisory USD cost calculation or missing-usage fallback | `orchestrator/costing.py` |
| Stderr `structlog` formatting or `$IMLADRIS_LOG_LEVEL` handling | `orchestrator/observability.py` |
| Package version metadata | `orchestrator/__init__.py` |
| Canonical agent skill instructions | `.agents/skills/imladris-deliberate/SKILL.md` (sync mirror per [Review triggers](../../DOCUMENTATION_GOVERNANCE.md#review-triggers)) |

## Source and verification

| Behavior | Implementation | Tests |
|---|---|---|
| [MCP surface and lifespan](mcp-surface-and-lifespan.md) | `orchestrator/mcp_server.py`, `orchestrator/__init__.py`, `.agents/skills/imladris-deliberate/SKILL.md` | `orchestrator/tests/test_mcp.py`, `orchestrator/tests/test_smoke.py` |
| [Panel fan-out and providers](panel-fanout-and-providers.md) | `orchestrator/panel.py`, `orchestrator/providers/factory.py`, `orchestrator/providers/openai_compatible.py`, `orchestrator/interfaces.py`, `orchestrator/fakes.py`, `orchestrator/models.py` | `orchestrator/tests/test_panel.py`, `orchestrator/tests/test_engine.py`, `orchestrator/tests/test_resilience.py`, `orchestrator/tests/test_models.py` |
| [Analysis judge and degradation](analysis-judge-and-degradation.md) | `orchestrator/judge.py`, `orchestrator/json_utils.py`, `orchestrator/panel.py`, `orchestrator/models.py`, `orchestrator/costing.py`, `orchestrator/observability.py` | `orchestrator/tests/test_judge.py`, `orchestrator/tests/test_panel.py`, `orchestrator/tests/test_engine.py`, `orchestrator/tests/test_models.py`, `orchestrator/tests/test_costing.py`, `orchestrator/tests/test_observability.py` |

## Outcomes to preserve

| Outcome | How to check it | Proving test |
|---|---|---|
| MCP surface exposes `imladris`, `imladris_status`, `imladris_clear_sessions`, `/council`, and `/council-session` with bounded schemas and rejects out-of-range arguments at the protocol boundary | `uv run python -m pytest orchestrator/tests/test_mcp.py -k "tool_surface or input_schema or out_of_range"` | `orchestrator/tests/test_mcp.py::test_tool_surface_and_council_prompt`, `test_input_schema_advertises_bounds_enums_descriptions`, `test_out_of_range_arg_rejected_at_protocol_boundary` |
| Lifespan HTTP clients pool connections across calls without cookie leakage, isolate event loops, close on exit, and open a direct `trust_env=False` client for `local-only` | `uv run python -m pytest orchestrator/tests/test_mcp.py -k "lifespan or cookies"` | `orchestrator/tests/test_mcp.py::test_lifespan_client_reused_across_sequential_concurrent_and_post_error_calls`, `test_lifespan_client_isolated_across_separate_event_loops`, `test_shared_lifespan_client_does_not_leak_cookies_across_deliberations`, `test_lifespan_local_only_uses_direct_no_proxy_client` |
| Unknown presets, off-prem `local-only` overrides, and proxy-capable injected `local-only` clients fail closed before outbound requests or session writes | `uv run python -m pytest orchestrator/tests/test_panel.py -k "unknown_preset or empty_preset or local_only"` | `orchestrator/tests/test_panel.py::test_unknown_preset_fails_closed_with_zero_outbound_hits_and_no_session_mutation`, `test_empty_preset_fails_closed_without_calling_providers_or_mutating_session`, `test_local_only_rejects_remote_panel_override_before_session_mutation`, `test_local_only_rejects_remote_analysis_override_before_session_mutation`, `test_local_only_rejects_proxy_capable_injected_clients_without_mutating_session` |
| `OpenAiCompatibleProvider` retries transient statuses (`408`/`409`/`425`/`429`/`>=500`) and connection errors under the shared deadline, stops immediately on other 4xx or validation errors, and never raises into the batch | `uv run python -m pytest orchestrator/tests/test_resilience.py orchestrator/tests/test_engine.py` | `orchestrator/tests/test_resilience.py::test_status_retry_policy`, `test_connection_error_retries_then_recovers`, `test_backoff_jitter_range_and_deadline_bound`, `orchestrator/tests/test_engine.py::test_complete_never_raises_on_response_validation_error` |
| Partial panel failures still feed the judge; all-failed panels short-circuit with deterministic priority `FailureKind`; depth caps prevent recursion without mutating sessions | `uv run python -m pytest orchestrator/tests/test_panel.py -k "partial_results or classification or depth_cap"` | `orchestrator/tests/test_panel.py::test_partial_results_one_provider_fails`, `test_classification_is_deterministic_and_credentials_safe`, `test_depth_cap_meta_matches_success_key_set`, `test_depth_cap_does_not_mutate_existing_session` |
| Temperature-0 judge enforces strict non-empty `Analysis` JSON via `parse_lenient` and degrades to `meta.judge_error` while returning all `raw_answers` unconditionally | `uv run python -m pytest orchestrator/tests/test_judge.py orchestrator/tests/test_panel.py -k "judge or degradation"` | `orchestrator/tests/test_judge.py::test_judge_runs_at_temperature_zero_with_analysis_system`, `test_extra_keys_in_analysis_degrade`, `test_final_analysis_is_selected_over_other_embedded_objects`, `test_truncated_analysis_degrades_instead_of_using_a_nested_object`, `test_slow_judge_exceeding_deadline_degrades_to_analysis_error`, `orchestrator/tests/test_panel.py::test_degradation_analysis_failure_keeps_raw`, `test_judge_huge_int_and_deeply_nested_json_degrade_cleanly` |
| Advisory cost estimation emits `cost_estimate_usd` and `cost_basis` coverage (`reported`, `estimated`, `mixed`, `unpriced`) across every deliberation branch while excluding failed panel and judge calls | `uv run python -m pytest orchestrator/tests/test_costing.py orchestrator/tests/test_panel.py orchestrator/tests/test_judge.py -k "cost or no_usage"` | `orchestrator/tests/test_costing.py::test_fully_priced_exact_value`, `test_missing_usage_falls_back_to_char_estimate`, `test_same_provider_reported_and_estimated_records_mixed_usage_source`, `orchestrator/tests/test_panel.py::test_all_branches_carry_cost_keys`, `test_all_panels_failed_excludes_failed_calls_from_cost_basis`, `test_failed_judge_call_is_excluded_from_cost_basis`, `orchestrator/tests/test_judge.py::test_failed_judge_status_records_no_usage` |
| Status responses, config-load error envelopes (including malformed YAML and OS read errors), and stderr JSON logs hide secrets, `api_key_env` names, header values, raw config lines, and host paths; stderr logs also redact raw upstream error bodies to `error_kind` / `judge_error_kind` (provider and judge response envelopes still echo `question` and include up to 200 characters of upstream error text on `PanelAnswer.error` or `meta.judge_error`) | `uv run python -m pytest orchestrator/tests/test_observability.py orchestrator/tests/test_mcp.py orchestrator/tests/test_panel.py -k "log or secret or redact"` | `orchestrator/tests/test_observability.py::test_logs_emit_json_to_configured_stream`, `orchestrator/tests/test_mcp.py::test_status_leaks_no_secrets`, `test_config_load_error_does_not_leak_secrets`, `test_malformed_yaml_and_oserror_return_redacted_envelopes`, `orchestrator/tests/test_panel.py::test_provider_error_log_redacts_error_body`, `test_judge_error_log_redacts_upstream_secret` |
| Canonical skill and its generated Claude Code copy stay byte-identical | `uv run python -m pytest orchestrator/tests/test_smoke.py` | `orchestrator/tests/test_smoke.py::test_skill_mirrors_are_byte_identical` |

## Surface

| Entry point | Authorization | Side effects | Response |
|---|---|---|---|
| `imladris-mcp` (console script; `python -m orchestrator.mcp_server`) | Local OS subprocess spawned over stdio by the MCP harness (no listening port or bearer token) | Configures stderr JSON logging, loads unset env vars from `~/.imladris/.env`, opens lifespan `httpx2.AsyncClient` pool, and serves FastMCP stdio until EOF | MCP JSON-RPC frames on stdout; structured JSON logs on stderr |
| `imladris` (MCP tool) | Local stdio MCP client; FastMCP validates protocol `Field` bounds and `panel.py` enforces fail-closed presets and `local-only` egress | Sends `POST {base_url}/chat/completions` to 1–8 panel providers and optionally 1 judge; when `thread_id` is set, acquires the per-thread lock and updates `~/.imladris/sessions/<thread_id>.json` when `ok > 0` or when `prior_answer` updates a preceding succeeded turn; emits metadata-only stderr logs | `DeliberationResponse` dict (`question`, `thread_id`, `compacted`, `panel`, `analysis`, `raw_answers`, `meta`, Markdown `text`); contract-stable failure envelope on `(ValueError, OSError, yaml.YAMLError)` config/request errors, pre-flight rejections, or `ok == 0`, or `ToolError` on out-of-range protocol arguments |
| `imladris_status` (MCP tool) | Local stdio MCP client | Reads resolved config and on-disk model catalog cache; performs no outbound network calls or liveness probes | Non-secret status dict (`defaults`, `providers` with `requires_secret`, `egress`, sorted `headers` keys, `presets`, `pricing`, advisory `budget`), or `{"ok": false, "error": "<redacted>"}` on `(ValueError, OSError, yaml.YAMLError)` load errors |
| `imladris_clear_sessions` (MCP tool) | Local stdio MCP client | Acquires refcounted per-thread session locks and removes one (`thread_id`) or all valid `*.json` files under `~/.imladris/sessions` | `{"cleared": <int>}`, or `ToolError` when `thread_id` violates `^[A-Za-z0-9_-]{1,64}$` |
| `/council` (MCP prompt `council(question)`) | Local stdio MCP client | None | Prompt instructing the harness native model to call `imladris` with `question` and author the final answer from `analysis` and `raw_answers` |
| `/council-session` (MCP prompt `council-session(thread_id, question)`) | Local stdio MCP client | None | Prompt instructing the harness native model to call `imladris` with `thread_id` (`[A-Za-z0-9_-]{1,64}`), `question`, and `prior_answer`, then author the final answer |

## Architectural decisions

- [Lifespan-Scoped HTTP Client, Refcounted Session Locks, and Cached Catalog Index](../../adr/0003-lifespan-http-client-and-refcounted-session-locks.md)
- [Harness Native Model as Final Author and API-Side Analysis Judge](../../adr/0200-native-author-and-api-analysis-judge.md)
- [Stdio-Only MCP Transport](../../adr/0201-stdio-only-mcp-transport.md)
- [Single OpenAI-Compatible Provider and Owned Retry Loop](../../adr/0202-single-openai-compatible-provider-and-owned-retry-loop.md)
- [Partial Panel Results and Graceful Degradation](../../adr/0203-partial-results-and-graceful-degradation.md)

## Topics

- [MCP surface and lifespan](mcp-surface-and-lifespan.md): Stdio server startup, tool and prompt contracts, input validation boundaries, dual lifespan HTTP clients, and the canonical agent skill.
- [Panel fan-out and providers](panel-fanout-and-providers.md): Pre-flight checks, effective panel and judge resolution, `local-only` client verification, concurrent fan-out, and OpenAI-compatible retry and backoff policy.
- [Analysis judge and degradation](analysis-judge-and-degradation.md): Temperature-0 `Analysis` judge, lenient JSON extraction, partial-panel and judge degradation, `FailureKind` classification, advisory costing, and stderr observability.
