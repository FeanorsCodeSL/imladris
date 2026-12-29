from __future__ import annotations

import asyncio

import pytest

from orchestrator import sessions
from orchestrator.models import Analysis, RawAnswer
from orchestrator.sessions import (
    PERSISTED_TURNS_CAP,
    active_session_lock_count,
    append_turn,
    apply_prior_answer,
    assistant_content_for_turn,
    build_messages,
    clear_sessions,
    clear_sessions_async,
    estimate_messages_tokens,
    load_session,
    session_lock,
    session_path,
    validate_thread_id,
    write_session,
)


def test_thread_id_validation_and_path_containment(tmp_path):
    assert validate_thread_id("abc_123-X") == "abc_123-X"
    for bad in ("", "../x", "x/y", "a" * 65):
        with pytest.raises(ValueError):
            session_path(bad, root=tmp_path)

    path = session_path("abc", root=tmp_path)
    assert path.parent == tmp_path
    assert path.name == "abc.json"


def test_session_write_load_clear(tmp_path):
    data = {"thread_id": "abc", "turns": [{"prompt": "q"}]}
    path = write_session(data, root=tmp_path)
    assert path.exists()
    assert not path.with_name(path.name + ".tmp").exists()
    assert load_session("abc", root=tmp_path)["created"]
    assert load_session("abc", root=tmp_path)["turns"][0]["prompt"] == "q"
    assert clear_sessions(thread_id="abc", root=tmp_path) == 1
    assert not path.exists()


def test_prior_answer_analysis_and_placeholder_fallbacks():
    turn = {"user": "q", "assistant": "final answer"}
    assert assistant_content_for_turn(turn) == "final answer"

    legacy_turn = {"prompt": "q", "prior_answer": "legacy final answer"}
    assert assistant_content_for_turn(legacy_turn) == "legacy final answer"

    analysis = Analysis(consensus=["c"], confidence_notes="steady").model_dump()
    assert "Consensus: c" in assistant_content_for_turn({"user": "q", "analysis": analysis})
    assert "no final answer" in assistant_content_for_turn({"user": "q"})


def test_build_messages_compacts_and_applies_prior_answer():
    session = {"thread_id": "abc", "turns": []}
    raw = [RawAnswer(id="a", model="m", answer="raw")]
    append_turn(session, prompt="q1", context=None, raw_answers=raw, analysis=None, compacted=False)
    apply_prior_answer(session, "answer 1")
    append_turn(
        session,
        prompt="q2",
        context="ctx",
        raw_answers=raw,
        analysis=None,
        compacted=False,
    )

    assert session["turns"][0]["assistant"] == "answer 1"
    assert session["turns"][0]["panel_raw"][0]["answer"] == "raw"

    messages, compacted = build_messages(
        session,
        system="sys",
        prompt="q3",
        context=None,
        max_history_turns=1,
    )
    assert compacted is True
    assert messages[0].role == "system"
    assert any("compacted" in message.content for message in messages)
    assert [message.content for message in messages if message.role == "user"] == [
        "q2\n\nCONTEXT:\nctx",
        "q3",
    ]


def test_build_messages_compacts_against_context_window():
    session = {"thread_id": "abc", "turns": []}
    raw = [RawAnswer(id="a", model="m", answer="raw")]
    for index in range(4):
        append_turn(
            session,
            prompt=f"q{index} " + ("x" * 80),
            context=None,
            raw_answers=raw,
            analysis=None,
            compacted=False,
        )
        apply_prior_answer(session, "answer " + ("y" * 80))

    messages, compacted = build_messages(
        session,
        system="sys",
        prompt="current",
        context=None,
        max_history_turns=12,
        context_window=80,
        expected_output_tokens=8,
        warning_ratio=0.75,
    )

    assert compacted is True
    assert any("compacted" in message.content for message in messages)
    assert estimate_messages_tokens(messages, expected_output_tokens=8) <= 60


def test_persisted_turns_are_capped_keeping_newest():
    session = {"thread_id": "abc", "turns": []}
    raw = [RawAnswer(id="a", model="m", answer="raw")]
    total = PERSISTED_TURNS_CAP + 25
    for index in range(total):
        append_turn(
            session,
            prompt=f"q{index}",
            context=None,
            raw_answers=raw,
            analysis=None,
            compacted=False,
        )
    assert len(session["turns"]) == PERSISTED_TURNS_CAP
    assert session["turns"][0]["user"] == f"q{total - PERSISTED_TURNS_CAP}"
    assert session["turns"][-1]["user"] == f"q{total - 1}"


