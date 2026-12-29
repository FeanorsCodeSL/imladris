from __future__ import annotations

import asyncio
import http.cookiejar
import re
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass
from time import monotonic

import httpx2

from orchestrator.budget import (
    BudgetEstimate,
    classify_budget,
    estimate_provider_budget,
    resolve_provider_context_window,
)
from orchestrator.costing import CostInput, estimate_cost
from orchestrator.interfaces import ChatProvider
from orchestrator.judge import JudgeOutcome, build_judge_user, run_deliberation_judge
from orchestrator.models import (
    ChatRequest,
    ChatResult,
    DeliberateRequest,
    DeliberationResponse,
    PanelAnswer,
    RawAnswer,
)
from orchestrator.observability import get_logger
from orchestrator.providers.factory import build_provider
from orchestrator.sessions import (
    append_turn,
    apply_prior_answer,
    build_messages,
    estimate_messages_tokens,
    load_session,
    session_lock,
    write_session,
)
from orchestrator.settings import ImladrisConfig, ProviderDescriptor, is_local_base_url

SYSTEM = "Answer independently and thoroughly. Do not refer to other panelists."

CONTRACT_VERSION = "1"

log = get_logger("imladris.panel")

_FAILURE_PRIORITY = ("insufficient_credits", "rate_limited", "all_panels_failed")
_HTTP_CODE_RE = re.compile(r"\bHTTP (\d{3})\b")


class _NoOpCookieJar(http.cookiejar.CookieJar):
    def set_cookie(self, cookie):
        return None

    def extract_cookies(self, response, request):
        return None

    def add_cookie_header(self, request):
        return None


def build_async_http_client(*, trust_env: bool = True) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(cookies=_NoOpCookieJar(), trust_env=trust_env)


def _transport_uses_proxy(transport: object) -> bool:
    if not isinstance(transport, httpx2.AsyncHTTPTransport):
        return False
    pool = getattr(transport, "_pool", None)
    return pool is not None and type(pool).__name__.endswith("Proxy")


def _validate_local_only_client(client: httpx2.AsyncClient, *, param: str) -> httpx2.AsyncClient:
    transport = getattr(client, "_transport", None)
    mounts = getattr(client, "_mounts", {}) or {}
    transports = [transport, *mounts.values()]
    has_network_transport = any(isinstance(item, httpx2.AsyncHTTPTransport) for item in transports)
    if not has_network_transport:
        return client
    if client.trust_env or any(_transport_uses_proxy(item) for item in transports):
        raise ValueError(
            f"preset 'local-only' requires {param} to disable proxy environment inheritance "
            "(trust_env=False) and configure no proxy transports"
        )
    return client


def _resolve_local_only_client(
    local_http_client: httpx2.AsyncClient | None,
    http_client: httpx2.AsyncClient | None,
) -> httpx2.AsyncClient | None:
    if local_http_client is not None:
        return _validate_local_only_client(local_http_client, param="local_http_client")
    if http_client is not None:
        return _validate_local_only_client(http_client, param="http_client")
    return None


def _classify_one(error: str) -> str:
    """Classify a single provider error, preferring the structured ``HTTP <code>``
    prefix the provider emits over loose substring matches."""
    text = error.lower()
    code_match = _HTTP_CODE_RE.search(error)
    code = code_match.group(1) if code_match else None
    if code == "402" or any(t in text for t in ("insufficient", "quota", "payment required")):
        return "insufficient_credits"
    if code == "429" or "rate limit" in text or "rate-limit" in text or "too many requests" in text:
        return "rate_limited"
    return "all_panels_failed"


def _classify_failure(errors: list[str]) -> str:
    """Aggregate per-provider classifications by fixed priority (order-independent).

    An all-timeout batch folds into ``all_panels_failed`` by design (timeouts are not
    a distinct ``FailureKind``); each provider's own ``error`` still carries the
    timeout/deadline string for the host."""
    seen = {_classify_one(e) for e in errors if e}
    return next((kind for kind in _FAILURE_PRIORITY if kind in seen), "all_panels_failed")


