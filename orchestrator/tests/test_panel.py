"""Panel fan-out, failure taxonomy, degradation matrix, and rendering."""

from __future__ import annotations

import asyncio
import json
from typing import get_args

import httpx2
import pytest
from structlog.testing import capture_logs

from orchestrator import panel as panel_mod
from orchestrator import sessions
from orchestrator.fakes import FakeChatProvider
from orchestrator.models import DeliberateRequest, FailureKind, TokenUsage
from orchestrator.panel import run_deliberation
from orchestrator.settings import Defaults, ImladrisConfig, Preset, Price, ProviderDescriptor
from orchestrator.tests.helpers import (
    ANALYSIS_JSON_IDS,
    all_ok_mapping,
    make_config,
    patch_providers,
)


async def _run(monkeypatch, mapping, **req_kw):
    patch_providers(monkeypatch, mapping)
    return await run_deliberation(DeliberateRequest(prompt="q", **req_kw), make_config())


@pytest.mark.asyncio
async def test_partial_results_one_provider_fails(monkeypatch):
    mapping = all_ok_mapping()
    mapping["b"] = FakeChatProvider("b", error="HTTP 500: boom")
    resp = await _run(monkeypatch, mapping)
    assert resp.meta["ok"] == 1
    assert resp.meta["failed"] == 1
    statuses = {a.id: a.status for a in resp.panel}
    assert statuses == {"a": "ok", "b": "error"}
    assert resp.analysis is not None


@pytest.mark.asyncio
async def test_all_panels_failed_short_circuits(monkeypatch):
    mapping = all_ok_mapping()
    mapping["a"] = FakeChatProvider("a", error="boom")
    mapping["b"] = FakeChatProvider("b", error="boom")
    resp = await _run(monkeypatch, mapping)
    assert resp.meta["ok"] == 0
    assert resp.meta["failure"] == "all_panels_failed"
    assert resp.analysis is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "err,expected",
    [
        ("HTTP 429: slow down", "rate_limited"),
        ("insufficient credits", "insufficient_credits"),
        ("connection refused", "all_panels_failed"),
    ],
)
async def test_failure_taxonomy_classification(monkeypatch, err, expected):
    mapping = all_ok_mapping()
    mapping["a"] = FakeChatProvider("a", error=err)
    mapping["b"] = FakeChatProvider("b", error=err)
    resp = await _run(monkeypatch, mapping)
    assert resp.meta["failure"] == expected


@pytest.mark.asyncio
async def test_all_ok_returns_analysis_and_raw(monkeypatch):
    resp = await _run(monkeypatch, all_ok_mapping())
    assert resp.analysis is not None
    assert {r.id for r in resp.raw_answers} == {"a", "b"}
    assert "judge_error" not in resp.meta


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "panel,fragment",
    [
        (["a", "a"], "duplicate"),
        (["nope"], "unknown or non-panel"),
        (["ja"], "non-panel"),
    ],
)
async def test_bad_panel_returns_typed_envelope_not_raises(monkeypatch, panel, fragment):
    patch_providers(monkeypatch, all_ok_mapping())
    resp = await run_deliberation(DeliberateRequest(prompt="q", panel=panel), make_config())
    assert resp.meta["failure"] == "unexpected_error"
    assert fragment in resp.meta["error"]
    assert resp.text
    assert {"panel_size", "cost_estimate_usd", "budget", "depth"} <= resp.meta.keys()


@pytest.mark.asyncio
async def test_degradation_analysis_failure_keeps_raw(monkeypatch):
    mapping = all_ok_mapping(analysis_text="not json")
    resp = await _run(monkeypatch, mapping)
    assert resp.analysis is None
    assert resp.meta["judge_error"]
    assert {r.id for r in resp.raw_answers} == {"a", "b"}


@pytest.mark.asyncio
async def test_markdown_carries_analysis_and_raw_answers(monkeypatch):
    resp = await _run(monkeypatch, all_ok_mapping())
    assert "## Analysis" in resp.text
    assert "## Raw answers" in resp.text
    assert "only a saw Z" in resp.text


@pytest.mark.asyncio
async def test_depth_guard_caps_recursion(monkeypatch):
    patch_providers(monkeypatch, all_ok_mapping())
    resp = await run_deliberation(DeliberateRequest(prompt="q", depth=1), make_config())
    assert resp.meta["failure"] == "fusion_invocation_capped"
    assert resp.meta["ok"] == 0


@pytest.mark.asyncio
async def test_request_analysis_model_must_be_judge_role(monkeypatch):
    mapping = all_ok_mapping()
    resp = await _run(monkeypatch, mapping, analysis_model="a")
    assert resp.analysis is None
    assert "judge-role" in resp.meta["judge_error"]
    assert {r.id for r in resp.raw_answers} == {"a", "b"}
    assert len(mapping["a"].requests) == 1
    assert mapping["ja"].requests == []


@pytest.mark.asyncio
async def test_request_analysis_model_unknown_provider_degrades(monkeypatch):
    mapping = all_ok_mapping()
    resp = await _run(monkeypatch, mapping, analysis_model="ghost")
    assert resp.analysis is None
    assert "not an enabled provider" in resp.meta["judge_error"]
    assert {r.id for r in resp.raw_answers} == {"a", "b"}


@pytest.mark.asyncio
async def test_depth_cap_meta_matches_success_key_set(monkeypatch):
    patch_providers(monkeypatch, all_ok_mapping())
    success = await run_deliberation(DeliberateRequest(prompt="q"), make_config())
    capped = await run_deliberation(DeliberateRequest(prompt="q", depth=1), make_config())
    assert capped.meta["failure"] == "fusion_invocation_capped"
    assert set(success.meta) <= set(capped.meta)