@pytest.mark.asyncio
async def test_session_lock_serializes_same_thread(tmp_path):
    order: list[str] = []
    first_entered = asyncio.Event()
    allow_first_exit = asyncio.Event()

    async def first() -> None:
        async with session_lock("same-thread", root=tmp_path):
            order.append("start-a")
            first_entered.set()
            await allow_first_exit.wait()
            order.append("end-a")

    async def second() -> None:
        await first_entered.wait()
        async with session_lock("same-thread", root=tmp_path):
            order.append("start-b")
            order.append("end-b")

    task_a = asyncio.create_task(first())
    task_b = asyncio.create_task(second())
    await first_entered.wait()
    await asyncio.sleep(0)
    assert order == ["start-a"]
    allow_first_exit.set()
    await asyncio.gather(task_a, task_b)

    assert order == ["start-a", "end-a", "start-b", "end-b"]
    assert active_session_lock_count() == 0


@pytest.mark.asyncio
async def test_session_lock_evicts_after_release_and_preserves_waiting_callers(tmp_path):
    baseline = active_session_lock_count()
    order: list[str] = []
    a_entered = asyncio.Event()
    a_release = asyncio.Event()
    b_entered = asyncio.Event()
    b_release = asyncio.Event()

    async def holder_a() -> None:
        async with session_lock("contended", root=tmp_path):
            order.append("start-a")
            a_entered.set()
            await a_release.wait()
            order.append("end-a")

    async def waiter_b() -> None:
        async with session_lock("contended", root=tmp_path):
            order.append("start-b")
            b_entered.set()
            await b_release.wait()
            order.append("end-b")

    async def latecomer_c() -> None:
        async with session_lock("contended", root=tmp_path):
            order.append("start-c")
            order.append("end-c")

    task_a = asyncio.create_task(holder_a())
    await a_entered.wait()
    task_b = asyncio.create_task(waiter_b())
    await asyncio.sleep(0)
    assert not b_entered.is_set()
    assert active_session_lock_count() == baseline + 1

    a_release.set()
    task_c = asyncio.create_task(latecomer_c())
    await b_entered.wait()
    assert order == ["start-a", "end-a", "start-b"]
    assert active_session_lock_count() == baseline + 1
    b_release.set()
    await asyncio.gather(task_a, task_b, task_c)

    assert order == ["start-a", "end-a", "start-b", "end-b", "start-c", "end-c"]
    assert active_session_lock_count() == baseline


@pytest.mark.asyncio
async def test_session_lock_cancellation_evicts_cleanly(tmp_path):
    baseline = active_session_lock_count()
    a_entered = asyncio.Event()
    a_release = asyncio.Event()

    async def holder() -> None:
        async with session_lock("cancelled", root=tmp_path):
            a_entered.set()
            await a_release.wait()

    async def waiter() -> None:
        async with session_lock("cancelled", root=tmp_path):
            pass

    task_a = asyncio.create_task(holder())
    await a_entered.wait()
    task_b = asyncio.create_task(waiter())
    await asyncio.sleep(0)
    assert active_session_lock_count() == baseline + 1

    task_b.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task_b
    assert active_session_lock_count() == baseline + 1

    a_release.set()
    await task_a
    assert active_session_lock_count() == baseline

    a_entered.clear()
    a_release.clear()
    task_a2 = asyncio.create_task(holder())
    await a_entered.wait()
    task_b2 = asyncio.create_task(waiter())
    await asyncio.sleep(0)
    a_release.set()
    task_b2.cancel()
    await task_a2
    with pytest.raises(asyncio.CancelledError):
        await task_b2
    assert active_session_lock_count() == baseline

    async with session_lock("cancelled", root=tmp_path):
        assert active_session_lock_count() == baseline + 1
    assert active_session_lock_count() == baseline


@pytest.mark.asyncio
async def test_clear_sessions_async_waits_for_active_turn_single_thread(tmp_path):
    baseline = active_session_lock_count()
    turn_started = asyncio.Event()
    allow_finish = asyncio.Event()
    events: list[str] = []

    async def active_turn() -> None:
        async with session_lock("t1", root=tmp_path):
            events.append("turn-start")
            turn_started.set()
            await allow_finish.wait()
            write_session({"thread_id": "t1", "turns": [{"user": "q"}]}, root=tmp_path)
            events.append("turn-written")

    turn_task = asyncio.create_task(active_turn())
    await turn_started.wait()
    clear_task = asyncio.create_task(clear_sessions_async(thread_id="t1", root=tmp_path))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not clear_task.done()

    allow_finish.set()
    await turn_task
    cleared = await clear_task

    assert cleared == 1
    assert events == ["turn-start", "turn-written"]
    assert not session_path("t1", root=tmp_path).exists()
    assert active_session_lock_count() == baseline


