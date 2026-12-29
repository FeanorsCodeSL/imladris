# TUI screens
[Configurator](README.md) · [System specification](../README.md)

This topic owns `ImladrisApp`, its six Textual screens, keyboard navigation, and read-only repair mode in `orchestrator/cli/tui/`. Read it before modifying `app.py`, `app.tcss`, or any screen under `orchestrator/cli/tui/screens/`. Config loading, mutations, persistence, presets, and probes live in [Configuration operations and probes](config-ops-and-probes.md).

## App shell and navigation

- `orchestrator/cli/tui/app.py::ImladrisApp` subclasses `textual.app.App[int]` with `CSS_PATH = "app.tcss"`, `TITLE = "imladris"`, and `SUB_TITLE = "Council Configurator"`.
- Constructor parameters: `config_path`, `home` (defaults to `expand_user_path("~")`, honoring `HOME` even when Windows `USERPROFILE` differs), `harness_status` (optional test override), `draft_loader` (default `load_draft`), and `http_transport` (optional `httpx2.BaseTransport` for probes and catalog refreshes). `self.env_path` resolves to `default_env_path(self.home)` (`<home>/.imladris/.env`).
- On mount, `ImladrisApp` pushes `DashboardScreen()`. `refresh_dashboard_state()` reloads `self.draft`, refreshes `self.harness_status`, and recomputes `self.issues`.
- `orchestrator/cli/tui/screens/navigation.py::ArrowNavigationMixin` and `ARROW_NAV_BINDINGS` bind `up` and `down` (with `priority=True`) across all five child screens (`MemberFormScreen`, `DeleteMemberScreen`, `RolesScreen`, `DefaultsScreen`, `HarnessScreen`) to move focus between form controls while delegating `up`/`down` to an expanded `Select`'s `OptionList` overlay. Each child screen binds `escape` to `action_cancel`, popping the screen without writing.

## The six Textual screens

1. **`DashboardScreen`** (`orchestrator/cli/tui/screens/dashboard.py`):
   - Renders the responsive ASCII wordmark (`Fëanor's Code` / `O(log n)` boxed at width `>= 86`, inline below `86`, compact when narrower than the wordmark), config and `.env` display paths (expanding `~` through `expand_user_path()` relative to `self.app.home`), left action menu (`OptionList#action-menu`), harness and catalog status (`Static#harness`), council roster (`DataTable#roster` with columns `id`, `kind`, `model`, `ctx`, `budget`, `env-var`, `tok`, `roles`, `on`), judge and worst-case budget summary (`Static#roles`), and up to 4 prioritized issues (`Static#issues`, sorting `Manual config repair` first and appending `+<N> more`).
   - Uses arrow navigation only (`left` focuses `#action-menu`, `right` focuses `#roster` when valid rows exist, `enter` selects an action or edits the highlighted roster row); no single-letter shortcut keys or footer exist.
   - When `draft.parse_errors` is non-empty, `#action-menu` restricts options to `Wire harnesses` and `Quit`, and mutating actions (`add`, `edit`, `delete`, `roles`, `defaults`) return early without pushing screens.
   - When `draft.providers` is empty and valid, `#action-menu` exposes `Add member`, `Wire harnesses`, `Run defaults`, `Refresh model catalog`, and `Quit`. When members exist, it exposes `Add member`, `Edit selected member`, `Delete selected member`, `Reassign roles`, `Run defaults`, `Wire harnesses`, `Refresh model catalog`, and `Quit`.
   - On mount, checks `cache_status(self._catalog_cache_path()).stale` (`<home>/.imladris/model-catalog-cache.json`) and triggers a background thread worker (`dashboard-catalog-refresh`) calling `refresh_cache_if_stale(..., transport=self.app.http_transport)`; `Refresh model catalog` runs the same worker with `force=True`.
   - Evaluates advisory budget for every provider in `draft.providers` via `estimate_provider_budget()` with `prompt=""`, `context=None`, `expected_output_tokens=draft.defaults.max_tokens or 0`, and `<home>/.imladris/model-catalog-cache.json`, summarizing the worst state in order `red` -> `amber` -> `green` -> `unknown`.