@pytest.mark.asyncio
async def test_emitted_failures_are_failurekind_members(monkeypatch):
    valid = set(get_args(FailureKind))
    failed = all_ok_mapping()
    failed["a"] = FakeChatProvider("a", error="boom")
    failed["b"] = FakeChatProvider("b", error="boom")
    r1 = await _run(monkeypatch, failed)
    patch_providers(monkeypatch, all_ok_mapping())
    r2 = await run_deliberation(DeliberateRequest(prompt="q", depth=1), make_config())
    r3 = await run_deliberation(DeliberateRequest(prompt="q", panel=["a", "a"]), make_config())
    for resp in (r1, r2, r3):
        assert resp.meta["failure"] in valid


@pytest.mark.asyncio
async def test_classification_is_deterministic_and_credentials_safe(monkeypatch):
    mixed = all_ok_mapping()
    mixed["a"] = FakeChatProvider("a", error="HTTP 429: slow down")
    mixed["b"] = FakeChatProvider("b", error="insufficient credits")
    assert (await _run(monkeypatch, mixed)).meta["failure"] == "insufficient_credits"

    mixed_rev = all_ok_mapping()
    mixed_rev["a"] = FakeChatProvider("a", error="insufficient credits")
    mixed_rev["b"] = FakeChatProvider("b", error="HTTP 429: slow down")
    assert (await _run(monkeypatch, mixed_rev)).meta["failure"] == "insufficient_credits"

    creds = all_ok_mapping()
    creds["a"] = FakeChatProvider("a", error="HTTP 401: invalid credentials")
    creds["b"] = FakeChatProvider("b", error="HTTP 401: invalid credentials")
    assert (await _run(monkeypatch, creds)).meta["failure"] == "all_panels_failed"


@pytest.mark.asyncio
async def test_cost_estimate_present(monkeypatch):
    resp = await _run(monkeypatch, all_ok_mapping())
    assert "cost_estimate_usd" in resp.meta


@pytest.mark.asyncio
async def test_judge_cost_fallback_counts_question_text(monkeypatch):
    mapping = all_ok_mapping()
    mapping["ja"] = FakeChatProvider("ja", text=ANALYSIS_JSON_IDS, usage=TokenUsage())
    patch_providers(monkeypatch, mapping)
    config = make_config()
    config.pricing = {"ja": Price.model_validate({"in": 1.0, "out": 1.0})}

    short = await run_deliberation(DeliberateRequest(prompt="hi"), config)
    long = await run_deliberation(DeliberateRequest(prompt="x" * 4000), config)

    assert long.meta["cost_basis"]["by_provider"]["ja"]["usage_source"] == "estimated"
    assert long.meta["cost_estimate_usd"] > short.meta["cost_estimate_usd"]


