"""Provider resilience: deadline, retry policy, backoff/jitter, catch-all."""

from __future__ import annotations

import asyncio
import time

import httpx2
import pytest

from orchestrator.fakes import FakeChatProvider
from orchestrator.models import ChatRequest
from orchestrator.panel import _call_provider
from orchestrator.providers.openai_compatible import OpenAiCompatibleProvider
from orchestrator.settings import ProviderDescriptor

URL = "https://example.test/v1/chat/completions"
_OK = {"choices": [{"message": {"content": "ok"}}]}


def _provider(client, **kw):
    desc = ProviderDescriptor(id="p", base_url="https://example.test/v1", model="m", **kw)
    return OpenAiCompatibleProvider(desc, client)


async def _always_retry(attempt, deadline):
    return True


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status,retryable",
    [
        (408, True),
        (409, True),
        (425, True),
        (429, True),
        (500, True),
        (503, True),
        (400, False),
        (401, False),
        (403, False),
        (404, False),
        (422, False),
    ],
)
async def test_status_retry_policy(monkeypatch, status, retryable):
    calls = {"n": 0}

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == URL
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx2.Response(status, text="transient")
        return httpx2.Response(200, json=_OK)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        provider = _provider(client, max_retries=1)
        monkeypatch.setattr(provider, "_backoff", _always_retry)
        result = await provider.complete(
            ChatRequest(system="s", user="u"), deadline=time.monotonic() + 30
        )

    if retryable:
        assert result.status == "ok"
        assert calls["n"] == 2
    else:
        assert result.status == "error"
        assert f"HTTP {status}" in (result.error or "")
        assert calls["n"] == 1


@pytest.mark.asyncio
async def test_complete_short_circuits_on_expired_deadline():
    async with httpx2.AsyncClient() as client:
        provider = _provider(client, max_retries=2)
        result = await provider.complete(
            ChatRequest(system="s", user="u"), deadline=time.monotonic() - 1
        )
    assert result.status == "error"
    assert "overall deadline exceeded" in (result.error or "")


@pytest.mark.asyncio
async def test_connection_error_retries_then_recovers(monkeypatch):
    calls = {"n": 0}

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == URL
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx2.ConnectError("refused")
        return httpx2.Response(200, json=_OK)

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        provider = _provider(client, max_retries=1)
        monkeypatch.setattr(provider, "_backoff", _always_retry)
        result = await provider.complete(
            ChatRequest(system="s", user="u"), deadline=time.monotonic() + 30
        )
    assert result.status == "ok"
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_connection_error_exhausts_max_retries(monkeypatch):
    calls = {"n": 0}

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == URL
        calls["n"] += 1
        raise httpx2.ConnectError("refused")

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        provider = _provider(client, max_retries=2)
        monkeypatch.setattr(provider, "_backoff", _always_retry)
        result = await provider.complete(
            ChatRequest(system="s", user="u"), deadline=time.monotonic() + 30
        )
    assert result.status == "error"
    assert calls["n"] == 3


@pytest.mark.asyncio
async def test_backoff_jitter_range_and_deadline_bound(monkeypatch):
    sleeps: list[float] = []
    jitter_calls = 0

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    def fake_jitter():
        nonlocal jitter_calls
        jitter_calls += 1
        return 0.05

    monkeypatch.setattr("orchestrator.providers.openai_compatible.asyncio.sleep", fake_sleep)
    monkeypatch.setattr(
        "orchestrator.providers.openai_compatible._retry_jitter_seconds", fake_jitter
    )

    async with httpx2.AsyncClient() as client:
        provider = _provider(client)
        assert await provider._backoff(0, deadline=time.monotonic() + 100) is True
        assert await provider._backoff(0, deadline=time.monotonic() + 0.001) is False

    assert jitter_calls == 2
    assert sleeps == [pytest.approx(0.25)]


@pytest.mark.asyncio
async def test_call_provider_records_raised_exception():
    class _Boom:
        id = "boom"
        model = "m"

        async def complete(self, request, *, deadline):
            raise RuntimeError("kaboom")

    result = await _call_provider(_Boom(), ChatRequest(system="s", user="u"), time.monotonic() + 30)
    assert result.status == "error"
    assert "kaboom" in (result.error or "")


@pytest.mark.asyncio
async def test_call_provider_deadline_short_circuit_skips_call():
    fake = FakeChatProvider("p")
    result = await _call_provider(fake, ChatRequest(system="s", user="u"), time.monotonic() - 1)
    assert result.status == "error"
    assert "overall deadline exceeded" in (result.error or "")
    assert fake.requests == []


@pytest.mark.asyncio
async def test_call_provider_enforces_deadline_against_hanging_provider(monkeypatch):
    entered = asyncio.Event()
    never = asyncio.Event()
    observed_timeouts: list[float] = []
    real_wait_for = asyncio.wait_for

    class _Hanging:
        id = "hang"
        model = "m"

        async def complete(self, request, *, deadline):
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
    monkeypatch.setattr("orchestrator.panel.monotonic", lambda: 200.0)
    monkeypatch.setattr("orchestrator.panel.asyncio.wait_for", deterministic_wait_for)
    assert time.monotonic is real_monotonic

    result = await real_wait_for(
        _call_provider(
            _Hanging(),
            ChatRequest(system="s", user="u"),
            205.0,
        ),
        timeout=5.0,
    )
    assert entered.is_set()
    assert observed_timeouts == [pytest.approx(5.0)]
    assert result.status == "error"
    assert result.error