def _log_error_kind(error: str | None) -> str | None:
    if not error:
        return None
    code_match = _HTTP_CODE_RE.search(error)
    if code_match:
        return f"HTTP {code_match.group(1)}"
    text = error.lower()
    if "overall deadline exceeded" in text:
        return "deadline_exceeded"
    if "timeout" in text:
        return "timeout"
    if "connection" in text:
        return "connection_error"
    return "provider_error"


def _log_judge_error_kind(error: str | None) -> str | None:
    if not error:
        return None
    code_match = _HTTP_CODE_RE.search(error)
    if code_match:
        return f"HTTP {code_match.group(1)}"
    text = error.lower()
    if "overall deadline exceeded" in text:
        return "deadline_exceeded"
    if "timeout" in text:
        return "timeout"
    if "connection" in text:
        return "connection_error"
    if "malformed json" in text:
        return "malformed_json"
    if "schema error" in text:
        return "schema_error"
    if (
        "judge-role" in text
        or "not an enabled provider" in text
        or "no analysis provider" in text
        or "no successful panel answers" in text
    ):
        return "config_error"
    return "judge_error"


def failure_response(
    question: str,
    *,
    failure: str,
    error: str,
    depth: int = 0,
    thread_id: str | None = None,
) -> DeliberationResponse:
    """Build a contract-stable failure envelope.

    Every non-success return (depth cap, resolution/config error, ``ok == 0``)
    carries the same ``meta`` key set as a successful run so a host can read
    ``meta["panel_size"]`` / ``meta["cost_estimate_usd"]`` unconditionally, plus a
    typed ``failure`` and an ``error`` message. Renders ``text`` so the host always
    has something to author from (invariant 6/7)."""
    basis = estimate_cost([], None)
    resp = DeliberationResponse(
        question=question,
        thread_id=thread_id,
        meta={
            "contract_version": CONTRACT_VERSION,
            "elapsed_ms": 0,
            "depth": depth,
            "panel_size": 0,
            "ok": 0,
            "failed": 0,
            "preset": None,
            "analysis_model": None,
            "budget": [],
            "compacted": False,
            "compacted_providers": [],
            "failure": failure,
            "error": error,
            "cost_estimate_usd": basis["usd"],
            "cost_basis": {k: v for k, v in basis.items() if k != "usd"},
        },
    )
    resp.text = _render(resp)
    log.warning("deliberation.failure", failure=failure, error=error[:200], depth=depth)
    return resp


def _resolve_panel(request: DeliberateRequest, config, preset) -> list[str]:
    if request.panel:
        ids = list(request.panel)
    elif preset:
        ids = list(preset.panel)
    else:
        ids = [p.id for p in config.providers if p.enabled and "panel" in p.roles]
    if not ids:
        raise ValueError("effective panel is empty")
    if len(ids) > 8:
        raise ValueError("effective panel exceeds 8 members")
    if len(ids) != len(set(ids)):
        raise ValueError("effective panel contains duplicate providers")
    provider_desc = config.provider_map()
    bad = [
        pid for pid in ids if pid not in provider_desc or "panel" not in provider_desc[pid].roles
    ]
    if bad:
        raise ValueError(f"unknown or non-panel providers: {bad}")
    return ids


def _budget_meta(
    request: DeliberateRequest,
    config: ImladrisConfig,
    panel_ids: list[str],
    *,
    session_estimates: dict[str, int] | None = None,
) -> list[dict]:
    expected_output = request.max_tokens or config.defaults.max_tokens or 0
    provider_desc = config.provider_map()
    budgets = []
    for pid in panel_ids:
        provider = provider_desc[pid]
        context_window = resolve_provider_context_window(provider)
        if session_estimates is not None and pid in session_estimates:
            state, ratio = classify_budget(
                session_estimates[pid],
                context_window,
                warning_ratio=config.defaults.budget_warning_ratio,
                error_ratio=config.defaults.budget_error_ratio,
            )
            budgets.append(
                BudgetEstimate(
                    provider_id=provider.id,
                    model=provider.model,
                    context_window=context_window,
                    estimated_tokens=session_estimates[pid],
                    state=state,
                    ratio=ratio,
                ).as_dict()
            )
            continue
        budgets.append(
            estimate_provider_budget(
                provider,
                prompt=request.prompt,
                context=request.context,
                context_window=context_window,
                expected_output_tokens=expected_output,
                warning_ratio=config.defaults.budget_warning_ratio,
                error_ratio=config.defaults.budget_error_ratio,
            ).as_dict()
        )
    return budgets