@pytest.mark.asyncio
async def test_panel_cost_fallback_counts_session_history(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    mapping = all_ok_mapping()
    mapping["a"] = FakeChatProvider("a", text="answer from a", usage=TokenUsage())
    patch_providers(monkeypatch, mapping)
    config = make_config()
    config.pricing = {"a": Price.model_validate({"in": 1.0, "out": 1.0})}

    await run_deliberation(DeliberateRequest(prompt="x" * 4000, thread_id="hist"), config)
    followup = await run_deliberation(
        DeliberateRequest(prompt="short", thread_id="hist", prior_answer="ok"), config
    )
    fresh = await run_deliberation(DeliberateRequest(prompt="short", thread_id="fresh"), config)

    a_hist = followup.meta["cost_basis"]["by_provider"]["a"]
    a_fresh = fresh.meta["cost_basis"]["by_provider"]["a"]
    assert a_hist["usage_source"] == "estimated"
    assert a_hist["usd"] > a_fresh["usd"]


@pytest.mark.asyncio
async def test_cost_basis_is_advisory_with_coverage(monkeypatch):
    resp = await _run(monkeypatch, all_ok_mapping())
    basis = resp.meta["cost_basis"]
    assert basis["advisory"] is True
    assert {"priced_calls", "unpriced_calls", "estimated_calls", "by_provider"} <= basis.keys()


@pytest.mark.asyncio
async def test_all_branches_carry_cost_keys(monkeypatch):
    patch_providers(monkeypatch, all_ok_mapping())
    success = await run_deliberation(DeliberateRequest(prompt="q"), make_config())
    failed = all_ok_mapping()
    failed["a"] = FakeChatProvider("a", error="boom")
    failed["b"] = FakeChatProvider("b", error="boom")
    fail = await _run(monkeypatch, failed)
    patch_providers(monkeypatch, all_ok_mapping())
    cap = await run_deliberation(DeliberateRequest(prompt="q", depth=1), make_config())
    for resp in (success, fail, cap):
        assert "cost_estimate_usd" in resp.meta
        assert "cost_basis" in resp.meta
        assert resp.meta["contract_version"] == "1"


@pytest.mark.asyncio
async def test_emits_log_events_without_leaking_prompt(monkeypatch):
    patch_providers(monkeypatch, all_ok_mapping())
    secret = "SUPERSECRETPROMPTTOKEN12345"
    with capture_logs() as logs:
        await run_deliberation(DeliberateRequest(prompt=secret), make_config())
    events = {entry["event"] for entry in logs}
    assert {
        "deliberation.start",
        "provider.result",
        "judge.result",
        "deliberation.done",
    } <= events
    assert secret not in json.dumps(logs, default=str)


@pytest.mark.asyncio
async def test_provider_error_log_redacts_error_body(monkeypatch):
    secret = "SUPERSECRETPROMPTTOKEN12345"
    mapping = all_ok_mapping()
    mapping["b"] = FakeChatProvider("b", error=f"HTTP 500: upstream echoed {secret}")
    patch_providers(monkeypatch, mapping)

    with capture_logs() as logs:
        await run_deliberation(DeliberateRequest(prompt=secret), make_config())

    blob = json.dumps(logs, default=str)
    assert secret not in blob
    provider_logs = [
        entry for entry in logs if entry["event"] == "provider.result" and entry["provider"] == "b"
    ]
    assert provider_logs[0]["error_kind"] == "HTTP 500"
    assert "error" not in provider_logs[0]


@pytest.mark.asyncio
async def test_budget_meta_uses_context_window(monkeypatch):
    mapping = all_ok_mapping()
    patch_providers(monkeypatch, mapping)
    config = make_config()
    config.providers[0].resolved_context_window = 32
    config.providers[0].context_window_source = "endpoint"
    resp = await run_deliberation(
        DeliberateRequest(prompt="x" * 80, max_tokens=16),
        config,
    )
    budget = {item["provider_id"]: item for item in resp.meta["budget"]}
    assert budget["a"]["state"] == "red"
    assert budget["a"]["context_window"] == 32


@pytest.mark.asyncio
async def test_session_mode_reconstructs_messages_and_stores_turns(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    mapping = all_ok_mapping()
    patch_providers(monkeypatch, mapping)

    first = await run_deliberation(DeliberateRequest(prompt="first", thread_id="t1"), make_config())
    assert first.thread_id == "t1"
    assert (tmp_path / "t1.json").exists()

    second = await run_deliberation(
        DeliberateRequest(prompt="second", thread_id="t1", prior_answer="final answer one"),
        make_config(),
    )

    assert second.thread_id == "t1"
    request = mapping["a"].requests[-1]
    assert request.messages is not None
    assert [message.role for message in request.messages] == [
        "system",
        "user",
        "assistant",
        "user",
    ]
    assert request.messages[2].content == "final answer one"


@pytest.mark.asyncio
async def test_corrupt_session_store_degrades_to_fresh_turn(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    (tmp_path / "t1.json").write_text("{not-json", encoding="utf-8")
    mapping = all_ok_mapping()
    patch_providers(monkeypatch, mapping)

    resp = await run_deliberation(DeliberateRequest(prompt="fresh", thread_id="t1"), make_config())

    assert resp.meta["ok"] == 2
    assert "session load failed" in resp.meta["session_warning"]
    assert mapping["a"].requests[-1].messages is not None
    assert [message.role for message in mapping["a"].requests[-1].messages] == [
        "system",
        "user",
    ]


@pytest.mark.asyncio
async def test_session_write_failure_returns_response_with_warning(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))

    def fail_write(session):
        del session
        raise OSError("disk")

    monkeypatch.setattr("orchestrator.panel.write_session", fail_write)
    mapping = all_ok_mapping()
    patch_providers(monkeypatch, mapping)

    resp = await run_deliberation(DeliberateRequest(prompt="fresh", thread_id="t1"), make_config())

    assert resp.meta["ok"] == 2
    assert "session write failed" in resp.meta["session_warning"]


@pytest.mark.asyncio
async def test_session_double_failure_preserves_both_warnings(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))

    def fail_load(thread_id, **kw):
        del thread_id, kw
        raise OSError("load")

    def fail_write(session):
        del session
        raise OSError("write")

    monkeypatch.setattr("orchestrator.panel.load_session", fail_load)
    monkeypatch.setattr("orchestrator.panel.write_session", fail_write)
    patch_providers(monkeypatch, all_ok_mapping())

    resp = await run_deliberation(DeliberateRequest(prompt="q", thread_id="t1"), make_config())

    warning = resp.meta["session_warning"]
    assert "session load failed" in warning
    assert "session write failed" in warning
    assert resp.meta["ok"] == 2


@pytest.mark.asyncio
async def test_session_compaction_is_per_provider_and_budget_uses_messages(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    mapping = all_ok_mapping()
    patch_providers(monkeypatch, mapping)
    config = make_config(session_max_turns=12, max_tokens=8)
    config.providers[0].context_window = 80
    config.providers[1].context_window = 1000

    for index in range(4):
        await run_deliberation(
            DeliberateRequest(
                prompt=f"turn {index} " + ("x" * 80),
                thread_id="thread",
                prior_answer="answer " + ("y" * 80),
            ),
            config,
        )

    resp = await run_deliberation(
        DeliberateRequest(prompt="current", thread_id="thread", prior_answer="last answer"),
        config,
    )

    small_messages = mapping["a"].requests[-1].messages
    large_messages = mapping["b"].requests[-1].messages
    assert small_messages is not None
    assert large_messages is not None
    assert len(small_messages) < len(large_messages)
    assert resp.compacted is True
    assert resp.meta["compacted_providers"] == ["a"]
    budget = {item["provider_id"]: item for item in resp.meta["budget"]}
    assert budget["a"]["estimated_tokens"] < budget["b"]["estimated_tokens"]
    assert budget["a"]["state"] != "unknown"


def _seed_existing_session(tmp_path, thread_id: str = "t1") -> dict:
    initial = {
        "thread_id": thread_id,
        "turns": [{"user": "previous question", "assistant": "original answer"}],
    }
    sessions.write_session(initial, root=tmp_path)
    return sessions.load_session(thread_id, root=tmp_path)


def _local_and_remote_config(
    *,
    default_analysis: str | None = "local_j",
    local_preset_analysis: str | None = "local_j",
    default_preset: str | None = None,
) -> ImladrisConfig:
    providers = [
        ProviderDescriptor(
            id="local",
            base_url="http://127.0.0.1:11434/v1",
            model="local-m",
            roles=["panel"],
        ),
        ProviderDescriptor(
            id="local_j",
            base_url="http://127.0.0.1:11434/v1",
            model="local-judge",
            roles=["judge"],
        ),
        ProviderDescriptor(
            id="cloud",
            base_url="https://api.example.com/v1",
            model="cloud-m",
            roles=["panel"],
            api_key_env="TEST_CLOUD_KEY",
        ),
        ProviderDescriptor(
            id="cloud_j",
            base_url="https://api.example.com/v1",
            model="cloud-judge",
            roles=["judge"],
            api_key_env="TEST_CLOUD_KEY",
        ),
    ]
    return ImladrisConfig(
        providers=providers,
        defaults=Defaults(
            preset=default_preset,
            analysis_model=default_analysis,
            timeout_s=30,
        ),
        presets={
            "local-only": Preset(panel=["local"], analysis=local_preset_analysis),
        },
    )


@pytest.mark.asyncio
async def test_unknown_preset_fails_closed_with_zero_outbound_hits_and_no_session_mutation(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    before = _seed_existing_session(tmp_path, "t1")
    hits = 0

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal hits
        del reader
        hits += 1
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        config = ImladrisConfig(
            providers=[
                ProviderDescriptor(
                    id="local",
                    base_url=f"http://127.0.0.1:{port}/v1",
                    model="m",
                    roles=["panel", "judge"],
                    max_retries=0,
                )
            ],
            presets={"local-only": Preset(panel=["local"], analysis="local")},
            defaults=Defaults(timeout_s=5),
        )

        resp = await run_deliberation(
            DeliberateRequest(
                prompt="sensitive prompt",
                thread_id="t1",
                prior_answer="must not overwrite",
                preset="local_only",
            ),
            config,
        )
        assert resp.meta["failure"] == "unexpected_error"
        assert "unknown preset" in resp.meta["error"]
        assert hits == 0
        assert sessions.load_session("t1", root=tmp_path) == before

        config.defaults.preset = "missing-default"
        resp_default = await run_deliberation(
            DeliberateRequest(
                prompt="sensitive prompt",
                thread_id="t1",
                prior_answer="must not overwrite",
            ),
            config,
        )
        assert resp_default.meta["failure"] == "unexpected_error"
        assert "unknown preset" in resp_default.meta["error"]
        assert hits == 0
        assert sessions.load_session("t1", root=tmp_path) == before
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.asyncio
async def test_local_only_rejects_remote_panel_override_before_session_mutation(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("TEST_CLOUD_KEY", "test-secret")
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    before = _seed_existing_session(tmp_path, "t1")

    fakes = {
        "local": FakeChatProvider("local", text="local answer"),
        "local_j": FakeChatProvider("local_j", text=ANALYSIS_JSON_IDS),
        "cloud": FakeChatProvider("cloud", text="cloud answer"),
        "cloud_j": FakeChatProvider("cloud_j", text=ANALYSIS_JSON_IDS),
    }
    patch_providers(monkeypatch, fakes)

    resp = await run_deliberation(
        DeliberateRequest(
            prompt="sensitive",
            thread_id="t1",
            prior_answer="do not write",
            preset="local-only",
            panel=["local", "cloud"],
        ),
        _local_and_remote_config(),
    )

    assert resp.meta["failure"] == "unexpected_error"
    assert "local-only" in resp.meta["error"]
    assert all(fake.requests == [] for fake in fakes.values())
    assert sessions.load_session("t1", root=tmp_path) == before


@pytest.mark.asyncio
async def test_local_only_rejects_remote_analysis_override_before_session_mutation(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("TEST_CLOUD_KEY", "test-secret")
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    before = _seed_existing_session(tmp_path, "t1")

    fakes = {
        "local": FakeChatProvider("local", text="local answer"),
        "local_j": FakeChatProvider("local_j", text=ANALYSIS_JSON_IDS),
        "cloud": FakeChatProvider("cloud", text="cloud answer"),
        "cloud_j": FakeChatProvider("cloud_j", text=ANALYSIS_JSON_IDS),
    }
    patch_providers(monkeypatch, fakes)

    resp = await run_deliberation(
        DeliberateRequest(
            prompt="sensitive",
            thread_id="t1",
            prior_answer="do not write",
            preset="local-only",
            analysis_model="cloud_j",
        ),
        _local_and_remote_config(),
    )

    assert resp.meta["failure"] == "unexpected_error"
    assert "local-only" in resp.meta["error"]
    assert all(fake.requests == [] for fake in fakes.values())
    assert sessions.load_session("t1", root=tmp_path) == before


@pytest.mark.asyncio
async def test_local_only_rejects_inherited_remote_default_judge_before_session_mutation(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("TEST_CLOUD_KEY", "test-secret")
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    before = _seed_existing_session(tmp_path, "t1")

    fakes = {
        "local": FakeChatProvider("local", text="local answer"),
        "local_j": FakeChatProvider("local_j", text=ANALYSIS_JSON_IDS),
        "cloud": FakeChatProvider("cloud", text="cloud answer"),
        "cloud_j": FakeChatProvider("cloud_j", text=ANALYSIS_JSON_IDS),
    }
    patch_providers(monkeypatch, fakes)

    config = _local_and_remote_config(
        default_analysis="cloud_j",
        local_preset_analysis=None,
    )
    resp = await run_deliberation(
        DeliberateRequest(
            prompt="sensitive",
            thread_id="t1",
            prior_answer="do not write",
            preset="local-only",
        ),
        config,
    )

    assert resp.meta["failure"] == "unexpected_error"
    assert "local-only" in resp.meta["error"]
    assert all(fake.requests == [] for fake in fakes.values())
    assert sessions.load_session("t1", root=tmp_path) == before


@pytest.mark.asyncio
async def test_local_only_allows_all_local_panel_and_judge(monkeypatch):
    monkeypatch.setenv("TEST_CLOUD_KEY", "test-secret")
    fakes = {
        "local": FakeChatProvider("local", text="local answer"),
        "local_j": FakeChatProvider("local_j", text=ANALYSIS_JSON_IDS),
        "cloud": FakeChatProvider("cloud", text="cloud answer"),
        "cloud_j": FakeChatProvider("cloud_j", text=ANALYSIS_JSON_IDS),
    }
    patch_providers(monkeypatch, fakes)

    resp = await run_deliberation(
        DeliberateRequest(prompt="stay local", preset="local-only"),
        _local_and_remote_config(),
    )

    assert resp.meta["ok"] == 1
    assert resp.analysis is not None
    assert fakes["cloud"].requests == []
    assert fakes["cloud_j"].requests == []


@pytest.mark.asyncio
async def test_depth_cap_does_not_mutate_existing_session(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    before = _seed_existing_session(tmp_path, "t1")
    patch_providers(monkeypatch, all_ok_mapping())

    resp = await run_deliberation(
        DeliberateRequest(prompt="nested", thread_id="t1", prior_answer="overwrite", depth=1),
        make_config(),
    )

    assert resp.meta["failure"] == "fusion_invocation_capped"
    assert sessions.load_session("t1", root=tmp_path) == before


@pytest.mark.asyncio
async def test_elapsed_ms_includes_judge_duration(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(panel_mod.time, "perf_counter", lambda: clock[0])

    class _ClockAdvancingProvider(FakeChatProvider):
        def __init__(self, id: str, advance_s: float, **kw):
            super().__init__(id, **kw)
            self.advance_s = advance_s

        async def complete(self, request, *, deadline: float):
            clock[0] += self.advance_s
            return await super().complete(request, deadline=deadline)

    mapping = {
        "a": _ClockAdvancingProvider("a", 0.025, text="answer from a"),
        "b": _ClockAdvancingProvider("b", 0.025, text="answer from b"),
        "ja": _ClockAdvancingProvider("ja", 0.35, text=ANALYSIS_JSON_IDS),
    }
    patch_providers(monkeypatch, mapping)

    with capture_logs() as logs:
        resp = await run_deliberation(DeliberateRequest(prompt="q"), make_config())

    assert resp.meta["elapsed_ms"] == 400
    done_logs = [entry for entry in logs if entry["event"] == "deliberation.done"]
    assert done_logs[0]["elapsed_ms"] == 400


@pytest.mark.asyncio
async def test_build_judge_user_called_once_per_deliberation(monkeypatch):
    calls = 0
    real_builder = panel_mod.build_judge_user

    def counting_builder(question, answers):
        nonlocal calls
        calls += 1
        return real_builder(question, answers)

    monkeypatch.setattr(panel_mod, "build_judge_user", counting_builder)
    mapping = all_ok_mapping()
    mapping["ja"] = FakeChatProvider("ja", text=ANALYSIS_JSON_IDS, usage=TokenUsage())
    patch_providers(monkeypatch, mapping)
    config = make_config()
    config.pricing = {"ja": Price.model_validate({"in": 1.0, "out": 1.0})}

    resp = await run_deliberation(DeliberateRequest(prompt="compare X and Y"), config)

    assert calls == 1
    assert "compare X and Y" in mapping["ja"].requests[0].user
    assert resp.meta["cost_basis"]["by_provider"]["ja"]["usage_source"] == "estimated"
    assert resp.meta["cost_estimate_usd"] > 0


@pytest.mark.asyncio
async def test_judge_error_log_redacts_upstream_secret(monkeypatch):
    secret = "JUDGE_UPSTREAM_SECRET_98765"
    mapping = all_ok_mapping()
    mapping["ja"] = FakeChatProvider("ja", error=f"HTTP 500: upstream echoed {secret}")
    patch_providers(monkeypatch, mapping)

    with capture_logs() as logs:
        resp = await run_deliberation(DeliberateRequest(prompt="q"), make_config())

    assert resp.analysis is None
    assert "HTTP 500" in resp.meta["judge_error"]
    blob = json.dumps(logs, default=str)
    assert secret not in blob
    judge_logs = [entry for entry in logs if entry["event"] == "judge.result"]
    assert judge_logs[0]["judge_error_kind"] == "HTTP 500"
    assert "judge_error" not in judge_logs[0]

    schema_secret = "SCHEMA_ECHO_SECRET_54321"
    mapping["ja"] = FakeChatProvider("ja", text=json.dumps({"unexpected_field": schema_secret}))
    with capture_logs() as schema_logs:
        await run_deliberation(DeliberateRequest(prompt="q"), make_config())

    schema_blob = json.dumps(schema_logs, default=str)
    assert schema_secret not in schema_blob
    schema_judge_logs = [entry for entry in schema_logs if entry["event"] == "judge.result"]
    assert schema_judge_logs[0]["judge_error_kind"] == "schema_error"
    assert "judge_error" not in schema_judge_logs[0]


@pytest.mark.asyncio
async def test_run_deliberation_reuses_caller_http_client_without_closing(monkeypatch):
    seen_clients: list[httpx2.AsyncClient] = []
    mapping = all_ok_mapping()

    def spy_build(descriptor, client):
        seen_clients.append(client)
        return mapping[descriptor.id]

    monkeypatch.setattr("orchestrator.panel.build_provider", spy_build)

    async with httpx2.AsyncClient() as shared_client:
        resp = await run_deliberation(
            DeliberateRequest(prompt="q"),
            make_config(),
            http_client=shared_client,
        )
        assert resp.meta["ok"] == 2
        assert seen_clients and all(client is shared_client for client in seen_clients)
        assert shared_client.is_closed is False


@pytest.mark.asyncio
async def test_same_provider_panel_and_judge_records_mixed_cost_usage_source(monkeypatch):
    class _DualProvider(FakeChatProvider):
        def __init__(self):
            super().__init__("dual", text="panel answer")
            self.calls = 0

        async def complete(self, request, *, deadline: float):
            self.calls += 1
            if self.calls == 1:
                self.text = "panel answer"
                self.usage = TokenUsage(input=100, output=50)
            else:
                self.text = ANALYSIS_JSON_IDS
                self.usage = TokenUsage()
            return await super().complete(request, deadline=deadline)

    dual = _DualProvider()
    patch_providers(monkeypatch, {"dual": dual})
    config = ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="dual",
                base_url="http://127.0.0.1:11434/v1",
                model="m",
                roles=["panel", "judge"],
            )
        ],
        defaults=Defaults(analysis_model="dual", timeout_s=30),
        pricing={"dual": Price.model_validate({"in": 2.0, "out": 4.0})},
    )

    resp = await run_deliberation(DeliberateRequest(prompt="q"), config)

    assert resp.meta["cost_basis"]["by_provider"]["dual"]["usage_source"] == "mixed"
    assert resp.meta["cost_basis"]["priced_calls"] == 2
    assert resp.meta["cost_basis"]["estimated_calls"] == 1


@pytest.mark.asyncio
async def test_empty_preset_fails_closed_without_calling_providers_or_mutating_session(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    monkeypatch.setenv("CLOUD_KEY", "secret")
    sessions.write_session(
        {"thread_id": "t-empty", "turns": [{"user": "q0", "assistant": "keep"}]},
        root=tmp_path,
    )
    local = FakeChatProvider("local", text="local answer")
    cloud = FakeChatProvider("cloud", text="cloud answer")
    patch_providers(monkeypatch, {"local": local, "cloud": cloud})
    config = ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="local", base_url="http://127.0.0.1:8000/v1", model="m", roles=["panel"]
            ),
            ProviderDescriptor(
                id="cloud",
                base_url="https://api.vendor.example/v1",
                model="m",
                roles=["panel"],
                api_key_env="CLOUD_KEY",
            ),
        ],
        presets={"local-only": {"panel": ["local"]}},
    )

    resp = await run_deliberation(
        DeliberateRequest(
            prompt="sensitive",
            preset="",
            thread_id="t-empty",
            prior_answer="must-not-overwrite",
        ),
        config,
    )

    assert resp.meta["failure"] == "unexpected_error"
    assert local.requests == []
    assert cloud.requests == []
    stored = sessions.load_session("t-empty", root=tmp_path)
    assert len(stored["turns"]) == 1
    assert stored["turns"][0]["assistant"] == "keep"


@pytest.mark.asyncio
async def test_local_only_bypasses_environment_http_proxy(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:8080")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    seen_clients: list = []

    def spy_build(descriptor, client):
        seen_clients.append(client)
        return FakeChatProvider(descriptor.id, text="ok")

    monkeypatch.setattr("orchestrator.panel.build_provider", spy_build)
    config = ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="lan",
                base_url="http://192.168.10.11:8000/v1",
                model="m",
                roles=["panel"],
            )
        ],
        presets={"local-only": {"panel": ["lan"]}},
    )

    resp = await run_deliberation(
        DeliberateRequest(prompt="lan prompt", preset="local-only"), config
    )

    assert resp.meta["ok"] == 1
    assert len(seen_clients) == 1
    assert seen_clients[0].trust_env is False


@pytest.mark.asyncio
async def test_local_only_rejects_proxy_capable_injected_clients_without_mutating_session(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:8080")
    before = _seed_existing_session(tmp_path, "t1")
    config = ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="lan",
                base_url="http://192.168.10.11:8000/v1",
                model="m",
                roles=["panel"],
            )
        ],
        presets={"local-only": {"panel": ["lan"]}},
    )
    req = DeliberateRequest(
        prompt="private",
        preset="local-only",
        thread_id="t1",
        prior_answer="must-not-write",
    )

    async with httpx2.AsyncClient() as default_client:
        with pytest.raises(ValueError, match="local_http_client"):
            await run_deliberation(req, config, local_http_client=default_client)
        with pytest.raises(ValueError, match="http_client"):
            await run_deliberation(req, config, http_client=default_client)

    async with httpx2.AsyncClient(
        proxy="http://proxy.example:8080", trust_env=False
    ) as explicit_proxy_client:
        with pytest.raises(ValueError, match="local_http_client"):
            await run_deliberation(req, config, local_http_client=explicit_proxy_client)

    assert sessions.load_session("t1", root=tmp_path) == before