@pytest.mark.asyncio
async def test_clear_sessions_async_all_waits_for_inflight_uncreated_thread(tmp_path):
    write_session({"thread_id": "old", "turns": [{"user": "q0"}]}, root=tmp_path)
    turn_started = asyncio.Event()
    allow_finish = asyncio.Event()

    async def active_new_turn() -> None:
        async with session_lock("active", root=tmp_path):
            turn_started.set()
            await allow_finish.wait()
            write_session({"thread_id": "active", "turns": [{"user": "q1"}]}, root=tmp_path)

    turn_task = asyncio.create_task(active_new_turn())
    await turn_started.wait()
    assert not session_path("active", root=tmp_path).exists()

    clear_task = asyncio.create_task(clear_sessions_async(root=tmp_path))
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not clear_task.done()

    allow_finish.set()
    await turn_task
    cleared = await clear_task

    assert cleared == 2
    assert not session_path("old", root=tmp_path).exists()
    assert not session_path("active", root=tmp_path).exists()


@pytest.mark.asyncio
async def test_sync_clear_sessions_preserves_active_lock_serialization(tmp_path):
    baseline = active_session_lock_count()
    write_session({"thread_id": "idle", "turns": []}, root=tmp_path)
    second_entered = asyncio.Event()

    async def waiter() -> None:
        async with session_lock("active", root=tmp_path):
            second_entered.set()

    async with session_lock("active", root=tmp_path):
        waiter_task = asyncio.create_task(waiter())
        await asyncio.sleep(0)
        cleared = clear_sessions(root=tmp_path)
        assert cleared == 1
        assert active_session_lock_count() == baseline + 1
        assert not second_entered.is_set()

    await waiter_task
    assert second_entered.is_set()
    assert active_session_lock_count() == baseline


def test_build_messages_linear_compaction_respects_token_target(monkeypatch):
    session = {"thread_id": "linear", "turns": []}
    raw = [RawAnswer(id="a", model="m", answer="raw")]
    turn_count = 50
    for index in range(turn_count):
        append_turn(
            session,
            prompt=f"turn {index} " + ("x" * 60),
            context=None,
            raw_answers=raw,
            analysis=None,
            compacted=False,
        )
        apply_prior_answer(session, f"answer {index} " + ("y" * 60))

    assistant_calls = 0
    real_assistant = sessions.assistant_content_for_turn

    def counting_assistant(turn):
        nonlocal assistant_calls
        assistant_calls += 1
        return real_assistant(turn)

    monkeypatch.setattr(sessions, "assistant_content_for_turn", counting_assistant)

    messages, compacted = build_messages(
        session,
        system="sys",
        prompt="current question",
        context=None,
        max_history_turns=turn_count,
        context_window=200,
        expected_output_tokens=20,
        warning_ratio=0.75,
    )

    assert compacted is True
    assert assistant_calls == turn_count
    assert estimate_messages_tokens(messages, expected_output_tokens=20) <= 150
    kept_history_turns = (len(messages) - 3) // 2
    omitted_turns = turn_count - kept_history_turns
    assert f"{omitted_turns} turns were omitted" in messages[1].content


@pytest.mark.asyncio
async def test_session_lock_serializes_case_variants_on_windows(tmp_path):
    import os

    if os.name != "nt":
        pytest.skip("case-insensitive filesystem check targets Windows")

    entered = asyncio.Event()
    release = asyncio.Event()
    second_entered = asyncio.Event()

    async def hold_upper() -> None:
        async with session_lock("CaseThread", root=tmp_path):
            entered.set()
            await release.wait()
            write_session({"thread_id": "CaseThread", "turns": [{"user": "q"}]}, root=tmp_path)

    async def acquire_lower() -> None:
        async with session_lock("casethread", root=tmp_path):
            second_entered.set()

    upper = asyncio.create_task(hold_upper())
    await entered.wait()
    lower = asyncio.create_task(acquire_lower())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert not second_entered.is_set()

    release.set()
    await asyncio.gather(upper, lower)
    assert second_entered.is_set()


