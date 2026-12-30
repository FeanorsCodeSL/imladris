# Analysis judge and degradation
[Deliberation](README.md) · [System specification](../README.md)

Owns the API-side temperature-0 analysis judge, the `Analysis` schema, lenient JSON extraction, partial-panel and judge degradation, `FailureKind` classification, contract-stable failure envelopes, Markdown rendering, advisory USD cost estimation, and stderr-only structured observability. Read this before editing `orchestrator/judge.py`, `orchestrator/json_utils.py`, `orchestrator/models.py`, `orchestrator/costing.py`, `orchestrator/observability.py`, or judge, failure, and rendering logic in `orchestrator/panel.py`.

## Analysis judge execution

When panel fan-out produces at least one `status == "ok"` `ChatResult`, `_run_deliberation()` runs the analysis judge under the remaining deliberation deadline:

1. `_resolve_analysis_provider(analysis_id, provider_desc, client)` (`orchestrator/panel.py`) validates `analysis_id` at runtime so per-request `analysis_model` overrides cannot bypass config-time role checks:
   - `None` or empty `analysis_id` returns `(None, None)` and `run_deliberation_judge()` records `"no analysis provider configured"`.
   - An unknown or disabled provider returns `(None, "analysis_model '<id>' is not an enabled provider")`.
   - A provider lacking `"judge"` in `roles` returns `(None, "analysis_model '<id>' is not a judge-role provider")` without sending `ANALYSIS_SYSTEM`.
2. `build_judge_user(question, raw)` (`orchestrator/judge.py`) renders `QUESTION:\n{question}\n\nANSWERS:\n\n[{id}]\n{answer}...` with real provider IDs. `panel.py` constructs this payload once per deliberation and reuses it for both the judge call and missing-usage cost estimation.
3. `run_deliberation_judge()` checks `remaining = deadline - monotonic()`. If `remaining <= 0`, it skips the provider call and sets `outcome.analysis_error = "overall deadline exceeded"`.
4. Calls `asyncio.wait_for(analysis_provider.complete(ChatRequest(system=ANALYSIS_SYSTEM, user=user_prompt, max_tokens=max_tokens, temperature=0), deadline=deadline), timeout=remaining)`. The judge always runs at `temperature=0` without `reasoning_effort`.
5. `ANALYSIS_SYSTEM` instructs the judge to analyze rather than curate, merge, or author a final answer; preserve contradictions, minority-but-plausible claims, caveats, assumptions, source limits, and uncertainty; attribute `contradictions`, `partial_coverage`, and `unique_insights` to real provider IDs; and emit strict JSON only.
6. If `analysis_result.status != "ok"`, `run_deliberation_judge()` records `outcome.analysis_error = analysis_result.error or "analysis call failed"` and returns without adding to `outcome.usages` or setting `outcome.analysis_text`.
7. On `status == "ok"`, appends `(analysis_result.provider_id, analysis_result.usage)` to `outcome.usages`, sets `outcome.analysis_text = analysis_result.text`, parses `analysis_result.text` with `parse_lenient()`, and validates the dictionary with `Analysis.model_validate(parsed)` (so completed judge calls that emit malformed or schema-invalid JSON still count toward advisory cost).
8. `_run_deliberation()` recomputes `meta["elapsed_ms"]` after the judge finishes so total elapsed time includes judge latency.

## Analysis schema and lenient JSON parsing

`Analysis` and its nested models (`Position`, `Contradiction`, `PartialCoverage`, `UniqueInsight`) in `orchestrator/models.py` set `ConfigDict(extra="forbid")`:

- `consensus: list[str]`
- `contradictions: list[Contradiction]` (`topic: str`, `positions: list[Position]` with `ids: list[str]`, `claim: str`)
- `partial_coverage: list[PartialCoverage]` (`ids: list[str]`, `point: str`)
- `unique_insights: list[UniqueInsight]` (`id: str`, `insight: str`)
- `blind_spots: list[str]`
- `confidence_notes: str`