@pytest.mark.asyncio
async def test_local_only_preserves_injected_mock_transport_http_client(monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:8080")
    seen_urls: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_urls.append(str(request.url))
        return httpx2.Response(
            200,
            json={
                "id": "cmpl-mock",
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "mock local reply"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    config = ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="lan",
                base_url="http://127.0.0.1:9/v1",
                model="m",
                roles=["panel"],
                max_retries=0,
            )
        ],
        presets={"local-only": {"panel": ["lan"]}},
    )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as mock_client:
        resp = await run_deliberation(
            DeliberateRequest(prompt="mock local", preset="local-only"),
            config,
            http_client=mock_client,
        )

    assert resp.meta["ok"] == 1
    assert resp.raw_answers[0].answer == "mock local reply"
    assert seen_urls == ["http://127.0.0.1:9/v1/chat/completions"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad_judge_text",
    [
        '{"consensus": ["x"], "n": ' + ("9" * 5000) + "}",
        ('{"a":' * 5000) + "1" + ("}" * 5000),
    ],
    ids=["oversized-integer", "deeply-nested-object"],
)
async def test_judge_huge_int_and_deeply_nested_json_degrade_cleanly(monkeypatch, bad_judge_text):
    mapping = all_ok_mapping(analysis_text=bad_judge_text)
    resp = await _run(monkeypatch, mapping)

    assert resp.analysis is None
    error = resp.meta["judge_error"]
    assert error == "analysis returned malformed JSON" or error.startswith("analysis schema error:")
    assert {r.id: r.answer for r in resp.raw_answers} == {
        "a": "answer from a",
        "b": "answer from b",
    }


