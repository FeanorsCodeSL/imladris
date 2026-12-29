# Replay and compaction
[Sessions](README.md) · [System specification](../README.md)

Owns closing prior turns from `prior_answer`, resolving stored assistant messages through the fallback chain, linear `O(T)` per-provider `messages[]` compaction in `build_messages()`, compaction metadata and session budget reporting, and post-deliberation turn persistence. Read this topic when changing history reconstruction, compaction thresholds, or session turn recording.

## Closing prior turns and assistant fallback

Before panel requests are built, `run_deliberation()` (`orchestrator/panel.py`) calls `apply_prior_answer(session, request.prior_answer)` (`orchestrator/sessions.py`) inside the session-load `try/except` guard:

1. If `prior_answer` is `None`, empty, or whitespace-only, return `False` without mutating `session`.
2. Read `turns = session.get("turns")`. If `turns` is not a non-empty `list` whose elements are all `dict`s, return `False` without mutating `session`. On turn 1 (or after a failed load that reset `turns` to `[]`), `prior_answer` has no target turn and is ignored.
3. Scan `reversed(turns)` for the latest turn that is not an unanswered historical failed turn (a turn carrying explicit empty `panel_raw: []`, falsy `analysis`, and no non-blank `assistant`/`prior_answer`). If no target turn exists or `target.get("assistant") == prior_answer`, return `False` without mutating `session`; otherwise set `target["assistant"] = prior_answer` and return `True`.

When replaying stored history into OpenAI `messages[]`, each stored turn's user message is constructed with `_user_content(old_prompt, old_context)` where `old_prompt = str(turn.get("user") or turn.get("prompt") or "")` and `old_context = turn.get("context")`, yielding `f"{old_prompt}\n\nCONTEXT:\n{old_context}"` when `old_context` is truthy or `old_prompt` otherwise.

`assistant_content_for_turn(turn)` resolves each stored turn's assistant message through a three-step fallback chain:

1. **Authored answer:** Read `turn.get("assistant", turn.get("prior_answer"))` (checking `"prior_answer"` when the `"assistant"` key is absent). If the value is a `str` with non-whitespace content, return its stripped text.
2. **Compact `Analysis` summary:** Call `_analysis_summary(turn.get("analysis"))`, validating the dict with `Analysis.model_validate()` and catching any validation error as `None`. When valid, join non-empty lines from:
   - `"Consensus: " + "; ".join(parsed.consensus[:3])`
   - `"Confidence: " + parsed.confidence_notes`
   - `"Blind spots: " + "; ".join(parsed.blind_spots[:3])`
3. **Placeholder fallback:** Return `"Previous council turn completed, but no final answer or analysis was stored."`

## Linear per-provider compaction flow

In `_build_chat_requests()` (`orchestrator/panel.py`), Imladris calls `build_messages()` once per panel provider using `SYSTEM` (`"Answer independently and thoroughly. Do not refer to other panelists."`), `request.prompt`, `request.context`, `max_history_turns = config.defaults.session_max_turns` (default `12`), `context_window = resolve_provider_context_window(provider_config)` ([Catalog and budget](../catalog-and-budget/README.md)), `expected_output_tokens = request.max_tokens or config.defaults.max_tokens or 0`, and `warning_ratio = config.defaults.budget_warning_ratio` (default `0.75`).

`build_messages()` (`orchestrator/sessions.py`) runs in linear `O(T)` time over the kept turns:

1. Filter `session.get("turns", [])` to `dict` entries and slice the newest `max_history_turns` entries (`[]` when `max_history_turns <= 0`); set `omitted = len(turns) - len(kept_turns)`.
2. Build `system_msg` (`ChatMessage(role="system", content=system)`) and `current_user_msg` (`ChatMessage(role="user", content=_user_content(prompt, context))`).
3. Precompute each kept turn once: build its `(user_msg, assistant_msg)` pair, invoke `assistant_content_for_turn(turn)` once, and cache `turn_tokens = estimate_text_tokens(user_msg.content) + estimate_text_tokens(assistant_msg.content)`.
4. Compute `base_tokens = estimate_text_tokens(system_msg.content) + estimate_text_tokens(current_user_msg.content) + expected_output_tokens` and `kept_tokens = sum(turn_tokens)`.
5. When `context_window is not None`, compute `target_tokens = max(1, int(context_window * warning_ratio))` and advance `start_index` from `0` while `start_index < len(prepared_turns)`:
   - Compute `notice_tokens = estimate_text_tokens(_compaction_notice(omitted).content)` when `omitted > 0`, else `0`.
   - Stop when `base_tokens + notice_tokens + kept_tokens <= target_tokens`.
   - Otherwise drop the oldest remaining turn by subtracting its cached `turn_tokens` from `kept_tokens` and incrementing both `start_index` and `omitted`.
6. Assemble `messages` as `[system_msg]`, followed by `_compaction_notice(omitted)` (`ChatMessage(role="assistant", content=f"Earlier council history was compacted; {omitted} turns were omitted.")`) whenever `omitted > 0`, followed by each `(user_msg, assistant_msg)` pair from `prepared_turns[start_index:]`, ending with `current_user_msg`.
7. Return `(messages, omitted > 0)`.

Token estimation delegates to `estimate_text_tokens()` (`0` for empty text, else `max(1, (len(text) + 3) // 4)`) in [Catalog and budget](../catalog-and-budget/README.md). `estimate_messages_tokens(messages, expected_output_tokens)` sums `estimate_text_tokens(message.content)` across all `messages` plus `expected_output_tokens`.

## Compaction metadata, budgets, and turn persistence

- **Per-provider compaction:** Because each provider resolves its own `context_window`, one panel member can receive compacted history while a larger-window member receives more turns in the same deliberation.
- **Response fields:** `_run_deliberation()` (`orchestrator/panel.py`) sets `response.thread_id = request.thread_id`, `response.compacted = any(compacted_by_provider.values())`, `response.meta["compacted"] = compacted`, and `response.meta["compacted_providers"]` to the sorted list of provider ids whose `messages[]` had turns omitted.
- **Session budgets and cost fallback:** In session mode, `_budget_meta()` classifies each panel provider using its `estimate_messages_tokens()` total rather than only the current prompt and context, and `_sent_input_text()` counts the full reconstructed `messages[]` text when a provider omits usage counts.
- **Turn persistence on `ok > 0`:** After `_run_deliberation()` returns with `response.meta.get("ok", 0) > 0`, `run_deliberation()` (`orchestrator/panel.py`) calls `append_turn()` with `prompt`, `context`, `raw_answers=response.raw_answers`, `analysis=response.analysis`, and `compacted=response.compacted`, storing `"assistant": None` until a subsequent turn passes `prior_answer`, and then calls `write_session(session)` ([Storage and locking](storage-and-locking.md)).
- **Turn persistence on `ok == 0`:** When every panel provider fails (`response.meta.get("ok", 0) == 0`), `run_deliberation()` skips `append_turn()` so empty failed turns never enter session history. If `apply_prior_answer()` updated the preceding succeeded turn's `"assistant"` field, `write_session(session)` persists that closing answer onto the existing thread; otherwise (turn 1 failure, omitted or unchanged `prior_answer`, or failed session load), `write_session()` is skipped and disk stays untouched.

## Limits

- `defaults.session_max_turns` defaults to `12` (`ge=1` in `Defaults`); `defaults.budget_warning_ratio` defaults to `0.75` (`0 < ratio < budget_error_ratio`).
- When a provider's resolved `context_window` is `None` (`unknown`), only `max_history_turns` caps history; token-target compaction does not run.
- Compaction omits historical turns only and never truncates `system_msg` or `current_user_msg`, even when `base_tokens + notice_tokens` exceeds `target_tokens`.
- `DeliberateRequest` limits `prior_answer` to `100,000` characters (`orchestrator/models.py`).

## Decision

[Local JSON Council Sessions with Explicit Clearing](../../adr/0300-local-json-sessions-with-explicit-clearing.md)