def _render_contradictions(contradictions) -> list[str]:
    lines = ["\n**Contradictions**"]
    for c in contradictions:
        lines.append(f"- *{c.topic}*")
        lines.extend(f"  - [{', '.join(p.ids)}] {p.claim}" for p in c.positions)
    return lines


def _render_analysis(an) -> list[str]:
    lines = ["\n## Analysis"]
    if an.consensus:
        lines.append("\n**Consensus**")
        lines.extend(f"- {c}" for c in an.consensus)
    if an.contradictions:
        lines.extend(_render_contradictions(an.contradictions))
    if an.partial_coverage:
        lines.append("\n**Partial coverage**")
        lines.extend(f"- [{', '.join(pc.ids)}] {pc.point}" for pc in an.partial_coverage)
    if an.unique_insights:
        lines.append("\n**Unique insights**")
        lines.extend(f"- [{u.id}] {u.insight}" for u in an.unique_insights)
    if an.blind_spots:
        lines.append("\n**Blind spots**")
        lines.extend(f"- {b}" for b in an.blind_spots)
    if an.confidence_notes:
        lines.append(f"\n**Confidence:** {an.confidence_notes}")
    return lines


def _render(resp: DeliberationResponse) -> str:
    lines = [f"# Imladris deliberation\n\n**Question:** {resp.question}\n"]
    lines.append("## Panel")
    for a in resp.panel:
        suffix = f" — {a.error}" if a.error else ""
        lines.append(f"- **{a.id}** ({a.status}, {a.latency_ms} ms){suffix}")
    if resp.analysis:
        lines.extend(_render_analysis(resp.analysis))
    if resp.raw_answers:
        lines.append("\n## Raw answers")
        for r in resp.raw_answers:
            lines.append(f"\n### {r.id}\n{r.answer}")
    return "\n".join(lines)


def _resolve_analysis_id(request: DeliberateRequest, preset, config: ImladrisConfig) -> str | None:
    return request.analysis_model or (
        (preset.analysis if preset else None) or config.defaults.analysis_model
    )


@dataclass(frozen=True)
class _ResolvedPlan:
    preset_name: str | None
    panel_ids: list[str]
    analysis_id: str | None


def _resolve_plan(
    request: DeliberateRequest,
    config: ImladrisConfig,
    provider_desc: dict[str, ProviderDescriptor],
) -> _ResolvedPlan:
    preset_name = request.preset if request.preset is not None else config.defaults.preset
    preset = None
    if preset_name is not None:
        preset = config.presets.get(preset_name)
        if preset is None:
            raise ValueError(f"unknown preset: {preset_name!r}")
    panel_ids = _resolve_panel(request, config, preset)
    analysis_id = _resolve_analysis_id(request, preset, config)
    if preset_name == "local-only":
        remote_panel = [
            pid for pid in panel_ids if not is_local_base_url(provider_desc[pid].base_url)
        ]
        if remote_panel:
            raise ValueError(
                f"preset 'local-only' forbids off-prem panel providers: {remote_panel}"
            )
        if analysis_id is not None:
            analysis_desc = provider_desc.get(analysis_id)
            if analysis_desc is not None and not is_local_base_url(analysis_desc.base_url):
                raise ValueError(
                    f"preset 'local-only' forbids off-prem analysis_model: {analysis_id!r}"
                )
    return _ResolvedPlan(
        preset_name=preset_name,
        panel_ids=panel_ids,
        analysis_id=analysis_id,
    )


