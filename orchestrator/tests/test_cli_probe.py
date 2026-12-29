"""Connection test and live model discovery (token-safe)."""

from __future__ import annotations

import httpx2

from orchestrator.cli.probe import check_member, list_model_metadata

BASE = "https://api.example.test/v1"
TOKEN = "sk-supersecret-token"


def test_list_model_metadata_parses_data():
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == f"{BASE}/models"
        return httpx2.Response(
            200,
            json={
                "data": [
                    {"id": "model-a", "context_window": 4096},
                    {"id": "model-b", "context_length": 8192},
                ]
            },
        )

    models = list_model_metadata(
        BASE, TOKEN, provider_key="openai", transport=httpx2.MockTransport(handler)
    )
    assert models is not None
    assert [(m.id, m.context_window) for m in models] == [("model-a", 4096), ("model-b", 8192)]


def test_list_model_metadata_returns_none_on_failure():
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500, text="boom")

    assert list_model_metadata(BASE, TOKEN, transport=httpx2.MockTransport(handler)) is None


def test_test_member_ok():
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == f"{BASE}/chat/completions"
        return httpx2.Response(200, json={"choices": [{"message": {"content": "pong"}}]})

    assert check_member(BASE, TOKEN, "m", transport=httpx2.MockTransport(handler)).status == "ok"


def test_test_member_auth_error():
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(401, text="nope")

    assert (
        check_member(BASE, TOKEN, "m", transport=httpx2.MockTransport(handler)).status
        == "auth_error"
    )


def test_test_member_model_not_found():
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(404, text="no model")

    assert (
        check_member(BASE, TOKEN, "m", transport=httpx2.MockTransport(handler)).status
        == "model_not_found"
    )


def test_test_member_unreachable():
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused")

    assert (
        check_member(BASE, TOKEN, "m", transport=httpx2.MockTransport(handler)).status
        == "unreachable"
    )


def test_token_never_appears_in_results():
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(401, text=TOKEN)

    result = check_member(BASE, TOKEN, "m", transport=httpx2.MockTransport(handler))
    assert TOKEN not in result.detail
    assert TOKEN not in result.status