`Analysis.reject_empty_payload()` rejects `{}` unless at least one declared field is present in `model_fields_set`. Unknown keys (such as `final_answer`) fail schema validation and degrade to `meta["judge_error"]`.

`parse_lenient(text)` (`orchestrator/json_utils.py`) extracts a single JSON object additively:

1. Scans every fenced ```` ``` ```` block in `text.strip()`, stripping an optional case-insensitive `json` tag followed by whitespace, and returns the first block that parses via `json.loads()` as a `dict`.
2. If no fenced block yields a `dict`, tries each `{` in `text.strip()` as the start of a JSON object (`json.JSONDecoder.raw_decode()`) and returns the first object that parses, so braces mentioned in reasoning before or after the object do not make the extraction span that prose and fail.
3. `_loads_dict()` returns `None` for non-dictionaries and catches `json.JSONDecodeError`, `ValueError` and `RecursionError`; the `{`-scan likewise skips positions that fail with `ValueError` and gives up on `RecursionError` instead of extracting an inner object from deeply nested input. A number or nested object beyond the Python decoder's limits produces a malformed JSON error. If the decoder accepts the same object, `Analysis` still rejects unknown fields with a schema error. Both paths preserve the successful panel answers.

## Degradation matrix and contract-stable envelopes

`DeliberationResponse` (`orchestrator/models.py`) returns `question`, `thread_id`, `compacted`, `panel[]` (`PanelAnswer` status metadata only), `analysis` (`Analysis | None`), unconditional `raw_answers[]` (`RawAnswer` for every successful panelist), `meta` (`contract_version = "1"`), and Markdown `text` rendered by `_render()`.

| Condition | Response contract |
|---|---|
| Partial panel failure (`ok > 0`, `failed > 0`) | Failed members appear in `panel[]` with `status="error"` and `error`; successful answers go to the judge and `raw_answers[]`. |
| All panel members fail (`ok == 0`) | Judge skipped; `analysis = None`, `raw_answers = []`; `meta["failure"]` set by `_classify_failure()`; `meta["error"] = "all panel providers failed"`; `text` rendered. |
| Judge error (unconfigured, unknown/disabled, non-judge role, expired deadline, timeout, transport error, non-`ok` status, malformed JSON, or schema error) | `analysis = None`; `meta["judge_error"]` set; all successful `raw_answers[]` still return unconditionally. |
| Recursion depth cap (`request.depth >= config.defaults.max_depth`) | `failure_response(..., failure="fusion_invocation_capped", error="max recursion depth exceeded")` before fan-out or session mutation. |
| `(ValueError, OSError, yaml.YAMLError)` config-load error, `DeliberateRequest` error, or pre-flight error | `failure_response(..., failure="unexpected_error", error=...)` preserving the full `meta` key set (`contract_version`, `elapsed_ms`, `depth`, `panel_size`, `ok`, `failed`, `preset`, `analysis_model`, `budget`, `compacted`, `compacted_providers`, `failure`, `error`, `cost_estimate_usd`, `cost_basis`) and rendered `text` ([MCP surface and lifespan](mcp-surface-and-lifespan.md)). |
| Session load or write failure | Current response still returns with `meta["session_warning"]` naming the load and/or write exception type. |

`FailureKind` (`orchestrator/models.py`) permits only `"all_panels_failed"`, `"rate_limited"`, `"insufficient_credits"`, `"fusion_invocation_capped"`, and `"unexpected_error"`. `_classify_failure(errors)` aggregates per-provider errors in deterministic, order-independent priority order:

1. `"insufficient_credits"`: `HTTP 402` or lowercase substring `"insufficient"`, `"quota"`, or `"payment required"`.
2. `"rate_limited"`: `HTTP 429` or lowercase substring `"rate limit"`, `"rate-limit"`, or `"too many requests"`.
3. `"all_panels_failed"`: every other error, including timeouts, connection failures, and `HTTP 401`/`403` authentication errors.

## Advisory cost estimation

`estimate_cost(calls, pricing)` (`orchestrator/costing.py`) computes an advisory USD total over `CostInput(provider_id, usage, input_text, output_text)` records using user-configured per-1M-token `pricing` (`in` and `out`), rounded to 6 decimal places. `_apply_cost()` attaches `meta["cost_estimate_usd"]` and `meta["cost_basis"]` (`advisory: True`, `priced_calls`, `unpriced_calls`, `estimated_calls`, `by_provider`) on every response branch.

- Providers without a `pricing` entry contribute `0.0`, increment `unpriced_calls`, and record `usage_source: "unpriced"`.
- Priced calls with `usage.input == 0 and usage.output == 0` fall back to `estimate_text_tokens()` ([Catalog and budget](../catalog-and-budget/README.md)) over `_sent_input_text()` (full reconstructed `messages[]` in session mode, composed prompt + context in one-shot mode, or `judge_user` for the judge) and `output_text`, incrementing `estimated_calls` and recording `usage_source: "estimated"`.
- Multiple calls to the same provider with differing sources (for example, reported panel usage and estimated judge usage) merge to `usage_source: "mixed"`.
- On `ok == 0`, `_run_deliberation()` passes `[]` to `_apply_cost()`, returning `cost_estimate_usd = 0.0` with `priced_calls = 0`, `unpriced_calls = 0`, `estimated_calls = 0`, and `by_provider = {}`. On `ok > 0`, `cost_calls` includes only `ok_results` plus `outcome.usages` (which records only `status == "ok"` judge completions, excluding failed panel and failed judge calls).

## Stderr observability and redaction

`configure_logging(level=None, *, stream=None)` (`orchestrator/observability.py`) configures `structlog` with ISO timestamps and JSON rendering to `sys.stderr` (or `stream` in tests). Level resolves from `level` -> `$IMLADRIS_LOG_LEVEL` -> `"INFO"`.

`orchestrator/panel.py` emits metadata-only events on logger `"imladris.panel"`:

- `deliberation.start`: `panel`, `analysis_model`, `preset`, `depth`, `session`, `prompt_chars`
- `provider.result`: `provider`, `status`, `attempts`, `latency_ms`, `error_kind`
- `judge.result`: `analysis`, `judge_error_kind`
- `deliberation.done`: `ok`, `failed`, `elapsed_ms`, `cost_estimate_usd`, `analysis`
- `deliberation.failed`: `failure`, `failed`, `elapsed_ms`
- `deliberation.failure`: `failure`, `error[:200]`, `depth`

Raw upstream provider and judge error messages never appear in `provider.result` or `judge.result`:

- `_log_error_kind()` maps provider errors to `None`, `"HTTP <code>"`, `"deadline_exceeded"`, `"timeout"`, `"connection_error"`, or `"provider_error"`.
- `_log_judge_error_kind()` maps judge errors to `None`, `"HTTP <code>"`, `"deadline_exceeded"`, `"timeout"`, `"connection_error"`, `"malformed_json"`, `"schema_error"`, `"config_error"`, or `"judge_error"`.

## Limits

- `Analysis` rejects empty JSON objects and any key outside its 6 declared fields.
- Timeouts fold into `"all_panels_failed"` in `meta["failure"]`; individual timeout messages remain on each `PanelAnswer.error`.
- Cost estimates are always advisory (`cost_basis.advisory == True`) and require user-maintained `pricing` entries.
- Provider and judge outputs are untrusted external text; callers treat consensus as signal rather than proof.
- Logs never write to `stdout` and never include prompts, answers, secret values, `api_key_env` names, or raw upstream error bodies.

## Decisions

- [Harness Native Model as Final Author and API-Side Analysis Judge](../../adr/0200-native-author-and-api-analysis-judge.md)
- [Partial Panel Results and Graceful Degradation](../../adr/0203-partial-results-and-graceful-degradation.md)
- [Stdio-Only MCP Transport](../../adr/0201-stdio-only-mcp-transport.md)
