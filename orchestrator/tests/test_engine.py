from __future__ import annotations

import json
import os
import tempfile

import httpx2
import pytest
from pydantic import ValidationError

from orchestrator.json_utils import parse_lenient
from orchestrator.models import ChatMessage, ChatRequest
from orchestrator.providers.factory import build_provider
from orchestrator.providers.openai_compatible import OpenAiCompatibleProvider
from orchestrator.settings import ProviderDescriptor, load_config


def test_lenient_json_parser_handles_fences():
    assert parse_lenient('noise ```json\n{"a": 1}\n```') == {"a": 1}


def test_lenient_json_recovers_outer_brace_past_bad_fence():
    assert parse_lenient('prose {"real": 1} ```json\nnot json\n```') == {"real": 1}


def test_lenient_json_tries_each_fenced_block():
    text = '```\nnot json\n```\n```json\n{"ok": true}\n```'
    assert parse_lenient(text) == {"ok": True}


def test_lenient_json_recovers_object_past_braces_in_prose():
    # Reasoning that mentions braces around the real object must not make the
    # extraction span the prose and fail.
    assert parse_lenient('I considered {option A} and {option B}.\n{"consensus": ["x"]}') == {
        "consensus": ["x"]
    }
    assert parse_lenient('{"consensus": ["x"]}\nNote: see {appendix}') == {"consensus": ["x"]}


def test_build_provider_is_always_openai_compatible():
    for kind in ("openai", "openrouter"):
        desc = ProviderDescriptor(id="p", kind=kind, base_url="http://x/v1", model="m")
        assert isinstance(build_provider(desc, None), OpenAiCompatibleProvider)


def test_anthropic_kind_is_rejected():
    with pytest.raises(ValidationError):
        ProviderDescriptor(id="p", kind="anthropic", base_url="http://x/v1", model="m")


def test_config_validation_missing_secret():
    with tempfile.NamedTemporaryFile("w", delete=False) as f:
        f.write(
            "providers:\n- id: p\n  base_url: http://x/v1\n  model: m\n  api_key_env: MISSING_KEY\n"
        )
    try:
        with pytest.raises(ValueError, match="MISSING_KEY"):
            load_config(f.name)
    finally:
        os.unlink(f.name)


@pytest.mark.asyncio
async def test_openai_provider_success_and_4xx_and_retry():
    desc = ProviderDescriptor(id="p", base_url="https://example.test/v1", model="m", max_retries=1)

    called = {"ok": False}

    def ok_handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "https://example.test/v1/chat/completions"
        called["ok"] = True
        return httpx2.Response(
            200,
            json={
                "model": "m",
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 2},
            },
        )

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(ok_handler)) as client:
        provider = OpenAiCompatibleProvider(desc, client)
        result = await provider.complete(ChatRequest(system="s", user="u"), deadline=9999999999)
        assert called["ok"]
        assert result.status == "ok"
        assert result.text == "ok"
        assert result.usage.output == 2

    def auth_error_handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(401, text="bad")

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(auth_error_handler)) as client:
        provider = OpenAiCompatibleProvider(desc, client)
        result = await provider.complete(ChatRequest(system="s", user="u"), deadline=9999999999)
        assert result.status == "error"
        assert "HTTP 401" in (result.error or "")

    calls = {"n": 0}

    def retry_handler(request: httpx2.Request) -> httpx2.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx2.Response(500, text="oops")
        return httpx2.Response(200, json={"choices": [{"message": {"content": "retry ok"}}]})

    async with httpx2.AsyncClient(transport=httpx2.MockTransport(retry_handler)) as client:
        provider = OpenAiCompatibleProvider(desc, client)
        result = await provider.complete(ChatRequest(system="s", user="u"), deadline=9999999999)
        assert result.status == "ok"
        assert result.text == "retry ok"
        assert calls["n"] == 2


@pytest.mark.asyncio
async def test_complete_never_raises_on_response_validation_error(monkeypatch):
    from openai import APIResponseValidationError

    desc = ProviderDescriptor(id="p", base_url="https://example.test/v1", model="m", max_retries=2)

    calls = {"n": 0}

    class _Boom:
        async def create(self, **kwargs):
            calls["n"] += 1
            request = httpx2.Request("POST", "https://example.test/v1/chat/completions")
            response = httpx2.Response(200, request=request, json={"bad": "shape"})
            raise APIResponseValidationError(response=response, body=None, message="bad shape")

    class _FakeClient:
        class chat:
            completions = _Boom()

    async with httpx2.AsyncClient() as client:
        provider = OpenAiCompatibleProvider(desc, client)
        monkeypatch.setattr(provider, "_client", lambda: _FakeClient())
        result = await provider.complete(ChatRequest(system="s", user="u"), deadline=9999999999)

    assert result.status == "error"
    assert "bad shape" in (result.error or "")
    assert result.model == "m"
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_no_imladris_depth_header_is_sent():
    captured = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured["headers"] = {k.lower() for k in request.headers}
        return httpx2.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    desc = ProviderDescriptor(id="p", base_url="https://example.test/v1", model="m")
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        provider = OpenAiCompatibleProvider(desc, client)
        await provider.complete(ChatRequest(system="s", user="u"), deadline=9999999999)
    assert "x-imladris-depth" not in captured["headers"]


@pytest.mark.asyncio
async def test_openai_provider_sends_messages_verbatim_when_present():
    captured = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx2.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    desc = ProviderDescriptor(id="p", base_url="https://example.test/v1", model="m")
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        provider = OpenAiCompatibleProvider(desc, client)
        await provider.complete(
            ChatRequest(
                messages=[
                    ChatMessage(role="system", content="sys"),
                    ChatMessage(role="user", content="old"),
                    ChatMessage(role="assistant", content="answer"),
                    ChatMessage(role="user", content="new"),
                ]
            ),
            deadline=9999999999,
        )

    assert captured["body"]["messages"] == [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "old"},
        {"role": "assistant", "content": "answer"},
        {"role": "user", "content": "new"},
    ]


@pytest.mark.asyncio
async def test_openai_provider_coerces_null_token_usage_to_zero():
    payloads = iter(
        [
            {
                "id": "c1",
                "object": "chat.completion",
                "created": 1,
                "model": "m",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": "ok-null"}}],
                "usage": {
                    "prompt_tokens": None,
                    "completion_tokens": None,
                    "total_tokens": None,
                },
            },
            {
                "id": "c2",
                "object": "chat.completion",
                "created": 1,
                "model": "m",
                "choices": [
                    {"index": 0, "message": {"role": "assistant", "content": "ok-partial"}}
                ],
                "usage": {
                    "prompt_tokens": 7,
                    "completion_tokens": None,
                    "total_tokens": 7,
                },
            },
        ]
    )

    def handler(request: httpx2.Request) -> httpx2.Response:
        del request
        return httpx2.Response(200, json=next(payloads))

    desc = ProviderDescriptor(id="p", base_url="https://example.test/v1", model="m")
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handler)) as client:
        provider = OpenAiCompatibleProvider(desc, client)
        first = await provider.complete(ChatRequest(system="s", user="u"), deadline=9999999999)
        second = await provider.complete(ChatRequest(system="s", user="u"), deadline=9999999999)

    assert first.status == "ok"
    assert first.text == "ok-null"
    assert first.usage.input == 0
    assert first.usage.output == 0

    assert second.status == "ok"
    assert second.text == "ok-partial"
    assert second.usage.input == 7
    assert second.usage.output == 0
