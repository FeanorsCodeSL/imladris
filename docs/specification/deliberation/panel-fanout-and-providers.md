# Panel fan-out and providers
[Deliberation](README.md) · [System specification](../README.md)

Owns deliberation pre-flight validation, effective panel and judge resolution, `local-only` client verification, session-mode request construction, concurrent panel fan-out, the `ChatProvider` protocol seam, `FakeChatProvider`, and `OpenAiCompatibleProvider` request formatting and retry policy. Read this before editing `orchestrator/panel.py`, `orchestrator/providers/`, `orchestrator/interfaces.py`, or `orchestrator/fakes.py`.

## Pre-flight and plan resolution

`run_deliberation(request, config, *, http_client=None, local_http_client=None)` (`orchestrator/panel.py`) validates the request before acquiring any session lock, mutating session history, or sending outbound HTTP traffic:

1. `_preflight()` compares `request.depth >= config.defaults.max_depth`. When capped, it returns `failure_response(..., failure="fusion_invocation_capped", error="max recursion depth exceeded")`.
2. `_resolve_plan()` selects `preset_name = request.preset if request.preset is not None else config.defaults.preset`. When `preset_name is not None` (including `""`), it requires `preset_name in config.presets`; an unknown preset fails closed with `failure="unexpected_error"`.
3. `_resolve_panel()` selects panel provider IDs in precedence order: `request.panel` -> `preset.panel` -> all enabled providers in `config.providers` with `"panel"` in `roles`. It rejects empty lists, more than 8 members, duplicates, unknown or disabled IDs, and providers lacking the `"panel"` role.
4. `_resolve_analysis_id()` resolves `analysis_id` in precedence order: `request.analysis_model` -> `preset.analysis` -> `config.defaults.analysis_model`.
5. When `preset_name == "local-only"`, `_resolve_plan()` verifies `is_local_base_url(base_url)` ([Configuration](../configuration/README.md)) for every resolved panel member and, when `analysis_id` resolves to an enabled provider, for the analysis provider as well. Any off-prem provider fails closed with `failure="unexpected_error"`.
6. When `preset_name == "local-only"`, `_resolve_local_only_client(local_http_client, http_client)` validates any caller-supplied client via `_validate_local_only_client()` before touching sessions. If neither `_transport` nor any value in `_mounts` is an `httpx2.AsyncHTTPTransport` (for example, `httpx2.MockTransport` in tests), the client passes unchanged. Otherwise, any client with `trust_env == True` or a transport whose `_pool` class name ends with `"Proxy"` raises `ValueError`.

## Session handoff and request construction

When `request.thread_id` is set, `run_deliberation()` wraps execution in `async with session_lock(request.thread_id)` ([Sessions](../sessions/README.md)):

1. Calls `load_session(request.thread_id)` and `prior_answer_applied = apply_prior_answer(session, request.prior_answer)` inside one load-error guard. On any exception, initializes an empty in-memory session `{"thread_id": request.thread_id, "turns": []}`, keeps `prior_answer_applied = False`, and records `session_warning = f"session load failed: {type(exc).__name__}"`.
2. Runs `_run_deliberation(..., session=session, plan=plan)`.
3. Copies `session_warning` to `response.meta["session_warning"]` when loading failed.
4. When `response.meta.get("ok", 0) > 0`, calls `append_turn(...)` and writes `session` via `write_session(session)`. When `response.meta.get("ok", 0) == 0`, skips `append_turn(...)` so failed empty turns never enter session history, and calls `write_session(session)` only when `prior_answer_applied` is `True` (persisting the closing `prior_answer` onto the preceding succeeded turn without creating or overwriting files when no prior turn changed). If writing fails, `response.meta["session_warning"]` appends `session write failed: <ExcType>`, joined with `"; "` when a load warning is also present.

`_build_chat_requests()` computes `max_tokens = request.max_tokens or config.defaults.max_tokens` and `temperature = request.temperature if request.temperature is not None else config.defaults.temperature`:

- **One-shot (`session is None`)**: every panelist receives the same `ChatRequest` with `system = SYSTEM` (`"Answer independently and thoroughly. Do not refer to other panelists."`), `user = prompt` or `f"{prompt}\n\nCONTEXT:\n{context}"`, `messages = None`, `max_tokens`, `temperature`, and `reasoning_effort`.
- **Session mode (`session is not None`)**: calls `build_messages()` ([Sessions](../sessions/README.md)) independently per provider using `resolve_provider_context_window()` ([Catalog and budget](../catalog-and-budget/README.md)), recording per-provider compaction in `compacted_by_provider` and message token estimates in `session_estimates`. `DeliberationResponse.compacted` and `meta["compacted"]` are `True` when any provider compacts history; `meta["compacted_providers"]` holds the sorted list of compacted provider IDs.

## Concurrent fan-out and deadline budget

