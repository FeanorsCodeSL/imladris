"""Analysis judge: one API-side call over real provider ids."""

from __future__ import annotations

import asyncio
import time

import pytest

from orchestrator.fakes import FakeChatProvider
from orchestrator.judge import ANALYSIS_SYSTEM, run_deliberation_judge
from orchestrator.models import RawAnswer, TokenUsage
from orchestrator.tests.helpers import ANALYSIS_JSON_IDS

ANSWERS = [RawAnswer(id="a", answer="answer a"), RawAnswer(id="b", answer="answer b")]
ANALYSIS_TEMPLATE = ANALYSIS_SYSTEM[ANALYSIS_SYSTEM.index("{") :]


def _deadline(seconds: float = 60.0) -> float:
    return time.monotonic() + seconds


def test_analysis_system_prompt_forbids_authoring_and_anonymization():
    lowered = ANALYSIS_SYSTEM.lower()
    assert "do not curate, merge" in lowered
    assert "final answer" in lowered
    assert "anonym" not in lowered
    assert "a/b/c" not in lowered


@pytest.mark.asyncio
async def test_judge_runs_at_temperature_zero_with_analysis_system():
    provider = FakeChatProvider("ja", text=ANALYSIS_JSON_IDS)
    await run_deliberation_judge("q", ANSWERS, provider, deadline=_deadline())
    assert provider.requests[0].temperature == 0
    assert provider.requests[0].system == ANALYSIS_SYSTEM


@pytest.mark.asyncio
async def test_analysis_succeeds_with_real_provider_ids():
    provider = FakeChatProvider("ja", text=ANALYSIS_JSON_IDS)
    outcome = await run_deliberation_judge(
        "q",
        ANSWERS,
        provider,
        deadline=_deadline(),
    )
    assert outcome.analysis_error is None
    assert outcome.analysis.consensus == ["agree on X"]
    assert outcome.analysis.unique_insights[0].id == "a"
    assert "[a]" in provider.requests[0].user
    assert "[b]" in provider.requests[0].user


@pytest.mark.asyncio
async def test_malformed_analysis_json_degrades():
    outcome = await run_deliberation_judge(
        "q",
        ANSWERS,
        FakeChatProvider("ja", text="totally not json"),
        deadline=_deadline(),
    )
    assert outcome.analysis is None
    assert "malformed JSON" in outcome.analysis_error
    assert outcome.usages == [("ja", TokenUsage(input=10, output=20))]
    assert outcome.analysis_text == "totally not json"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "judge_text",
    [
        'Draft: {"consensus": ["draft"]}\nFinal: {"consensus": ["final"]}',
        f'Shape: {ANALYSIS_TEMPLATE}\nResult: {{"consensus": ["final"]}}',
        f'```json\n{ANALYSIS_TEMPLATE}\n```\n```json\n{{"consensus": ["final"]}}\n```',
        f'```json\n{ANALYSIS_TEMPLATE}\n```\nResult: {{"consensus": ["final"]}}',
        'Panel a proposed {"retries": 3} over {}.\n{"consensus": ["final"]}',
        '{"consensus": ["final"]}\nPanel a proposed {"retries": 3} over {}.',
        'I weighed {option A} and {option B}.\n{"consensus": ["final"]}\nSee {appendix}.',
    ],
    ids=[
        "draft-first",
        "template-first",
        "fenced-template-first",
        "fenced-template-then-bare-answer",
        "small-objects-first",
        "small-objects-last",
        "prose-braces-around",
    ],
)
async def test_final_analysis_is_selected_over_other_embedded_objects(judge_text):
    outcome = await run_deliberation_judge(
        "q",
        ANSWERS,
        FakeChatProvider("ja", text=judge_text),
        deadline=_deadline(),
    )
    assert outcome.analysis_error is None
    assert outcome.analysis.consensus == ["final"]


@pytest.mark.asyncio
async def test_truncated_analysis_degrades_instead_of_using_a_nested_object():
    truncated = (
        '{"consensus": ["x"], "contradictions": [{"topic": "t", "positions": []}], '
        '"blind_spots": ["cut o'
    )
    outcome = await run_deliberation_judge(
        "q",
        ANSWERS,
        FakeChatProvider("ja", text=truncated),
        deadline=_deadline(),
    )
    assert outcome.analysis is None
    assert outcome.analysis_error == "analysis returned malformed JSON"


