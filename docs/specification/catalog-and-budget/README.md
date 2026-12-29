# Catalog and budget
[System specification](../README.md)

Offline-first bundled and cached model metadata resolution, data-only `models.dev` refresh, live `/models` metadata parsing, and advisory context-window and token-budget estimation. Read this capability when changing model metadata lookup, disk-cache indexing, `models.dev` allowlist filtering, context-window precedence, or budget thresholds. Terms are in the [glossary](../../../GLOSSARY.md); the decisions that govern this capability are listed under `Architectural decisions`.

## What it owns

- The bundled offline model metadata seed (`orchestrator/data/model_catalog_seed.json`, packaged via `orchestrator/data/__init__.py` and `[tool.setuptools.package-data]`).
- Local JSON cache storage (`~/.imladris/model-catalog-cache.json`), bounded in-memory `(mtime_ns, size)` caching, model-ID normalization, data-only `models.dev` allowlist filtering (`OPENAI_COMPATIBLE_NPM_PACKAGES`), explicit cache refresh, and best-effort live `/models` metadata parsing (`orchestrator/model_catalog.py`).
- Canonical provider context-window resolution, character-based token estimation, `green`/`amber`/`red`/`unknown` threshold classification, and non-blocking per-provider budget estimates (`orchestrator/budget.py`).
- Config schema fields (`context_window`, `resolved_context_window`, `context_window_source`, `catalog_key`, `budget_warning_ratio`, `budget_error_ratio`) belong to [Configuration](../configuration/README.md); provider endpoint presets (`orchestrator/cli/catalog.py`), probe wrappers, CLI commands, and TUI screens belong to [Configurator](../configurator/README.md).

## How it behaves

- Runtime model lookups stay offline, merging the in-memory cached bundled seed with the optional local disk cache indexed by `(path, mtime_ns, size)` while keeping per-call overrides isolated ([Model metadata catalog](model-catalog.md)).
- Model IDs normalize case, whitespace, `_` and `.` separators, repeated hyphens, and trailing date suffixes for comparison while preserving display IDs ([Model metadata catalog](model-catalog.md)).
- Explicit catalog refresh fetches `https://models.dev/api.json` as data only, filters providers through `OPENAI_COMPATIBLE_NPM_PACKAGES` without installing or executing npm packages, and falls back to cached or seed metadata on failure ([Model metadata catalog](model-catalog.md)).
- Live provider `/models` parsing extracts positive integer context windows from common top-level and nested keys and returns `None` on any request or payload failure ([Model metadata catalog](model-catalog.md)).
- Provider context-window resolution checks manual `context_window`, then `resolved_context_window`, then catalog lookup by `catalog_key or kind` and `model` ([Advisory context budget](context-budget.md)).
- Token budgets estimate text via `max(1, (len(text) + 3) // 4)` (or `0` for empty text), classify `estimated_tokens / context_window` into `green`, `amber`, `red`, or `unknown`, and report advisory state without blocking deliberations ([Advisory context budget](context-budget.md)).

## Where to change it

| Change | Start in |
|---|---|
| Add or update bundled seed models and context windows | `orchestrator/data/model_catalog_seed.json` |
| Change model-ID normalization, cache indexing, `models.dev` allowlist, live `/models` parsing, or refresh behavior | `orchestrator/model_catalog.py` |
| Change context-window precedence, token estimation, or budget-state classification | `orchestrator/budget.py` |

## Source and verification

| Behavior | Implementation | Tests |
|---|---|---|
| [Model metadata catalog](model-catalog.md) | `orchestrator/model_catalog.py`, `orchestrator/data/model_catalog_seed.json`, `orchestrator/data/__init__.py` | `orchestrator/tests/test_model_catalog.py`, `orchestrator/tests/test_cli_app.py`, `orchestrator/tests/test_tui_dashboard.py` |
| [Advisory context budget](context-budget.md) | `orchestrator/budget.py` | `orchestrator/tests/test_budget.py`, `orchestrator/tests/test_config.py`, `orchestrator/tests/test_panel.py`, `orchestrator/tests/test_tui_dashboard.py` |

## Outcomes to preserve

