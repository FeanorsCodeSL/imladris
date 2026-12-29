# Advisory context budget
[Catalog and budget](README.md) · [System specification](../README.md)

Owns canonical provider context-window resolution, character-based token estimation, threshold classification, and non-blocking per-provider budget reporting in `orchestrator/budget.py`. Read this topic when changing context-window precedence, token-estimation heuristics, or `green`/`amber`/`red`/`unknown` thresholds.

## Data model and precedence

`orchestrator/budget.py` defines:

- `BudgetState = Literal["unknown", "green", "amber", "red"]`
- `BudgetEstimate(provider_id: str, model: str, context_window: int | None, estimated_tokens: int, state: BudgetState, ratio: float | None)` (`frozen=True`, `.as_dict()` returns all six keys).

`resolve_provider_context_window(provider, *, cache_path: str | Path = DEFAULT_CACHE_PATH) -> int | None` resolves a provider's context window in strict precedence order:

1. `provider.context_window`: manual user override; wins whenever it is non-`None`, not a `bool`, and `int(value) > 0`.
2. `provider.resolved_context_window`: endpoint or `models.dev` metadata stored on the provider config; wins next under the same non-`None`, non-`bool`, `> 0` check.
3. Catalog lookup: resolves `provider_key = provider.catalog_key or provider.kind` and `provider.model` through `resolve_model_metadata(str(provider_key), str(model), cache_path=cache_path)` in [Model metadata catalog](model-catalog.md), returning `metadata.context_window` when present or `None` when absent or missing either key.

## Token estimation and classification

- `estimate_text_tokens(text: str | None) -> int` returns `0` for `None` or empty text, and `max(1, (len(text) + 3) // 4)` (ceiling division by 4 characters per token) for non-empty text.
- `estimate_request_tokens(prompt: str, context: str | None, expected_output_tokens: int = 0) -> int` returns `estimate_text_tokens(prompt) + estimate_text_tokens(context) + expected_output_tokens`.
- `classify_budget(estimated_tokens: int, context_window: int | None, *, warning_ratio: float = 0.75, error_ratio: float = 0.9) -> tuple[BudgetState, float | None]` returns:
  - `("unknown", None)` when `context_window` is `None`, a `bool`, or `<= 0`;
  - `("red", ratio)` when `ratio >= error_ratio`, where `ratio = estimated_tokens / context_window`;
  - `("amber", ratio)` when `warning_ratio <= ratio < error_ratio`;
  - `("green", ratio)` when `ratio < warning_ratio`.

Configured threshold defaults (`Defaults.budget_warning_ratio = 0.75`, `Defaults.budget_error_ratio = 0.9`, with `0 < budget_warning_ratio < budget_error_ratio <= 1`) are owned and validated by [Configuration](../configuration/README.md).

## Flow

### Per-provider budget estimate (`estimate_provider_budget`)

1. Determine `window = context_window or resolve_provider_context_window(provider, cache_path=cache_path)`.
2. Compute `estimated = estimate_request_tokens(prompt, context, expected_output_tokens)`.
3. Classify `(state, ratio)` via `classify_budget(estimated, window, warning_ratio=warning_ratio, error_ratio=error_ratio)`.
4. Return `BudgetEstimate(provider_id=provider.id, model=provider.model, context_window=window, estimated_tokens=estimated, state=state, ratio=ratio)`.

### Advisory consumers across capabilities

1. **Deliberation metadata** (`orchestrator/panel.py::_budget_meta()`, [Deliberation](../deliberation/README.md)): calls `resolve_provider_context_window()` for each selected panel member and passes the result into `estimate_provider_budget()` for one-shot requests (which re-invokes `resolve_provider_context_window()` via `context_window or ...` when the first lookup returned `None`, with `expected_output_tokens = request.max_tokens or config.defaults.max_tokens or 0`), or classifies session `messages[]` token totals from `sessions.estimate_messages_tokens()`, attaching the serialized list to `meta["budget"]`.
2. **Session history compaction** (`orchestrator/sessions.py::build_messages()`, [Sessions](../sessions/README.md)): calls `resolve_provider_context_window()` (via `panel.py`) and `estimate_text_tokens()` to omit older history turns toward `max(1, int(context_window * warning_ratio))` while keeping the system prompt and current user turn intact even when they alone exceed that target.
3. **Status snapshot** (`orchestrator/settings.py::ImladrisConfig.safe_status()`, [Configuration](../configuration/README.md), exposed through `imladris_status` in [Deliberation](../deliberation/README.md)): calls `estimate_provider_budget()` for each enabled provider with `prompt=""`, `context=None`, and `expected_output_tokens = defaults.max_tokens or 0`, emitting `budget: {warning_ratio, error_ratio, providers}`.
4. **CLI and TUI configurator** (`orchestrator/cli/app.py::doctor_report()` and `orchestrator/cli/tui/screens/dashboard.py::DashboardScreen`, [Configurator](../configurator/README.md)): `imladris doctor` renders each enabled provider's resolved `ctx=<n>` (or `ctx=?`) and warning/error threshold percentages; the dashboard roster renders per-provider `ctx` and `budget` (`<state> <pct>%` or `unknown`) for `prompt=""` and `expected_output_tokens = draft.defaults.max_tokens or 0`, while the header displays the worst state across members (`red` > `amber` > `green` > `unknown`).

## Limits

- Context budgets are strictly advisory: `amber`, `red`, and `unknown` states never block a deliberation or fail configuration loading.
- Token counts rely on a provider-agnostic 4-character heuristic (`(len(text) + 3) // 4`) rather than model-specific tokenizers.
- `classify_budget()` treats `None`, `bool`, and non-positive (`<= 0`) `context_window` values as `("unknown", None)`.
- `estimate_provider_budget()` evaluates `context_window or resolve_provider_context_window(...)`, so passing `context_window=None` still queries `resolve_provider_context_window()`.

## Decision

- [Offline-First Data-Only Catalog and Advisory Context Budget](../../adr/0500-offline-first-data-only-catalog-and-advisory-budget.md)