@pytest.mark.asyncio
async def test_valid_json_wrong_shape_degrades_to_schema_error():
    bad_shape = '{"contradictions": [{"topic": "t", "positions": "oops"}]}'
    outcome = await run_deliberation_judge(
        "q",
        ANSWERS,
        FakeChatProvider("ja", text=bad_shape),
        deadline=_deadline(),
    )
    assert outcome.analysis is None
    assert "schema error" in outcome.analysis_error
    assert outcome.usages


@pytest.mark.asyncio
async def test_extra_keys_in_analysis_degrade():
    extra = '{"consensus": ["x"], "final_answer": "smuggled"}'
    outcome = await run_deliberation_judge(
        "q",
        ANSWERS,
        FakeChatProvider("ja", text=extra),
        deadline=_deadline(),
    )
    assert outcome.analysis is None
    assert "schema error" in outcome.analysis_error


@pytest.mark.asyncio
async def test_empty_analysis_json_degrades_to_schema_error():
    outcome = await run_deliberation_judge(
        "q",
        ANSWERS,
        FakeChatProvider("ja", text="{}"),
        deadline=_deadline(),
    )
    assert outcome.analysis is None
    assert "schema error" in outcome.analysis_error


@pytest.mark.asyncio
async def test_missing_analysis_provider_degrades():
    outcome = await run_deliberation_judge(
        "q",
        ANSWERS,
        None,
        deadline=_deadline(),
    )
    assert outcome.analysis is None
    assert outcome.analysis_error == "no analysis provider configured"


@pytest.mark.asyncio
async def test_expired_deadline_skips_judge_provider_call():
    provider = FakeChatProvider("ja", text=ANALYSIS_JSON_IDS)
    outcome = await run_deliberation_judge(
        "q",
        ANSWERS,
        provider,
        deadline=_deadline(-1.0),
    )
    assert provider.requests == []
    assert outcome.analysis is None
    assert outcome.analysis_error == "overall deadline exceeded"


@pytest.mark.asyncio
async def test_slow_judge_exceeding_deadline_degrades_to_analysis_error(monkeypatch):
    entered = asyncio.Event()
    never = asyncio.Event()
    observed_timeouts: list[float] = []
    real_wait_for = asyncio.wait_for

    class _HangingJudge:
        id = "ja"
        model = "slow"

        async def complete(self, request, *, deadline: float):
            del request, deadline
            entered.set()
            await never.wait()

    async def deterministic_wait_for(coro, **kwargs):
        observed_timeouts.append(kwargs["timeout"])
        task = asyncio.create_task(coro)
        try:
            await real_wait_for(entered.wait(), timeout=2.0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            if not task.done():
                task.cancel()
        raise TimeoutError

    real_monotonic = time.monotonic
    monkeypatch.setattr("orchestrator.judge.monotonic", lambda: 100.0)
    monkeypatch.setattr("orchestrator.judge.asyncio.wait_for", deterministic_wait_for)
    assert time.monotonic is real_monotonic

    outcome = await real_wait_for(
        run_deliberation_judge(
            "q",
            ANSWERS,
            _HangingJudge(),
            deadline=105.0,
        ),
        timeout=5.0,
    )

    assert entered.is_set()
    assert observed_timeouts == [pytest.approx(5.0)]
    assert outcome.analysis is None
    assert outcome.analysis_error == "overall deadline exceeded"


@pytest.mark.asyncio
async def test_raising_judge_provider_degrades_cleanly():
    class _ExplodingJudge:
        id = "ja"
        model = "boom"

        async def complete(self, request, *, deadline: float):
            del request, deadline
            raise RuntimeError("judge transport exploded")

    outcome = await run_deliberation_judge(
        "q",
        ANSWERS,
        _ExplodingJudge(),
        deadline=_deadline(),
    )

    assert outcome.analysis is None
    assert outcome.analysis_error == "judge transport exploded"


@pytest.mark.asyncio
async def test_prebuilt_judge_user_is_forwarded_verbatim():
    provider = FakeChatProvider("ja", text=ANALYSIS_JSON_IDS)
    outcome = await run_deliberation_judge(
        "ignored question",
        ANSWERS,
        provider,
        deadline=_deadline(),
        judge_user="PREBUILT JUDGE PAYLOAD",
    )

    assert outcome.analysis is not None
    assert provider.requests[0].user == "PREBUILT JUDGE PAYLOAD"


@pytest.mark.asyncio
async def test_failed_judge_status_records_no_usage():
    outcome = await run_deliberation_judge(
        "q",
        ANSWERS,
        FakeChatProvider("ja", error="HTTP 500: boom"),
        deadline=_deadline(),
    )

    assert outcome.analysis is None
    assert outcome.analysis_error == "HTTP 500: boom"
    assert outcome.usages == []
    assert outcome.analysis_text == ""
