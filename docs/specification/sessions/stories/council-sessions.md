# Council sessions
[Sessions](../README.md) · [User stories](../../stories.md)

Stateful multi-turn deliberations let you carry an ongoing discussion with the council under a thread identifier, omit older turns when long threads grow toward a model's context target, preserve saved history safely on Windows, and clear saved threads whenever you choose.

## User Stories

### Multi-turn continuity

#### SES-01 — Continue a council conversation across turns

**Story.** As a person consulting the council on an evolving question, I want each follow-up turn in the same thread to remember my earlier questions and my last final answer, so that the council builds on our discussion instead of starting over.

- **AC1:** Given a conversation started with a valid thread identifier, when I ask a follow-up question in the same thread and pass back my last authored answer, then the council receives the earlier question and my last answer as conversation history.
- **AC2:** Given a prior turn where I omit my last authored answer, when I ask a follow-up question in the same thread, then the council falls back to a concise summary of the stored analysis or a short placeholder note instead of failing.
- **AC3:** Given a thread identifier with unsupported characters, path separators, or more than 64 characters, when I start or continue a session, then the request is rejected cleanly without touching local session files.
- **AC4:** Given a session turn where every panel model fails, when the deliberation finishes, then no failed empty turn is appended to thread history; if I provided a prior answer for an earlier succeeded turn, that closing answer is saved without creating or overwriting files when no prior turn changed.

#### SES-02 — Keep saved history intact on case-insensitive systems

**Story.** As a Windows user continuing a saved council thread, I want uppercase and lowercase variations of the same thread identifier to refer to one conversation, so that a capitalization difference never discards earlier turns.

- **AC1:** Given an existing thread saved under one capitalization on Windows, when I continue the conversation using a different capitalization of that thread identifier, then Imladris replays the saved history and keeps the original thread identifier intact without reporting a session warning.
- **AC2:** Given two simultaneous requests using different capitalizations of the same thread identifier on Windows, when both acquire the session lock at the same time, then the second waits until the first finishes and releases the lock.

### Long-thread history management

#### SES-03 — Trim older turns for long conversations

**Story.** As a person running a long multi-turn council session, I want older turns to be omitted automatically when history grows past the turn limit or toward a model's context target, so that follow-up questions keep working without manual cleanup.

- **AC1:** Given a thread with more turns than the configured history limit or context target, when I ask a follow-up question, then the oldest stored turns are omitted, a short compaction notice is included, and the deliberation response indicates that history was compacted (while keeping the current prompt intact).
- **AC2:** Given panel models with different context-window sizes in the same session, when the conversation grows too large for a smaller model, then only the smaller model receives compacted history while larger models retain more turns.
- **AC3:** Given a thread that accumulates turns past the local storage limit, when new turns are saved, then Imladris keeps only the newest turns so local session files stay bounded.

#### SES-04 — Degrade safely when local session loading or saving fails

**Story.** As a person relying on the council for an answer, I want invalid JSON or unwritable local session storage to attach a warning rather than block my deliberation, so that common local disk errors do not stop me from getting panel answers.

- **AC1:** Given a local session file containing invalid JSON or malformed turn entries that fail session loading, when I send a follow-up question for that thread, then the council answers as a fresh turn and attaches a session warning instead of crashing.
- **AC2:** Given a session file that cannot be saved to disk, when the council finishes answering, then I still receive the full answer together with a session warning.
- **AC3:** Given a rejected local-only, invalid-preset, or depth-capped request targeting an existing thread, when validation fails before calling models, then the saved thread history remains unchanged.

### Explicit session clearing

#### SES-05 — Clear one or all saved sessions on demand

**Story.** As a person managing local council history, I want to clear a single thread or all saved threads on demand from my assistant or terminal, so that old conversations are deleted cleanly without disrupting active turns.

- **AC1:** Given saved session threads on disk, when I run `imladris clear-sessions` with a thread identifier or with no argument, then that thread or all saved threads are deleted and the command prints how many were cleared.
- **AC2:** Given an invalid thread identifier passed to `imladris clear-sessions`, when I run the command, then it prints an invalid thread identifier error and exits with a non-zero status.
- **AC3:** Given an active turn currently running for a thread, when my assistant invokes session clearing for that thread or for all threads, then clearing waits for the active turn to finish before deleting the session file.