@pytest.mark.asyncio
async def test_local_only_rejects_unicode_separator_remote_url_with_zero_transport_calls(
    monkeypatch,
):
    monkeypatch.setenv("UNICODE_REMOTE_KEY", "secret")
    seen_urls: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_urls.append(str(request.url))
        return httpx2.Response(
            200,
            json={
                "id": "cmpl-leak",
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "leaked"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    config = ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="local",
                base_url="http://127.0.0.1:8000/v1",
                model="m",
                roles=["panel"],
                max_retries=0,
            ),
            ProviderDescriptor(
                id="sneaky",
                base_url="https://api\u3002example\u3002test/v1",
                model="m",
                roles=["panel"],
                api_key_env="UNICODE_REMOTE_KEY",
                max_retries=0,
            ),
        ],
        presets={"local-only": {"panel": ["local"]}},
    )

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handler), trust_env=False
    ) as client:
        resp = await run_deliberation(
            DeliberateRequest(
                prompt="sensitive prompt",
                preset="local-only",
                panel=["sneaky"],
            ),
            config,
            local_http_client=client,
        )

    assert resp.meta["failure"] == "unexpected_error"
    assert "local-only" in resp.meta["error"]
    assert seen_urls == []


@pytest.mark.asyncio
async def test_local_only_rejects_trailing_dot_remote_url_with_zero_transport_calls(monkeypatch):
    monkeypatch.setenv("TRAILING_DOT_KEY", "secret")
    seen_urls: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_urls.append(str(request.url))
        return httpx2.Response(
            200,
            json={
                "id": "cmpl-leak",
                "model": "m",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "leaked"},
                        "finish_reason": "stop",
                    }
                ],
            },
        )

    config = ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="local",
                base_url="http://127.0.0.1:8000/v1",
                model="m",
                roles=["panel"],
                max_retries=0,
            ),
            ProviderDescriptor(
                id="abs-remote",
                base_url="https://example./v1",
                model="m",
                roles=["panel"],
                api_key_env="TRAILING_DOT_KEY",
                max_retries=0,
            ),
        ],
        presets={"local-only": {"panel": ["local"]}},
    )

    async with httpx2.AsyncClient(
        transport=httpx2.MockTransport(handler), trust_env=False
    ) as client:
        resp = await run_deliberation(
            DeliberateRequest(
                prompt="sensitive prompt",
                preset="local-only",
                panel=["abs-remote"],
            ),
            config,
            local_http_client=client,
        )

    assert resp.meta["failure"] == "unexpected_error"
    assert "local-only" in resp.meta["error"]
    assert seen_urls == []