1. `_run_deliberation()` captures `started = time.perf_counter()` and one monotonic `deadline = monotonic() + (request.timeout_s or config.defaults.timeout_s)` shared across all panel calls and the judge call.
2. Inside an `AsyncExitStack`, selects the HTTP client: for `"local-only"`, the validated injected client or a scoped `build_async_http_client(trust_env=False)`; otherwise `http_client` or a scoped `build_async_http_client(trust_env=True)`.
3. Instantiates each panel provider via `build_provider(provider_desc[pid], client)` (`orchestrator/providers/factory.py`) and runs `asyncio.gather(*(_call_provider(p, chat_requests[p.id], deadline) for p in providers))`.
4. `_call_provider()` checks `remaining = deadline - monotonic()`. If `remaining <= 0`, it skips the call and returns `ChatResult(status="error", error="overall deadline exceeded")`. Otherwise it awaits `asyncio.wait_for(provider.complete(chat_request, deadline=deadline), timeout=remaining)` and catches every `Exception` into `ChatResult(status="error", error=str(exc) or type(exc).__name__)`.
5. `_budget_meta()` builds `meta["budget"]` per panel provider from `classify_budget()` over `session_estimates` in session mode, or `estimate_provider_budget()` in one-shot mode ([Catalog and budget](../catalog-and-budget/README.md)).

## Provider contract and OpenAI-compatible retry loop

`ChatProvider` (`orchestrator/interfaces.py`) defines the minimal `Protocol` seam (`id: str`, `model: str`, `async def complete(request: ChatRequest, *, deadline: float) -> ChatResult`). `FakeChatProvider` (`orchestrator/fakes.py`) implements deterministic responses, delays, errors, and request recording for offline tests.

`build_provider()` (`orchestrator/providers/factory.py`) returns `OpenAiCompatibleProvider` (`orchestrator/providers/openai_compatible.py`) for every valid descriptor kind (`"openai"` and its alias `"openrouter"`).

1. `_client()` constructs `AsyncOpenAI(base_url=descriptor.base_url, api_key=descriptor.api_key or "none", max_retries=0, default_headers=dict(descriptor.headers), http_client=self.client)`, targeting `POST {base_url}/chat/completions` with OpenAI SDK retries disabled and no `X-Imladris-Depth` header.
2. `_build_kwargs()` populates `model`, `messages` (verbatim `request.messages` when present, else `[system, user]`), optional `max_tokens` (when truthy), optional `temperature` (when not `None`), and optional `extra_body={"reasoning_effort": request.reasoning_effort}` (when truthy).
3. `complete()` runs up to `max_attempts = descriptor.max_retries + 1`:
   - Before each attempt, checks `remaining = deadline - time.monotonic()`. If `remaining <= 0`, stops with `"overall deadline exceeded"`.
   - Calls `client.chat.completions.create(**kwargs, timeout=min(descriptor.timeout_s, remaining))`.
   - On success, `_success_result()` extracts `choices[0].message.content` (default `""`), `finish_reason`, `completion.model or descriptor.model`, and `TokenUsage` coercing `None` token fields to `0`.
   - On `APIStatusError`, formats `HTTP <status_code>: <response.text[:200]>` (falling back to `exc.message`). Statuses in `_RETRYABLE_STATUSES = {408, 409, 425, 429}` and all `status_code >= 500` are retryable; all other 4xx codes (such as `400`, `401`, `403`, `404`, `422`) return immediately as terminal errors.
   - On `APIConnectionError` (including timeout subclasses), marks the attempt retryable.
   - On any other `Exception` (including `APIResponseValidationError`), returns a terminal error `ChatResult` without retrying and without raising.
4. Before retrying (`attempt + 1 < max_attempts`), `_backoff(attempt, deadline)` computes `wait = min(2.0, 0.2 * (2**attempt)) + secrets.randbelow(101) / 1000` (exponential base `0.2s`, `0.4s`, `0.8s`, `1.6s`, capped at `2.0s`, plus `0`–`0.1s` cryptographic jitter). If `time.monotonic() + wait >= deadline`, `_backoff()` returns `False` without sleeping and `complete()` returns the last error immediately.

## Limits

- Effective panel size is bounded to 1–8 unique enabled `"panel"`-role providers.
- Every provider speaks OpenAI-compatible `POST {base_url}/chat/completions`; no provider-specific protocol adapters exist.
- Per-attempt timeout is capped at `min(descriptor.timeout_s, remaining)` inside the shared overall deadline.
- Every non-local panel provider receives the full prompt and `CONTEXT:` block, and in session mode receives the reconstructed conversation history; only `"local-only"` enforces on-prem egress and direct no-proxy transport across both panel and judge.

## Decisions

- [Single OpenAI-Compatible Provider and Owned Retry Loop](../../adr/0202-single-openai-compatible-provider-and-owned-retry-loop.md)
- [Fail-Closed Presets and URL-Based Local-Only Enforcement](../../adr/0002-fail-closed-presets-and-local-only-enforcement.md)
- [Lifespan-Scoped HTTP Client, Refcounted Session Locks, and Cached Catalog Index](../../adr/0003-lifespan-http-client-and-refcounted-session-locks.md)