| Outcome | How to check it | Proving test |
|---|---|---|
| Model-ID normalization strips date suffixes and npm allowlist admits only OpenAI-compatible packages | Normalize mixed-case, separator, and dated IDs; test allowlisted and non-allowlisted npm packages | `orchestrator/tests/test_model_catalog.py::test_normalize_model_id_and_npm_allowlist` |
| Bundled seed covers 11 provider keys (`openai`, `openrouter`, `deepseek`, `minimax`, `groq`, `together`, `fireworks`, `mistral`, `vllm`, `ollama`, `lmstudio`) with unique normalized IDs and positive context windows | Resolve seeded provider models against a missing cache path (`orchestrator/cli/catalog.py` defines 13 featured entries including `opencode` and `opencode-go`) | `orchestrator/tests/test_model_catalog.py::test_refreshed_seed_covers_featured_providers_and_current_models` |
| Repeated lookups parse the disk cache once per unchanged file signature | Count `Path.read_text` and `json.loads` calls across repeated seed and cache queries | `orchestrator/tests/test_model_catalog.py::test_repeated_lookups_read_disk_cache_once` |
| Rewriting, touching with same size, corrupting, or deleting the disk cache invalidates immediately | Modify, corrupt, delete, and recreate a cache file and verify immediate lookup updates | `orchestrator/tests/test_model_catalog.py::test_rewriting_or_deleting_cache_invalidates_immediately` |
| Per-call overrides stay isolated and match seed-cache-override merge precedence | Alternate distinct `overrides` lists and plain lookups against one cached file | `orchestrator/tests/test_model_catalog.py::test_alternating_overrides_stay_isolated_and_match_merge_precedence` |
| Mutating returned catalog lists cannot corrupt in-memory cached state | Clear or mutate lists returned by `load_seed_catalog`, `read_cache`, and `models_for_provider` | `orchestrator/tests/test_model_catalog.py::test_mutating_returned_lists_cannot_corrupt_cached_catalog` |
| `models.dev` fetches parse data only and filter to allowlisted npm packages | Mock `models.dev` payload mixing allowlisted and excluded npm providers | `orchestrator/tests/test_model_catalog.py::test_fetch_modelsdev_catalog_filters_to_openai_compatible_npm_packages` |
| Fresh caches skip network refresh and failed refreshes fall back to cached or seed models | Run `refresh_cache_if_stale` against a fresh cache and a mocked `500` response | `orchestrator/tests/test_model_catalog.py::test_refresh_cache_if_stale_skips_network_for_fresh_cache`, `orchestrator/tests/test_model_catalog.py::test_refresh_cache_if_stale_falls_back_to_cache_on_fetch_failure` |
| Live `/models` parsing reads top-level and nested context-window fields, keeps the queried `provider_key`, ignores booleans and non-finite numbers, and returns `None` on failure | Mock `/models` payloads with varied schema keys, spoofed keys, `bool`/`Infinity` values, and `500` failures | `orchestrator/tests/test_model_catalog.py::test_fetch_live_model_metadata_parses_context_window`, `orchestrator/tests/test_model_catalog.py::test_fetch_live_model_metadata_ignores_bool_and_non_finite_and_preserves_provider_key`, `orchestrator/tests/test_model_catalog.py::test_fetch_live_model_metadata_returns_none_on_failure` |
| Disk cache writes are atomic and leave no temporary files or truncated cache on failure | Fail `os.replace` during `write_cache()` and verify the original file stays intact with no `.tmp` files left | `orchestrator/tests/test_model_catalog.py::test_write_cache_is_atomic_and_cleans_temp_file_on_replace_failure` |
| Default cache path honors `HOME` even when `USERPROFILE` differs | Set `HOME` and `USERPROFILE` to distinct temporary directories and write/read default cache | `orchestrator/tests/test_model_catalog.py::test_catalog_default_paths_honor_home_env_when_userprofile_differs` |
| Text token estimation returns `0` for empty input and `ceil(len / 4)` otherwise | Call `estimate_text_tokens` on empty, 4-char, and 5-char strings | `orchestrator/tests/test_budget.py::test_estimate_text_tokens_is_advisory_and_nonzero` |
| Budget classification maps missing, non-positive, or boolean windows to `unknown` and ratios to `green`, `amber`, and `red` | Evaluate `classify_budget` across `None`, `0`, negative, `bool`, and threshold-crossing ratios | `orchestrator/tests/test_budget.py::test_budget_thresholds` |
| Context-window resolution follows `context_window` -> `resolved_context_window` -> catalog precedence and reuses the cached catalog index | Resolve explicit, discovered, seed, cached, and unknown providers | `orchestrator/tests/test_budget.py::test_resolve_provider_context_window_precedence_and_refreshed_seed`, `orchestrator/tests/test_budget.py::test_resolve_provider_context_window_uses_cached_catalog_index` |
| Advisory budgets surface in deliberation `meta.budget`, `imladris_status`, and the TUI dashboard without blocking | Run deliberation, `safe_status()`, and dashboard gauge tests across green/amber/red providers | `orchestrator/tests/test_panel.py::test_budget_meta_uses_context_window`, `orchestrator/tests/test_config.py::test_safe_status_budget_estimate_surfaces_warning_and_over_budget_states`, `orchestrator/tests/test_tui_dashboard.py::test_dashboard_budget_gauge_renders_green_amber_and_red` |

## Surface

Catalog and budget has no entry point of its own; [Deliberation](../deliberation/README.md#surface) lists the MCP tools that surface budget metadata (`imladris`, `imladris_status`), and [Configurator](../configurator/README.md#surface) lists the CLI commands and TUI screens that refresh or display catalog and budget state (`imladris refresh-catalog`, `imladris doctor`, dashboard budget gauge, and member-form model discovery).

## Architectural decisions

- [Offline-First Data-Only Catalog and Advisory Context Budget](../../adr/0500-offline-first-data-only-catalog-and-advisory-budget.md)

## Topics

- [Model metadata catalog](model-catalog.md): Bundled seed, `(path, mtime_ns, size)` disk-cache index, model-ID normalization, data-only `models.dev` allowlist, live `/models` parsing, and explicit refresh.
- [Advisory context budget](context-budget.md): Canonical provider context-window precedence, `ceil(len / 4)` token estimation, `green`/`amber`/`red`/`unknown` classification, and non-blocking reporting.