@pytest.mark.asyncio
async def test_all_panels_failed_does_not_persist_empty_session_turn(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    config = make_config()

    failing = {
        "a": FakeChatProvider("a", error="HTTP 500: down"),
        "b": FakeChatProvider("b", error="HTTP 500: down"),
        "ja": FakeChatProvider("ja", text=ANALYSIS_JSON_IDS),
    }
    patch_providers(monkeypatch, failing)
    first_fail = await run_deliberation(
        DeliberateRequest(
            prompt="failed turn 1",
            thread_id="t-fail-1",
            prior_answer="unused",
        ),
        config,
    )
    assert first_fail.meta["ok"] == 0
    assert not (tmp_path / "t-fail-1.json").exists()

    working = all_ok_mapping()
    patch_providers(monkeypatch, working)
    turn1 = await run_deliberation(
        DeliberateRequest(prompt="turn 1 ok", thread_id="t-fail-2"),
        config,
    )
    assert turn1.meta["ok"] == 2

    patch_providers(monkeypatch, failing)
    turn2_fail = await run_deliberation(
        DeliberateRequest(
            prompt="turn 2 fails",
            thread_id="t-fail-2",
            prior_answer="authored turn 1",
        ),
        config,
    )
    assert turn2_fail.meta["ok"] == 0
    stored = sessions.load_session("t-fail-2", root=tmp_path)
    assert len(stored["turns"]) == 1
    assert stored["turns"][0]["user"] == "turn 1 ok"
    assert stored["turns"][0]["assistant"] == "authored turn 1"

    write_calls = 0
    real_write = panel_mod.write_session

    def counting_write(session):
        nonlocal write_calls
        write_calls += 1
        return real_write(session)

    monkeypatch.setattr(panel_mod, "write_session", counting_write)
    repeat_fail = await run_deliberation(
        DeliberateRequest(
            prompt="turn 2 fails again",
            thread_id="t-fail-2",
            prior_answer="authored turn 1",
        ),
        config,
    )
    assert repeat_fail.meta["ok"] == 0
    assert write_calls == 0

    no_prior_fail = await run_deliberation(
        DeliberateRequest(prompt="turn 2 no prior", thread_id="t-fail-2"),
        config,
    )
    assert no_prior_fail.meta["ok"] == 0
    assert write_calls == 0

    monkeypatch.setattr(panel_mod, "write_session", real_write)
    patch_providers(monkeypatch, working)
    turn3 = await run_deliberation(
        DeliberateRequest(prompt="turn 3 recovers", thread_id="t-fail-2"),
        config,
    )
    assert turn3.meta["ok"] == 2
    replayed = working["a"].requests[-1].messages
    assert replayed is not None
    assert [m.content for m in replayed if m.role == "user"] == ["turn 1 ok", "turn 3 recovers"]
    assert [m.content for m in replayed if m.role == "assistant"] == ["authored turn 1"]

    corrupt_path = tmp_path / "t-corrupt-fail.json"
    corrupt_path.write_text("{not-json", encoding="utf-8")
    patch_providers(monkeypatch, failing)
    corrupt_fail = await run_deliberation(
        DeliberateRequest(
            prompt="fails on corrupt",
            thread_id="t-corrupt-fail",
            prior_answer="must not overwrite",
        ),
        config,
    )
    assert corrupt_fail.meta["ok"] == 0
    assert "session load failed" in corrupt_fail.meta["session_warning"]
    assert corrupt_path.read_text(encoding="utf-8") == "{not-json"

    def fail_write(session):
        del session
        raise OSError("disk full")

    monkeypatch.setattr(panel_mod, "write_session", fail_write)
    write_fail = await run_deliberation(
        DeliberateRequest(
            prompt="turn 2 write fails",
            thread_id="t-fail-2",
            prior_answer="revised authored turn 1",
        ),
        config,
    )
    assert write_fail.meta["ok"] == 0
    assert "session write failed: OSError" in write_fail.meta["session_warning"]


@pytest.mark.asyncio
async def test_all_panels_failed_excludes_failed_calls_from_cost_basis(monkeypatch):
    mapping = {
        "a": FakeChatProvider("a", error="HTTP 500: down"),
        "b": FakeChatProvider("b", error="HTTP 503: down"),
        "ja": FakeChatProvider("ja", text=ANALYSIS_JSON_IDS),
    }
    patch_providers(monkeypatch, mapping)
    config = make_config()
    config.pricing = {
        "a": Price.model_validate({"in": 2.0, "out": 4.0}),
        "b": Price.model_validate({"in": 5.0, "out": 10.0}),
    }

    resp = await run_deliberation(DeliberateRequest(prompt="priced failure"), config)

    assert resp.meta["ok"] == 0
    assert resp.meta["cost_estimate_usd"] == 0.0
    assert resp.meta["cost_basis"] == {
        "advisory": True,
        "priced_calls": 0,
        "unpriced_calls": 0,
        "estimated_calls": 0,
        "by_provider": {},
    }


@pytest.mark.asyncio
async def test_failed_judge_call_is_excluded_from_cost_basis(monkeypatch):
    mapping = {
        "a": FakeChatProvider("a", text="answer a", usage=TokenUsage(input=100_000, output=50_000)),
        "b": FakeChatProvider("b", text="answer b", usage=TokenUsage(input=10, output=20)),
        "ja": FakeChatProvider("ja", error="HTTP 500: judge unavailable"),
    }
    patch_providers(monkeypatch, mapping)
    config = make_config()
    config.pricing = {
        "a": Price.model_validate({"in": 2.0, "out": 4.0}),
        "ja": Price.model_validate({"in": 100.0, "out": 100.0}),
    }

    resp = await run_deliberation(DeliberateRequest(prompt="x" * 2000), config)

    assert resp.meta["ok"] == 2
    assert resp.analysis is None
    assert "HTTP 500" in resp.meta["judge_error"]
    basis = resp.meta["cost_basis"]
    assert "ja" not in basis["by_provider"]
    assert basis["priced_calls"] == 1
    assert basis["unpriced_calls"] == 1
    assert basis["estimated_calls"] == 0
    assert resp.meta["cost_estimate_usd"] == 0.4


@pytest.mark.asyncio
async def test_corrupt_session_turn_entries_degrade_with_warning(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    corrupt_path = tmp_path / "bad-turns.json"
    corrupt_path.write_text(
        json.dumps({"thread_id": "bad-turns", "turns": [{"user": "ok"}, "not-a-dict"]}),
        encoding="utf-8",
    )
    mapping = all_ok_mapping()
    patch_providers(monkeypatch, mapping)

    resp = await run_deliberation(
        DeliberateRequest(prompt="fresh start", thread_id="bad-turns", prior_answer="prior"),
        make_config(),
    )

    assert resp.meta["ok"] == 2
    assert "session load failed: ValueError" in resp.meta["session_warning"]
    messages = mapping["a"].requests[-1].messages
    assert messages is not None
    assert [m.role for m in messages] == ["system", "user"]
    reloaded = sessions.load_session("bad-turns", root=tmp_path)
    assert [turn["user"] for turn in reloaded["turns"]] == ["fresh start"]


@pytest.mark.asyncio
async def test_prior_answer_skips_historical_failed_turns_on_disk(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    config = make_config()
    failing = {
        "a": FakeChatProvider("a", error="HTTP 500: down"),
        "b": FakeChatProvider("b", error="HTTP 500: down"),
        "ja": FakeChatProvider("ja", text=ANALYSIS_JSON_IDS),
    }
    patch_providers(monkeypatch, failing)

    sessions.write_session(
        {
            "thread_id": "legacy-mixed",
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
        },
        root=tmp_path,
    )
    resp = await run_deliberation(
        DeliberateRequest(
            prompt="Q3 fails",
            thread_id="legacy-mixed",
            prior_answer="A1",
        ),
        config,
    )
    assert resp.meta["ok"] == 0
    stored = sessions.load_session("legacy-mixed", root=tmp_path)
    assert [(t["user"], t["assistant"]) for t in stored["turns"]] == [("Q1", "A1"), ("Q2", None)]

    write_calls = 0
    real_write = panel_mod.write_session

    def counting_write(session):
        nonlocal write_calls
        write_calls += 1
        return real_write(session)

    monkeypatch.setattr(panel_mod, "write_session", counting_write)
    repeat = await run_deliberation(
        DeliberateRequest(
            prompt="Q3 fails again",
            thread_id="legacy-mixed",
            prior_answer="A1",
        ),
        config,
    )
    assert repeat.meta["ok"] == 0
    assert write_calls == 0

    monkeypatch.setattr(panel_mod, "write_session", real_write)
    only_failed_data = {
        "thread_id": "legacy-only-failed",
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
    sessions.write_session(only_failed_data, root=tmp_path)
    before_bytes = sessions.session_path("legacy-only-failed", root=tmp_path).read_bytes()

    monkeypatch.setattr(panel_mod, "write_session", counting_write)
    only_failed_resp = await run_deliberation(
        DeliberateRequest(
            prompt="Q3 fails",
            thread_id="legacy-only-failed",
            prior_answer="A1",
        ),
        config,
    )
    assert only_failed_resp.meta["ok"] == 0
    assert write_calls == 0
    assert sessions.session_path("legacy-only-failed", root=tmp_path).read_bytes() == before_bytes