def _preflight(
    request: DeliberateRequest,
    config: ImladrisConfig,
) -> tuple[_ResolvedPlan | None, DeliberationResponse | None]:
    if request.depth >= config.defaults.max_depth:
        return None, failure_response(
            request.prompt,
            failure="fusion_invocation_capped",
            error="max recursion depth exceeded",
            depth=request.depth,
            thread_id=request.thread_id,
        )
    provider_desc = config.provider_map()
    try:
        return _resolve_plan(request, config, provider_desc), None
    except ValueError as exc:
        return None, failure_response(
            request.prompt,
            failure="unexpected_error",
            error=str(exc),
            depth=request.depth,
            thread_id=request.thread_id,
        )


def _resolve_analysis_provider(
    analysis_id: str | None,
    provider_desc: dict[str, ProviderDescriptor],
    client: httpx2.AsyncClient,
) -> tuple[ChatProvider | None, str | None]:
    """Resolve the judge provider for ``analysis_id``, enforcing enablement **and**
    the ``judge`` role before building it.

    Config-time validation only covers ``defaults.analysis_model`` and
    ``preset.analysis``; a per-request ``analysis_model`` override bypasses it, so it
    must be re-checked here. Returns ``(provider, judge_error)``: on any mismatch the
    provider is ``None`` and a ``judge_error`` string is returned so the pipeline
    degrades gracefully (invariant 7) — the offending provider never receives the
    ``ANALYSIS_SYSTEM`` prompt and raw answers are still returned."""
    if not analysis_id:
        return None, None
    descriptor = provider_desc.get(analysis_id)
    if descriptor is None:
        return None, f"analysis_model {analysis_id!r} is not an enabled provider"
    if "judge" not in descriptor.roles:
        return None, f"analysis_model {analysis_id!r} is not a judge-role provider"
    return build_provider(descriptor, client), None


def _compose_user(prompt: str, context: str | None) -> str:
    return prompt if not context else f"{prompt}\n\nCONTEXT:\n{context}"


def _sent_input_text(chat_request: ChatRequest, fallback: str) -> str:
    """The text actually sent to a provider, for the missing-usage cost fallback: the
    full reconstructed history in session mode, else the composed one-shot prompt."""
    if chat_request.messages is not None:
        return "\n".join(message.content for message in chat_request.messages)
    return fallback


def _apply_cost(meta: dict, calls: list[CostInput], pricing) -> None:
    """Set the advisory ``cost_estimate_usd`` float plus the ``cost_basis`` detail
    (coverage + per-provider breakdown) on ``meta`` from one estimate."""
    basis = estimate_cost(calls, pricing)
    meta["cost_estimate_usd"] = basis["usd"]
    meta["cost_basis"] = {k: v for k, v in basis.items() if k != "usd"}


def _build_chat_requests(
    request: DeliberateRequest,
    config: ImladrisConfig,
    providers: list[ChatProvider],
    provider_desc: dict[str, ProviderDescriptor],
    session: dict | None,
) -> tuple[dict[str, ChatRequest], dict[str, bool], dict[str, int]]:
    user = _compose_user(request.prompt, request.context)
    max_tokens = request.max_tokens or config.defaults.max_tokens
    expected_output = max_tokens or 0
    temperature = (
        request.temperature if request.temperature is not None else config.defaults.temperature
    )
    compacted_by_provider: dict[str, bool] = {}
    session_estimates: dict[str, int] = {}
    chat_requests: dict[str, ChatRequest] = {}
    for provider in providers:
        provider_config = provider_desc[provider.id]
        messages = None
        if session is not None:
            messages, provider_compacted = build_messages(
                session,
                system=SYSTEM,
                prompt=request.prompt,
                context=request.context,
                max_history_turns=config.defaults.session_max_turns,
                context_window=resolve_provider_context_window(provider_config),
                expected_output_tokens=expected_output,
                warning_ratio=config.defaults.budget_warning_ratio,
            )
            compacted_by_provider[provider.id] = provider_compacted
            session_estimates[provider.id] = estimate_messages_tokens(
                messages,
                expected_output_tokens=expected_output,
            )
        chat_requests[provider.id] = ChatRequest(
            system=SYSTEM,
            user=user,
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            reasoning_effort=request.reasoning_effort,
        )
    return chat_requests, compacted_by_provider, session_estimates


