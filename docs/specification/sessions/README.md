# Sessions
[System specification](../README.md)

Local on-prem council-session persistence, `thread_id` validation, refcounted per-thread locking, Windows case-variant preservation, `prior_answer` replay, linear compaction, and explicit clearing. Read this capability when changing session storage, turn replay, compaction, or clearing behavior. Terms are in the [glossary](../../../GLOSSARY.md); the decisions that govern this capability are listed under [Architectural decisions](#architectural-decisions).

## What it owns

`orchestrator/sessions.py` is the sole stateful component in Imladris:

- Local JSON thread storage under `~/.imladris/sessions/<thread_id>.json` (resolved through `HOME`-aware `expand_user_path()` in [Configuration](../configuration/README.md)), `THREAD_ID_PATTERN` validation, resolved-parent path containment, atomic `.tmp` + `0600` writes, and the `PERSISTED_TURNS_CAP = 200` per-file turn cap.
- Refcounted case-normalized per-thread locking (`_LOCKS`), Windows `samefile` canonical `thread_id` preservation, synchronous clearing (`clear_sessions`), and lock-coordinated asynchronous clearing (`clear_sessions_async`).
- Turn-closing via `apply_prior_answer()`, assistant-content fallback resolution via `assistant_content_for_turn()`, and linear `O(T)` per-provider `messages[]` compaction via `build_messages()`.

Boundary: session files remain local on the MCP host, while reconstructed turn messages are sent to every selected panel provider on subsequent turns and successful panel answers plus the question are sent to the selected analysis judge. Keeping session history and answers fully on-prem requires both an all-local panel and a local (or unset) analysis judge, and using the `local-only` preset also disables environment proxy inheritance ([Configuration](../configuration/README.md)). Pre-flight validation (depth guard, preset lookup, panel resolution, `local-only` locality, and proxy-free client enforcement) runs in [Deliberation](../deliberation/README.md) before any session lock acquisition or file write.

## How it behaves

- **Storage, locking, and degradation:** Validated threads write atomically to `~/.imladris/sessions/<thread_id>.json` with mode `0600` and a 200-turn cap, serialize concurrent turns through refcounted case-normalized `_LOCKS`, preserve canonical stored casing across case-insensitive filesystems via `samefile`, and degrade load or write failures into `meta.session_warning` without aborting the deliberation ([Storage and locking](storage-and-locking.md)).
- **Explicit clearing:** Session files persist until cleared through `clear_sessions_async()` (MCP, waiting for active per-thread locks) or `clear_sessions()` (CLI, evicting idle locks while preserving active in-process locks); Imladris performs no automatic cross-thread pruning ([Storage and locking](storage-and-locking.md#clearing)).
- **Replay and per-provider compaction:** Before fan-out, `apply_prior_answer()` closes the latest stored turn inside the load-error guard, `assistant_content_for_turn()` resolves assistant text with an `Analysis`-summary and placeholder fallback, `build_messages()` trims older turns in linear `O(T)` time against `defaults.session_max_turns` and each provider's context window times `defaults.budget_warning_ratio` (reporting `compacted` and `meta.compacted_providers`), and `ok == 0` turns skip `append_turn()` while persisting an updated `prior_answer` onto the preceding succeeded turn ([Replay and compaction](replay-and-compaction.md)).

## Where to change it

| Change | Start in |
|---|---|
| Session path resolution, `thread_id` validation, atomic JSON writes, or `PERSISTED_TURNS_CAP` | `orchestrator/sessions.py` |
| Refcounted `_LOCKS`, Windows `samefile` matching, or `clear_sessions` / `clear_sessions_async` | `orchestrator/sessions.py` |
| `apply_prior_answer()`, `assistant_content_for_turn()`, or `build_messages()` compaction | `orchestrator/sessions.py` |
| Session lock lifecycle, `meta.session_warning`, per-provider `build_messages()` calls, or `append_turn()` timing | `orchestrator/panel.py` ([Deliberation](../deliberation/README.md)) |
| `THREAD_ID_PATTERN` or `DeliberateRequest` / `DeliberationResponse` session fields | `orchestrator/models.py` ([Deliberation](../deliberation/README.md)) |
| `defaults.session_max_turns` or `defaults.budget_warning_ratio` | `orchestrator/settings.py` ([Configuration](../configuration/README.md)) |

## Source and verification

| Behavior | Implementation | Tests |
|---|---|---|
| [Storage and locking](storage-and-locking.md) | `orchestrator/sessions.py`, `orchestrator/panel.py` (`run_deliberation`), `orchestrator/mcp_server.py` (`imladris_clear_sessions`), `orchestrator/cli/app.py` (`clear_sessions_command`) | `orchestrator/tests/test_sessions.py`, `orchestrator/tests/test_panel.py`, `orchestrator/tests/test_mcp.py`, `orchestrator/tests/test_cli_app.py` |
| [Replay and compaction](replay-and-compaction.md) | `orchestrator/sessions.py`, `orchestrator/panel.py` (`_build_chat_requests`, `run_deliberation`) | `orchestrator/tests/test_sessions.py`, `orchestrator/tests/test_panel.py`, `orchestrator/tests/test_models.py` |

## Outcomes to preserve

| Outcome | How to check it | Proving test |
|---|---|---|
| Invalid or path-escaping `thread_id` values fail before touching disk | Pass empty, traversal, or over-64-character ids to `session_path()` and `DeliberateRequest` | `orchestrator/tests/test_sessions.py::test_thread_id_validation_and_path_containment`, `orchestrator/tests/test_models.py::test_thread_id_pattern_is_enforced`, `orchestrator/tests/test_mcp.py::test_invalid_thread_id_returns_typed_envelope_not_toolerror` |
| Session JSON writes atomically with no `.tmp` residue and round-trips through load and clear | Write, load, and clear a thread under an isolated root | `orchestrator/tests/test_sessions.py::test_session_write_load_clear` |
| Stored turns stay bounded at `PERSISTED_TURNS_CAP` (`200`), keeping the newest turns | Append `225` turns and verify slice bounds | `orchestrator/tests/test_sessions.py::test_persisted_turns_are_capped_keeping_newest` |
| Same-thread turns serialize and idle locks evict cleanly after contention or cancellation | Run overlapping and cancelled `session_lock()` tasks and inspect `active_session_lock_count()` | `orchestrator/tests/test_sessions.py::test_session_lock_serializes_same_thread`, `orchestrator/tests/test_sessions.py::test_session_lock_evicts_after_release_and_preserves_waiting_callers`, `orchestrator/tests/test_sessions.py::test_session_lock_cancellation_evicts_cleanly` |
| Case-variant `thread_id` calls on Windows share one lock and preserve canonical casing and history | Run `"CaseThread"` then `"casethread"` on Windows and confirm replay without warning | `orchestrator/tests/test_sessions.py::test_session_lock_serializes_case_variants_on_windows`, `orchestrator/tests/test_sessions.py::test_windows_case_variant_thread_id_preserves_session_history` |
| Async clearing waits for active single-thread and uncreated turns; sync clearing preserves active in-process locks | Invoke `clear_sessions_async()`, `imladris_clear_sessions`, and `clear_sessions()` during an active turn | `orchestrator/tests/test_sessions.py::test_clear_sessions_async_waits_for_active_turn_single_thread`, `orchestrator/tests/test_sessions.py::test_clear_sessions_async_all_waits_for_inflight_uncreated_thread`, `orchestrator/tests/test_sessions.py::test_sync_clear_sessions_preserves_active_lock_serialization`, `orchestrator/tests/test_mcp.py::test_mcp_clear_sessions_waits_for_active_session_lock` |
| `load_session()` failures (invalid JSON, non-object root, non-list `turns`, non-object turn entries, mismatched `thread_id`) and `write_session()` failures degrade into `meta.session_warning` without failing deliberation | Corrupt session JSON, insert non-object turn entries, or fail `load_session()` / `write_session()` inside `run_deliberation()` | `orchestrator/tests/test_panel.py::test_corrupt_session_store_degrades_to_fresh_turn`, `test_corrupt_session_turn_entries_degrade_with_warning`, `test_session_write_failure_returns_response_with_warning`, `test_session_double_failure_preserves_both_warnings`, `orchestrator/tests/test_sessions.py::test_load_session_rejects_non_object_turns_and_apply_prior_answer_is_safe` |
| Complete panel failures (`ok == 0`) skip `append_turn()`, ignore unanswered historical failed turns when targeting `prior_answer`, and write to disk only when `prior_answer` updates a preceding succeeded turn | Trigger `ok == 0` on turn 1, on turn 2 with and without `prior_answer`, on sessions containing historical failed turns, and on a corrupt session file | `orchestrator/tests/test_panel.py::test_all_panels_failed_does_not_persist_empty_session_turn`, `test_prior_answer_skips_historical_failed_turns_on_disk`, `orchestrator/tests/test_sessions.py::test_apply_prior_answer_skips_historical_failed_turns` |
| Pre-flight failures (`local-only`, unknown or undefined empty preset, depth cap) leave saved sessions untouched | Seed a session file and trigger pre-flight rejections with `prior_answer` set | `orchestrator/tests/test_panel.py::test_unknown_preset_fails_closed_with_zero_outbound_hits_and_no_session_mutation`, `orchestrator/tests/test_panel.py::test_local_only_rejects_remote_panel_override_before_session_mutation`, `orchestrator/tests/test_panel.py::test_depth_cap_does_not_mutate_existing_session` |
| Prior-answer closing, fallback summaries, and linear per-provider compaction respect turn and context budgets | Replay turns across heterogeneous context windows and verify linear `assistant_content_for_turn()` calls and `meta.compacted_providers` | `orchestrator/tests/test_sessions.py::test_prior_answer_analysis_and_placeholder_fallbacks`, `orchestrator/tests/test_sessions.py::test_build_messages_compacts_and_applies_prior_answer`, `orchestrator/tests/test_sessions.py::test_build_messages_linear_compaction_respects_token_target`, `orchestrator/tests/test_panel.py::test_session_compaction_is_per_provider_and_budget_uses_messages` |

## Surface

Sessions has no entry point of its own; [Deliberation](../deliberation/README.md#surface) lists the MCP entry points that reach it (`imladris`, `/council-session`, `imladris_clear_sessions`), and [Configurator](../configurator/README.md#surface) lists the CLI entry point (`imladris clear-sessions`).

## Architectural decisions

- [Local JSON Council Sessions with Explicit Clearing](../../adr/0300-local-json-sessions-with-explicit-clearing.md)

## Topics

- [Storage and locking](storage-and-locking.md): Session file layout, `thread_id` validation, path containment, atomic `0600` writes, `PERSISTED_TURNS_CAP`, refcounted case-normalized `_LOCKS`, Windows `samefile` canonical preservation, clearing, and store degradation.
- [Replay and compaction](replay-and-compaction.md): `apply_prior_answer()`, `assistant_content_for_turn()` fallback chain, linear `O(T)` per-provider `build_messages()` compaction, compaction metadata, and turn persistence on `ok == 0`.