@pytest.mark.asyncio
async def test_windows_case_variant_thread_id_preserves_session_history(monkeypatch, tmp_path):
    import os

    if os.name != "nt":
        pytest.skip("case-insensitive filesystem check targets Windows")

    from orchestrator.models import DeliberateRequest
    from orchestrator.panel import run_deliberation
    from orchestrator.tests.helpers import all_ok_mapping, make_config, patch_providers

    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    mapping = all_ok_mapping()
    patch_providers(monkeypatch, mapping)
    config = make_config()

    first = await run_deliberation(
        DeliberateRequest(prompt="turn one", thread_id="CaseThread"),
        config,
    )
    assert first.meta["ok"] == 2
    assert "session_warning" not in first.meta

    loaded_lower = load_session("casethread", root=tmp_path)
    assert loaded_lower["thread_id"] == "CaseThread"
    assert len(loaded_lower["turns"]) == 1

    second = await run_deliberation(
        DeliberateRequest(prompt="turn two", thread_id="casethread", prior_answer="answer one"),
        config,
    )
    assert second.meta["ok"] == 2
    assert "session_warning" not in second.meta
    messages = mapping["a"].requests[-1].messages
    assert messages is not None
    assert [m.role for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[1].content == "turn one"
    assert messages[2].content == "answer one"

    stored = load_session("CaseThread", root=tmp_path)
    assert stored["thread_id"] == "CaseThread"
    assert [turn["user"] for turn in stored["turns"]] == ["turn one", "turn two"]

    mismatch_path = session_path("real_thread", root=tmp_path)
    mismatch_path.write_text('{"thread_id": "other_thread", "turns": []}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="malformed"):
        load_session("real_thread", root=tmp_path)


def test_load_session_rejects_non_object_turns_and_apply_prior_answer_is_safe(tmp_path):
    import json

    for bad_turns in (["bad"], [None], [123], [{"user": "ok"}, "bad"]):
        path = session_path("corrupt", root=tmp_path)
        path.write_text(
            json.dumps({"thread_id": "corrupt", "turns": bad_turns}),
            encoding="utf-8",
        )
        with pytest.raises(ValueError, match="malformed"):
            load_session("corrupt", root=tmp_path)

    assert apply_prior_answer({"thread_id": "t", "turns": ["bad"]}, "ans") is False
    assert apply_prior_answer({"thread_id": "t", "turns": "not-a-list"}, "ans") is False
    assert apply_prior_answer({"thread_id": "t", "turns": []}, "ans") is False

    valid = {"thread_id": "t", "turns": [{"user": "q", "assistant": None}]}
    assert apply_prior_answer(valid, "   ") is False
    assert valid["turns"][0]["assistant"] is None
    assert apply_prior_answer(valid, "ans") is True
    assert valid["turns"][0]["assistant"] == "ans"
    assert apply_prior_answer(valid, "   ") is False
    assert valid["turns"][0]["assistant"] == "ans"
    assert apply_prior_answer(valid, "ans") is False


def test_apply_prior_answer_skips_historical_failed_turns():
    mixed = {
        "thread_id": "t",
        "turns": [
            {
                "user": "Q1",
                "context": None,
                "assistant": None,
                "panel_raw": [{"id": "a", "model": "m", "answer": "raw"}],
                "analysis": None,
                "compacted": False,
            },
            {
                "user": "Q2",
                "context": None,
                "assistant": None,
                "panel_raw": [],
                "analysis": None,
                "compacted": False,
            },
        ],
    }
    assert apply_prior_answer(mixed, "A1") is True
    assert mixed["turns"][0]["assistant"] == "A1"
    assert mixed["turns"][1]["assistant"] is None
    assert apply_prior_answer(mixed, "A1") is False

    only_failed = {
        "thread_id": "t2",
        "turns": [
            {
                "user": "Q2",
                "context": None,
                "assistant": None,
                "panel_raw": [],
                "analysis": None,
                "compacted": False,
            }
        ],
    }
    assert apply_prior_answer(only_failed, "A1") is False
    assert only_failed["turns"][0]["assistant"] is None

    already_answered = {
        "thread_id": "t3",
        "turns": [
            {
                "user": "Q1",
                "context": None,
                "assistant": "A1",
                "panel_raw": [{"id": "a", "model": "m", "answer": "raw"}],
                "analysis": None,
                "compacted": False,
            },
            {
                "user": "Q2",
                "context": None,
                "assistant": "A2",
                "panel_raw": [],
                "analysis": None,
                "compacted": False,
            },
        ],
    }
    assert apply_prior_answer(already_answered, "A3") is True
    assert already_answered["turns"][0]["assistant"] == "A1"
    assert already_answered["turns"][1]["assistant"] == "A3"