async def _call_provider(
    provider: ChatProvider, chat_request: ChatRequest, deadline: float
) -> ChatResult:
    try:
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise TimeoutError("overall deadline exceeded")
        return await asyncio.wait_for(
            provider.complete(chat_request, deadline=deadline),
            timeout=remaining,
        )
    except Exception as exc:
        return ChatResult(
            provider_id=provider.id,
            model=getattr(provider, "model", ""),
            status="error",
            error=str(exc) or type(exc).__name__,
        )


async def run_deliberation(
    request: DeliberateRequest,
    config: ImladrisConfig,
    *,
    http_client: httpx2.AsyncClient | None = None,
    local_http_client: httpx2.AsyncClient | None = None,
) -> DeliberationResponse:
    plan, failure = _preflight(request, config)
    if failure is not None or plan is None:
        return failure
    if plan.preset_name == "local-only":
        _resolve_local_only_client(local_http_client, http_client)
    if request.thread_id:
        async with session_lock(request.thread_id):
            session_warning = None
            prior_answer_applied = False
            try:
                session = load_session(request.thread_id)
                prior_answer_applied = apply_prior_answer(session, request.prior_answer)
            except Exception as exc:
                session = {"thread_id": request.thread_id, "turns": []}
                session_warning = f"session load failed: {type(exc).__name__}"
            response = await _run_deliberation(
                request,
                config,
                session=session,
                http_client=http_client,
                local_http_client=local_http_client,
                plan=plan,
            )
            if session_warning:
                response.meta["session_warning"] = session_warning
            should_write = prior_answer_applied
            if response.meta.get("ok", 0) > 0:
                append_turn(
                    session,
                    prompt=request.prompt,
                    context=request.context,
                    raw_answers=response.raw_answers,
                    analysis=response.analysis,
                    compacted=response.compacted,
                )
                should_write = True
            if should_write:
                try:
                    write_session(session)
                except Exception as exc:
                    response.meta["session_warning"] = (
                        f"{response.meta.get('session_warning')}; " if session_warning else ""
                    ) + f"session write failed: {type(exc).__name__}"
            return response
    return await _run_deliberation(
        request,
        config,
        http_client=http_client,
        local_http_client=local_http_client,
        plan=plan,
    )


