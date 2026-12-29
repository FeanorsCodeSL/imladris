# Configuration operations and probes
[Configurator](README.md) · [System specification](../README.md)

This topic owns partial config draft loading, issue detection, config mutations, preset regeneration, persistence (`config_writer.py`, `secrets.py`), provider endpoint presets (`catalog.py`), and live endpoint probes (`probe.py`). Read it before modifying `orchestrator/cli/{config_ops,config_writer,secrets,catalog,probe}.py`. The interactive screens that invoke these helpers live in [TUI screens](tui-screens.md).

## Partial draft loading and issue computation (`config_ops.py`)

`load_draft(path=None, *, env_path=None)` loads configuration into a `Draft` without invoking `ImladrisConfig.model_validate()`:

1. Parses `env_path` and overlays `os.environ` first, then resolves `source_path` (recording `Draft.source_explicit` and `Draft.source_path_invalid`) via `_resolve_draft_path(path, env_config=...)` using `_env_lookup()` (case-insensitive on Windows `os.name == "nt"` to match runtime `load_env_file()` + `os.environ`, case-sensitive on POSIX):
   - Explicit `path`: returns `expand_user_path(path)` with `source_explicit=True` when non-blank, or returns a read-only `Draft` with `source_path_invalid=True` and `ParseError("config", ...)` without touching fallback configs when blank/whitespace-only.
   - `IMLADRIS_CONFIG` from process environment or `env_path`: returns `expand_user_path(IMLADRIS_CONFIG)` with `source_explicit=True` when non-empty and non-whitespace (even if the target file does not exist), or returns a read-only `Draft` with `source_path_invalid=True` and `ParseError("config", ...)` without touching fallback configs when whitespace-only. Unset or empty `IMLADRIS_CONFIG=""` falls through to default discovery.
   - Otherwise scans `./imladris.{json,yaml,yml}` -> `~/.imladris/config.{json,yaml,yml}` and defaults to `~/.imladris/config.json` when no file exists.
2. Reads JSON or YAML and strips legacy `curator`/`curation_model`/`anonymize`/`include_raw`/`curation` fields via `_strip_legacy_config(data)`. Syntax errors or non-mapping roots record `ParseError("config", ...)`.
3. Validates `providers[]`, `defaults`, `presets`, and `pricing` row by row, keeping valid items and recording each invalid item as a `ParseError(location, message, raw)`.
4. Populates `token_present[api_key_env]` from the loaded env values.
5. When `source_path` exists and `parse_errors` is empty, runs `_full_validation_error_for_draft()` to detect duplicate provider ids, zero enabled providers, missing env vars, invalid judge/preset references, and `local-only` non-local violations.

`compute_issues(draft, harness_status=None, *, include_env_names=True)` reports `Issue(label, action)` items for:

- empty `draft.providers` (`Add member`),
- unassigned or invalid judge (`Reassign roles`),
- zero enabled panel members (`Reassign roles`),
- enabled providers missing their `api_key_env` token (`Edit member`, omitting `(<ENV_NAME>)` when `include_env_names=False`),
- each `ParseError` (`Manual config repair`, omitting error details when `include_env_names=False`),
- `full_validation_error` (`Manual config repair`, replaced by a generic repair prompt when `include_env_names=False`),
- no wired harness when `harness_status` is provided and all values are false (`Wire harnesses`).

## Mutations, invariants, and preset regeneration

Every mutating operation in `orchestrator/cli/config_ops.py` rejects a `Draft` with non-empty `parse_errors`, forwards `Draft.env_path` (or an explicit `env_path` override, defaulting to `DEFAULT_ENV_PATH` for `ImladrisConfig` inputs) into `_validate_mutation_data()`, and validates against `_assert_config_ops_invariants()` (at least one enabled `panel` member, at most one enabled `judge`, and `defaults.analysis_model` matching that sole judge or `None` when none is assigned):

- `add_member(config, member, *, token_changes=None, env_path=None)`: rejects duplicate ids, defaults empty roles to `["panel"]`, moves the singleton `judge` role and `defaults.analysis_model` when `"judge"` is in roles, appends the member, regenerates presets, and validates.
- `update_member(config, provider_id, *, token_changes=None, env_path=None, **changes)`: rejects duplicate renamed ids, propagates id renames across `defaults.analysis_model` and preset references, clears `judge` when disabled, enforces singleton judge rules when `roles` changes, regenerates presets, and validates.
- `delete_member(config, provider_id, *, env_path=None)`: blocks deleting the last enabled panel member, removes the provider, clears `defaults.analysis_model` if it matched, strips the id from existing presets, regenerates presets, and validates.
- `set_judge(config, provider_id, *, env_path=None)` and `set_panel(config, provider_id, enabled, *, env_path=None)`: manage singleton judge assignment (requiring an enabled provider when non-`None`) and independent panel membership (allowing a judge-only member), then regenerate presets and validate.
- `set_roles(config, *, judge_id, panel_ids, env_path=None)`: validates `judge_id` (enabled when non-`None`) and every id in `panel_ids`, applies the singleton judge and full panel membership in one pass so swapping the sole panel or `local-only` member succeeds without intermediate invariant failures, then regenerates presets and validates once.
- `update_defaults(source, **changes)`: merges `changes` into `defaults` and validates using `source.env_path` when `source` is a `Draft`, without regenerating presets.

`_regenerate_presets_data()` preserves valid custom presets, builds `council` from all enabled `panel` members plus `defaults.analysis_model`, and builds `local-only` from enabled `panel` members where `is_local_base_url(base_url)` is true when `defaults.analysis_model` is either `None` or an enabled local `judge`. If `defaults.preset` is absent after regeneration:

- When `defaults.preset == "local-only"`, raises `ValueError` blocking the mutation until `defaults.preset` is changed first.
- Otherwise falls back to `"council"` when present, or `None`.

## Persistence, `.env` rules, and orphan pruning

`plan_token_update(config, provider_id, *, api_key_env=..., token=None, loaded_env=None, env_path=None)` plans secret writes and removals for edits: providing a new token requires `api_key_env` and schedules the old env var name for pruning if renamed (using platform-consistent key identity on Windows); renaming `api_key_env` with a blank token copies the existing secret value from `loaded_env` (defaulting to `env_path`, `config.env_path` for `Draft` inputs, or `DEFAULT_ENV_PATH`) and schedules the old key for pruning (or raises `ValueError` if the old value is unavailable); clearing `api_key_env` schedules the old key for pruning.

`persist(config, token_changes, target_path, prune_env_keys=(), *, env_path=DEFAULT_ENV_PATH)` validates config and merged `.env` output before writing, writes both files atomically via temporary files, and rolls back independently on write errors:

1. Calls `validate_env_entries(token_changes)` (`orchestrator/cli/secrets.py`), rejecting empty keys, `=`, NUL bytes, leading `#`, whitespace, or Unicode line breaks in keys; NUL bytes or Unicode line breaks in values; and values containing both `'` and `"`.
2. Deduplicates staged values by platform key identity (case-insensitive on Windows, case-sensitive on POSIX), snapshots each effective `os.environ` key once before mutating `os.environ`, validates `ImladrisConfig` plus `_assert_config_ops_invariants()`, and computes `effective_prune` (dropping any key whose platform key identity is still referenced by `validated` or present in `token_changes`).
3. Calls `render_env_text(token_values, env_path, prune_keys=effective_prune)` before touching disk, validating keys, characters, and `_format_env_value()` quoting across the full merged `.env` output (including unpruned existing entries). Any validation, read, or formatting failure restores `os.environ` to its exact prior state and raises without modifying `target_path`, `<target_path>.bak`, or `env_path`.
4. Snapshots existing `target_path` (resolving any symlink to its destination file) and `<target_path>.bak` bytes, then calls `write_config(validated, target_path)` (`orchestrator/cli/config_writer.py`, writing formatted JSON to a temporary file alongside the resolved destination, copying any existing file to `<target>.bak`, and atomically replacing the destination while keeping symlinks intact) followed by `write_env(token_values, env_path, prune_keys=effective_prune)`. If either write fails, independently restores any modified destination and `<target_path>.bak` (skipping unchanged files, unlinking newly created files when none existed, and preserving the original exception), restores `os.environ`, and re-raises.
5. `write_env()` renders via `render_env_text()` (quoting values containing whitespace, `#`, `'`, or `"` literally—single-quoted when `'` is absent, double-quoted when `"` is absent—and raising `ValueError` if an existing unpruned entry cannot be quoted), writes to a `0600` temporary file alongside the resolved destination (following symlinks so symlinked `.env` files remain linked), and atomically replaces it via `os.replace()` (unlinking the temporary file on any error so existing `.env` contents are never truncated), then ensures `0600` permissions best-effort.
6. Removes pruned keys from `os.environ` only when their saved staging record shows they were absent prior to staging (preserving pre-existing exported process environment variables).

## Provider endpoint presets (`catalog.py`) and live probes (`probe.py`)

- `orchestrator/cli/catalog.py::CATALOG` defines 14 data-only `CatalogEntry` presets: 13 featured entries (`openrouter` with `kind="openrouter"`, `openai`, `deepseek`, `minimax`, `groq`, `together`, `fireworks`, `mistral`, `vllm`, `ollama`, `lmstudio`, `opencode`, `opencode-go`) plus non-featured `custom`. `catalog_options(query=None)` returns featured entries first, filters case-insensitively across `key`, `display_name`, `base_url`, `default_api_key_env`, and `kind`, and always appends `custom`.
- `orchestrator/cli/probe.py::list_model_metadata()` delegates to `orchestrator.model_catalog.fetch_live_model_metadata()` ([Catalog and budget](../catalog-and-budget/README.md)), returning `list[ModelMetadata] | None`.
- `orchestrator/cli/probe.py::check_member()` sends a 30-second synchronous `httpx2.Client` POST to `<base_url>/chat/completions` with `{"model": model, "messages": [{"role": "user", "content": "ping"}], "max_tokens": 1}` and optional `Authorization: Bearer <token>` plus custom headers. It maps outcomes strictly to coarse `ProbeResult(status, detail)` values—`unreachable` (exception class name only), `auth_error` (HTTP `401`/`403`), `model_not_found` (HTTP `404` or HTTP `400` whose body mentions `"model"`), `ok` (`2xx`), or `other` (`HTTP <code>`)—never echoing the token or response body.

## Decisions

- [Partial Draft Loading and Read-Only Repair Mode in the Configurator](../../adr/0602-partial-draft-loading-and-read-only-repair-mode.md)
- [Singleton Judge Invariant in Configurator Operations](../../adr/0603-singleton-judge-and-protected-local-only-config-ops.md)
- [Fail-Closed Presets and URL-Based Local-Only Enforcement](../../adr/0002-fail-closed-presets-and-local-only-enforcement.md)
- [Migrate to httpx2 and Unified uv Packaging](../../adr/0001-httpx2-and-unified-uv-packaging.md)