2. **`MemberFormScreen`** (`orchestrator/cli/tui/screens/member_form.py`):
   - Runs in `mode="add"` or `mode="edit"`.
   - In `add` mode, `#preset-search` filters `catalog_options(query)` and selecting a preset prefills `#base-url`, `#api-key-env`, and `#kind` only while those fields are empty or still hold the previous preset prefill.
   - `Fetch models` starts thread worker `member-form-models` calling `probe.list_model_metadata(...)`. On a non-empty list, enables `#model-select`, locks `#model-input`, and resolves per-model context windows (`endpoint` for live metadata, `modelsdev` for seed/cache read from `<home>/.imladris/model-catalog-cache.json`, `unknown` otherwise). On empty result or worker error, disables `#model-select` and re-enables free-text `#model-input`.
   - `Test connection` starts thread worker `member-form-probe` calling `probe.check_member(...)` using the typed `#token` or the value loaded from `draft.env_path`/process env for `#api-key-env`, displaying `Connection: <status>` (and coarse detail) without the token.
   - Manual `#context-window` accepts a positive integer; whenever supplied, `context_window_source` is saved as `"override"`. Clearing a saved override reverts `context_window_source` to the matching catalog source, `"endpoint"` (when a resolved window remains), or `"unknown"`.
   - `Save` validates fields (`ProviderDescriptor`), builds the token plan (`_token_plan_add` or `plan_token_update` via `_token_plan_edit`), calls `add_member()` or `update_member()`, persists via `persist()`, refreshes dashboard state, and pops the screen.
3. **`DeleteMemberScreen`** (`orchestrator/cli/tui/screens/delete_member.py`):
   - Displays member id, model, and an extra warning when deleting the active judge.
   - `Delete` runs `delete_member(draft, member_id)`, computes `orphaned_env_keys(draft, after)`, and calls `persist(after, {}, draft.source_path, prune_keys, env_path=draft.env_path)`.
4. **`RolesScreen`** (`orchestrator/cli/tui/screens/roles.py`):
   - Presents `#judge-select` (`(none)` plus every member id) and one `Checkbox` per provider under `#panel-members` (using `panel-<id>` when `id` matches `^[A-Za-z0-9_-]+$`, or `panel-member-<index>` when ids contain spaces or other characters).
   - `Apply` validates the current draft via `draft.to_config()` first (preventing silent discarding of invalid custom presets), collects the selected judge and all checked panel member ids, calls `set_roles(config, judge_id=..., panel_ids=..., env_path=draft.env_path)` atomically, and calls `persist(config, {}, draft.source_path, env_path=draft.env_path)`.
5. **`DefaultsScreen`** (`orchestrator/cli/tui/screens/defaults.py`):
   - Edits `defaults.preset` (`(none)` plus keys in `draft.presets`), `max_tokens` (optional positive integer), `timeout_s` (`> 0`), `temperature` (`0 <= t <= 2`), and `max_depth` (positive integer).
   - `Apply` calls `update_defaults(draft, ...)` and `persist(config, {}, draft.source_path, env_path=draft.env_path)`, allowing repair of an invalid `defaults.preset` without deleting members.
6. **`HarnessScreen`** (`orchestrator/cli/tui/screens/harness.py`):
   - Pre-populates checkboxes from `self.app._detect_harnesses()` and `#codex-output-limit` from `codex_tool_output_token_limit(self.app.home)`, then delegates to the writers documented in [Harness wiring](harness-wiring.md).

## Decisions

- [Partial Draft Loading and Read-Only Repair Mode in the Configurator](../../adr/0602-partial-draft-loading-and-read-only-repair-mode.md)
- [Singleton Judge Invariant in Configurator Operations](../../adr/0603-singleton-judge-and-protected-local-only-config-ops.md)