async def _run_deliberation(
    request: DeliberateRequest,
    config: ImladrisConfig,
    *,
    session: dict | None = None,
    http_client: httpx2.AsyncClient | None = None,
    local_http_client: httpx2.AsyncClient | None = None,
    plan: _ResolvedPlan | None = None,
) -> DeliberationResponse:
    if plan is None:
        plan, failure = _preflight(request, config)
        if failure is not None or plan is None:
            return failure

    started = time.perf_counter()
    deadline = monotonic() + (request.timeout_s or config.defaults.timeout_s)
    provider_desc = config.provider_map()
    panel_ids = plan.panel_ids
    analysis_id = plan.analysis_id

    log.info(
        "deliberation.start",
        panel=panel_ids,
        analysis_model=analysis_id,
        preset=plan.preset_name,
        depth=request.depth,
        session=bool(request.thread_id),
        prompt_chars=len(request.prompt),
    )

    async with AsyncExitStack() as stack:
        if plan.preset_name == "local-only":
            validated_client = _resolve_local_only_client(local_http_client, http_client)
            client = (
                validated_client
                if validated_client is not None
                else await stack.enter_async_context(build_async_http_client(trust_env=False))
            )
        else:
            client = (
                http_client
                if http_client is not None
                else await stack.enter_async_context(build_async_http_client(trust_env=True))
            )
        providers: list[ChatProvider] = [
            build_provider(provider_desc[pid], client) for pid in panel_ids
        ]
        chat_requests, compacted_by_provider, session_estimates = _build_chat_requests(
            request, config, providers, provider_desc, session
        )
        compacted = any(compacted_by_provider.values())

        results = await asyncio.gather(
            *(_call_provider(p, chat_requests[p.id], deadline) for p in providers)
        )

        panel = [
            PanelAnswer(
                id=r.provider_id,
                model=r.model,
                status=r.status,
                error=r.error,
                latency_ms=r.latency_ms,
                tokens=r.usage,
                finish_reason=r.finish_reason,
            )
            for r in results
        ]
        for r in results:
            log.info(
                "provider.result",
                provider=r.provider_id,
                status=r.status,
                attempts=r.attempts,
                latency_ms=r.latency_ms,
                error_kind=_log_error_kind(r.error),
            )
        ok_results = [r for r in results if r.status == "ok"]
        raw = [RawAnswer(id=r.provider_id, model=r.model, answer=r.text) for r in ok_results]

        meta = {
            "contract_version": CONTRACT_VERSION,
            "elapsed_ms": int((time.perf_counter() - started) * 1000),
            "depth": request.depth,
            "panel_size": len(panel),
            "ok": len(ok_results),
            "failed": len(panel) - len(ok_results),
            "preset": plan.preset_name,
            "analysis_model": analysis_id,
            "budget": _budget_meta(
                request,
                config,
                panel_ids,
                session_estimates=session_estimates if session is not None else None,
            ),
            "compacted": compacted,
            "compacted_providers": sorted(
                provider_id
                for provider_id, was_compacted in compacted_by_provider.items()
                if was_compacted
            ),
        }

        if not ok_results:
            meta["failure"] = _classify_failure([r.error or "" for r in results])
            meta["error"] = "all panel providers failed"
            _apply_cost(meta, [], config.pricing)
            resp = DeliberationResponse(
                question=request.prompt,
                thread_id=request.thread_id,
                compacted=compacted,
                panel=panel,
                meta=meta,
            )
            resp.text = _render(resp)
            log.warning(
                "deliberation.failed",
                failure=meta["failure"],
                failed=meta["failed"],
                elapsed_ms=meta["elapsed_ms"],
            )
            return resp

        analysis_provider, judge_role_error = _resolve_analysis_provider(
            analysis_id, provider_desc, client
        )
        judge_user = ""
        if judge_role_error:
            outcome = JudgeOutcome(analysis_error=judge_role_error)
        else:
            if analysis_provider is not None:
                judge_user = build_judge_user(request.prompt, raw)
            outcome = await run_deliberation_judge(
                request.prompt,
                raw,
                analysis_provider,
                deadline=deadline,
                max_tokens=request.max_tokens or config.defaults.max_tokens,
                judge_user=judge_user if analysis_provider is not None else None,
            )

        meta["elapsed_ms"] = int((time.perf_counter() - started) * 1000)

        if outcome.analysis_error:
            meta["judge_error"] = outcome.analysis_error

        panel_input = _compose_user(request.prompt, request.context)
        cost_calls = [
            CostInput(
                r.provider_id,
                r.usage,
                input_text=_sent_input_text(chat_requests[r.provider_id], panel_input),
                output_text=r.text,
            )
            for r in ok_results
        ] + [
            CostInput(pid, usage, input_text=judge_user, output_text=outcome.analysis_text)
            for pid, usage in outcome.usages
        ]
        _apply_cost(meta, cost_calls, config.pricing)

        log.info(
            "judge.result",
            analysis=outcome.analysis is not None,
            judge_error_kind=_log_judge_error_kind(outcome.analysis_error),
        )

    log.info(
        "deliberation.done",
        ok=meta["ok"],
        failed=meta["failed"],
        elapsed_ms=meta["elapsed_ms"],
        cost_estimate_usd=meta["cost_estimate_usd"],
        analysis=outcome.analysis is not None,
    )
    resp = DeliberationResponse(
        question=request.prompt,
        thread_id=request.thread_id,
        compacted=compacted,
        panel=panel,
        analysis=outcome.analysis,
        raw_answers=raw,
        meta=meta,
    )
    resp.text = _render(resp)
    return resp