## Test contract

| Story | Criterion | Test |
|---|---|---|
| SES-01 | AC1 | `orchestrator/tests/test_panel.py::test_session_mode_reconstructs_messages_and_stores_turns`, `orchestrator/tests/test_sessions.py::test_build_messages_compacts_and_applies_prior_answer`, `orchestrator/tests/test_mcp.py::test_council_session_prompt_states_thread_id_format` |
| SES-01 | AC2 | `orchestrator/tests/test_sessions.py::test_prior_answer_analysis_and_placeholder_fallbacks` |
| SES-01 | AC3 | `orchestrator/tests/test_sessions.py::test_thread_id_validation_and_path_containment`, `orchestrator/tests/test_mcp.py::test_invalid_thread_id_returns_typed_envelope_not_toolerror`, `orchestrator/tests/test_models.py::test_thread_id_pattern_is_enforced` |
| SES-01 | AC4 | `orchestrator/tests/test_panel.py::test_all_panels_failed_does_not_persist_empty_session_turn`, `orchestrator/tests/test_panel.py::test_prior_answer_skips_historical_failed_turns_on_disk`, `orchestrator/tests/test_sessions.py::test_apply_prior_answer_skips_historical_failed_turns` |
| SES-02 | AC1 | `orchestrator/tests/test_sessions.py::test_windows_case_variant_thread_id_preserves_session_history` |
| SES-02 | AC2 | `orchestrator/tests/test_sessions.py::test_session_lock_serializes_case_variants_on_windows` |
| SES-03 | AC1 | `orchestrator/tests/test_sessions.py::test_build_messages_compacts_and_applies_prior_answer`, `orchestrator/tests/test_sessions.py::test_build_messages_compacts_against_context_window`, `orchestrator/tests/test_sessions.py::test_build_messages_linear_compaction_respects_token_target`, `orchestrator/tests/test_panel.py::test_session_compaction_is_per_provider_and_budget_uses_messages` |
| SES-03 | AC2 | `orchestrator/tests/test_panel.py::test_session_compaction_is_per_provider_and_budget_uses_messages` |
| SES-03 | AC3 | `orchestrator/tests/test_sessions.py::test_persisted_turns_are_capped_keeping_newest` |
| SES-04 | AC1 | `orchestrator/tests/test_panel.py::test_corrupt_session_store_degrades_to_fresh_turn`, `orchestrator/tests/test_panel.py::test_corrupt_session_turn_entries_degrade_with_warning`, `orchestrator/tests/test_sessions.py::test_load_session_rejects_non_object_turns_and_apply_prior_answer_is_safe` |
| SES-04 | AC2 | `orchestrator/tests/test_panel.py::test_session_write_failure_returns_response_with_warning`, `orchestrator/tests/test_panel.py::test_session_double_failure_preserves_both_warnings` |
| SES-04 | AC3 | `orchestrator/tests/test_panel.py::test_unknown_preset_fails_closed_with_zero_outbound_hits_and_no_session_mutation`, `orchestrator/tests/test_panel.py::test_local_only_rejects_remote_panel_override_before_session_mutation`, `orchestrator/tests/test_panel.py::test_depth_cap_does_not_mutate_existing_session` |
| SES-05 | AC1 | `orchestrator/tests/test_cli_app.py::test_clear_sessions_command_clears_local_session_files`, `orchestrator/tests/test_sessions.py::test_session_write_load_clear` |
| SES-05 | AC2 | `orchestrator/tests/test_cli_app.py::test_clear_sessions_command_rejects_invalid_thread_id_cleanly` |
| SES-05 | AC3 | `orchestrator/tests/test_mcp.py::test_mcp_clear_sessions_waits_for_active_session_lock`, `orchestrator/tests/test_sessions.py::test_clear_sessions_async_waits_for_active_turn_single_thread`, `orchestrator/tests/test_sessions.py::test_clear_sessions_async_all_waits_for_inflight_uncreated_thread` |
