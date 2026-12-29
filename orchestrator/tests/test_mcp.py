"""MCP surface: tool surface, secret-safe status, clean short-circuit."""

from __future__ import annotations

import asyncio
import json

import httpx2
import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError
from structlog.testing import capture_logs

from orchestrator import mcp_server, sessions
from orchestrator.fakes import FakeChatProvider
from orchestrator.mcp_server import mcp


def _write_config(tmp_path, monkeypatch, providers, **extra):
    cfg = {"providers": providers, **extra}
    path = tmp_path / "imladris.json"
    path.write_text(json.dumps(cfg), encoding="utf-8")
    monkeypatch.setenv("IMLADRIS_CONFIG", str(path))
    return path


@pytest.mark.asyncio
async def test_tool_surface_and_council_prompt():
    async with Client(mcp) as client:
        tools = {t.name for t in await client.list_tools()}
        prompts = {p.name for p in await client.list_prompts()}
    assert {"imladris", "imladris_status", "imladris_clear_sessions"} <= tools
    assert "council" in prompts
    assert "council-session" in prompts


@pytest.mark.asyncio
async def test_status_leaks_no_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_SECRET_TOKEN", "topsecretvalue")
    _write_config(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "p",
                "base_url": "https://api.example.com/v1",
                "model": "m",
                "roles": ["panel"],
                "api_key_env": "MY_SECRET_TOKEN",
            }
        ],
    )
    async with Client(mcp) as client:
        result = await client.call_tool("imladris_status", {})
    blob = json.dumps(result.data)
    assert "MY_SECRET_TOKEN" not in blob
    assert "topsecretvalue" not in blob
    assert result.data["providers"][0]["requires_secret"] is True


@pytest.mark.asyncio
async def test_imladris_returns_clean_short_circuit_when_unreachable(tmp_path, monkeypatch):
    _write_config(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "p",
                "base_url": "http://127.0.0.1:9/v1",
                "model": "m",
                "roles": ["panel"],
                "max_retries": 0,
                "timeout_s": 5,
            }
        ],
    )
    async with Client(mcp) as client:
        result = await client.call_tool("imladris", {"prompt": "anything", "timeout_s": 5})
    data = result.data
    assert data["meta"]["ok"] == 0
    assert data["meta"]["failure"] == "all_panels_failed"
    assert data["meta"]["contract_version"] == "1"
    assert data["analysis"] is None
    assert isinstance(data["text"], str) and data["text"]


@pytest.mark.asyncio
async def test_input_schema_advertises_bounds_enums_descriptions():
    async with Client(mcp) as client:
        tools = {t.name: t for t in await client.list_tools()}
    schema = tools["imladris"].input_schema
    blob = json.dumps(schema)
    assert '"maxLength": 200000' in blob
    assert '"maxItems": 8' in blob
    assert '"maximum": 2' in blob
    assert all(level in blob for level in ('"low"', '"medium"', '"high"'))
    assert schema["properties"]["prompt"]["description"]
    assert schema["properties"]["analysis_model"]["description"]


@pytest.mark.asyncio
async def test_out_of_range_arg_rejected_at_protocol_boundary():
    async with Client(mcp) as client:
        with pytest.raises(ToolError):
            await client.call_tool("imladris", {"prompt": "x", "temperature": 9})


@pytest.mark.asyncio
async def test_status_discloses_egress_without_leaking_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("CLOUD_TOKEN", "supersecret")
    _write_config(
        tmp_path,
        monkeypatch,
        [
            {"id": "local", "base_url": "http://127.0.0.1/v1", "model": "m", "roles": ["panel"]},
            {
                "id": "cloud",
                "base_url": "https://api.vendor.com/v1",
                "model": "m",
                "roles": ["panel"],
                "api_key_env": "CLOUD_TOKEN",
            },
        ],
    )
    async with Client(mcp) as client:
        result = await client.call_tool("imladris_status", {})
    egress = {p["id"]: p["egress"] for p in result.data["providers"]}
    assert egress == {"local": "on-prem", "cloud": "off-prem"}
    blob = json.dumps(result.data)
    assert "CLOUD_TOKEN" not in blob and "supersecret" not in blob


@pytest.mark.asyncio
async def test_invalid_thread_id_returns_typed_envelope_not_toolerror(tmp_path, monkeypatch):
    _write_config(
        tmp_path,
        monkeypatch,
        [{"id": "p", "base_url": "http://127.0.0.1:9/v1", "model": "m", "roles": ["panel"]}],
    )
    async with Client(mcp) as client:
        result = await client.call_tool(
            "imladris", {"prompt": "anything", "thread_id": "bad/thread"}
        )
    data = result.data
    assert data["meta"]["failure"] == "unexpected_error"
    assert data["meta"]["contract_version"] == "1"
    assert isinstance(data["text"], str) and data["text"]


@pytest.mark.asyncio
async def test_config_load_error_does_not_leak_secrets(tmp_path, monkeypatch):
    monkeypatch.delenv("UNSET_PROVIDER_SECRET", raising=False)
    _write_config(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "p",
                "base_url": "https://api.vendor.com/v1",
                "model": "m",
                "roles": ["panel"],
                "api_key_env": "UNSET_PROVIDER_SECRET",
                "headers": {"Authorization": "Bearer sk-LEAKED-HEADER-VALUE"},
            }
        ],
    )
    with capture_logs() as logs:
        async with Client(mcp) as client:
            result = await client.call_tool("imladris", {"prompt": "anything"})
    data = result.data
    assert data["meta"]["failure"] == "unexpected_error"
    assert isinstance(data["text"], str) and data["text"]
    leaks = ("UNSET_PROVIDER_SECRET", "sk-LEAKED-HEADER-VALUE")
    response_blob = json.dumps(data)
    log_blob = json.dumps(logs, default=str)
    for secret in leaks:
        assert secret not in response_blob
        assert secret not in log_blob


@pytest.mark.asyncio
async def test_status_config_load_error_does_not_leak_secrets(tmp_path, monkeypatch):
    monkeypatch.delenv("UNSET_PROVIDER_SECRET", raising=False)
    _write_config(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "p",
                "base_url": "https://api.vendor.com/v1",
                "model": "m",
                "roles": ["panel"],
                "api_key_env": "UNSET_PROVIDER_SECRET",
                "headers": {"Authorization": "Bearer sk-LEAKED-HEADER-VALUE"},
            }
        ],
    )
    async with Client(mcp) as client:
        result = await client.call_tool("imladris_status", {})

    data = result.data
    assert data["ok"] is False
    blob = json.dumps(data)
    for secret in ("UNSET_PROVIDER_SECRET", "sk-LEAKED-HEADER-VALUE"):
        assert secret not in blob


@pytest.mark.asyncio
async def test_council_session_prompt_states_thread_id_format():
    async with Client(mcp) as client:
        result = await client.get_prompt("council-session", {"thread_id": "t1", "question": "q"})
    assert "[A-Za-z0-9_-]{1,64}" in result.messages[0].content.text


@pytest.mark.asyncio
async def test_lifespan_client_reused_across_sequential_concurrent_and_post_error_calls(
    tmp_path, monkeypatch
):
    created: list[httpx2.AsyncClient] = []
    close_counts: dict[int, int] = {}

    class _TrackedAsyncClient(httpx2.AsyncClient):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            created.append(self)
            close_counts[id(self)] = 0

        async def aclose(self) -> None:
            close_counts[id(self)] += 1
            await super().aclose()

        async def __aexit__(self, exc_type=None, exc_value=None, traceback=None) -> None:
            close_counts[id(self)] += 1
            await super().__aexit__(exc_type, exc_value, traceback)

    seen_clients: list[httpx2.AsyncClient] = []

    class _ToggleProvider(FakeChatProvider):
        async def complete(self, request, *, deadline: float):
            if "fail-now" in request.user:
                self.error = "HTTP 500: boom"
            else:
                self.error = None
            return await super().complete(request, deadline=deadline)

    provider = _ToggleProvider("p", text="ok")

    def spy_build(descriptor, client):
        del descriptor
        seen_clients.append(client)
        return provider

    monkeypatch.setattr(mcp_server.httpx2, "AsyncClient", _TrackedAsyncClient)
    monkeypatch.setattr("orchestrator.panel.build_provider", spy_build)
    _write_config(
        tmp_path,
        monkeypatch,
        [{"id": "p", "base_url": "http://127.0.0.1:9/v1", "model": "m", "roles": ["panel"]}],
    )

    async with Client(mcp) as client:
        r1 = await client.call_tool("imladris", {"prompt": "first"})
        r2 = await client.call_tool("imladris", {"prompt": "fail-now"})
        r3 = await client.call_tool("imladris", {"prompt": "after-failure"})
        r4, r5 = await asyncio.gather(
            client.call_tool("imladris", {"prompt": "concurrent-1"}),
            client.call_tool("imladris", {"prompt": "concurrent-2"}),
        )
        assert len(created) == 1
        assert close_counts[id(created[0])] == 0
        assert created[0].is_closed is False

    assert r1.data["meta"]["ok"] == 1
    assert r2.data["meta"]["ok"] == 0
    assert r3.data["meta"]["ok"] == 1
    assert r4.data["meta"]["ok"] == 1
    assert r5.data["meta"]["ok"] == 1
    assert len(seen_clients) == 5
    assert all(client is created[0] for client in seen_clients)
    assert close_counts[id(created[0])] == 1
    assert created[0].is_closed is True


def test_lifespan_client_isolated_across_separate_event_loops(tmp_path, monkeypatch):
    seen_clients: list[httpx2.AsyncClient] = []
    provider = FakeChatProvider("p", text="ok")

    def spy_build(descriptor, client):
        del descriptor
        seen_clients.append(client)
        return provider

    monkeypatch.setattr("orchestrator.panel.build_provider", spy_build)
    _write_config(
        tmp_path,
        monkeypatch,
        [{"id": "p", "base_url": "http://127.0.0.1:9/v1", "model": "m", "roles": ["panel"]}],
    )

    async def invoke_once() -> dict:
        async with Client(mcp) as client:
            res = await client.call_tool("imladris", {"prompt": "ping"})
            return res.data

    first = asyncio.run(invoke_once())
    assert first["meta"]["ok"] == 1
    assert len(seen_clients) == 1
    assert seen_clients[0].is_closed is True

    second = asyncio.run(invoke_once())
    assert second["meta"]["ok"] == 1
    assert len(seen_clients) == 2
    assert seen_clients[1] is not seen_clients[0]
    assert seen_clients[1].is_closed is True


@pytest.mark.asyncio
async def test_lifespan_client_reuses_tcp_connection_against_loopback_server(tmp_path, monkeypatch):
    connections = 0
    requests = 0

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        nonlocal connections, requests
        connections += 1
        try:
            while True:
                request_line = await reader.readline()
                if not request_line:
                    break
                content_length = 0
                while True:
                    header = await reader.readline()
                    if not header or header == b"\r\n":
                        break
                    name, _, value = header.decode("latin-1").partition(":")
                    if name.lower() == "content-length":
                        content_length = int(value.strip())
                if content_length:
                    await reader.readexactly(content_length)
                requests += 1
                body = json.dumps(
                    {
                        "id": f"resp-{requests}",
                        "object": "chat.completion",
                        "created": 1,
                        "model": "m",
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": f"reply-{requests}"},
                                "finish_reason": "stop",
                            }
                        ],
                        "usage": {"prompt_tokens": 4, "completion_tokens": 2, "total_tokens": 6},
                    }
                ).encode("utf-8")
                response = (
                    b"HTTP/1.1 200 OK\r\n"
                    b"Content-Type: application/json\r\n"
                    b"Connection: keep-alive\r\n"
                    + f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
                    + body
                )
                writer.write(response)
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        _write_config(
            tmp_path,
            monkeypatch,
            [
                {
                    "id": "local",
                    "base_url": f"http://127.0.0.1:{port}/v1",
                    "model": "m",
                    "roles": ["panel"],
                    "max_retries": 0,
                }
            ],
        )
        async with Client(mcp) as client:
            for idx in range(3):
                result = await client.call_tool("imladris", {"prompt": f"q-{idx}"})
                assert result.data["meta"]["ok"] == 1
    finally:
        server.close()
        await server.wait_closed()

    assert requests == 3
    assert connections == 1


@pytest.mark.asyncio
async def test_mcp_clear_sessions_waits_for_active_session_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    turn_started = asyncio.Event()
    allow_finish = asyncio.Event()

    async def hold_turn() -> None:
        async with sessions.session_lock("mcp-thread", root=tmp_path):
            turn_started.set()
            await allow_finish.wait()
            sessions.write_session({"thread_id": "mcp-thread", "turns": []}, root=tmp_path)

    async with Client(mcp) as client:
        turn_task = asyncio.create_task(hold_turn())
        await turn_started.wait()
        clear_task = asyncio.create_task(
            client.call_tool("imladris_clear_sessions", {"thread_id": "mcp-thread"})
        )
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not clear_task.done()

        allow_finish.set()
        await turn_task
        result = await clear_task

    assert result.data == {"cleared": 1}
    assert not sessions.session_path("mcp-thread", root=tmp_path).exists()


@pytest.mark.asyncio
async def test_imladris_direct_call_outside_lifespan_uses_scoped_client(tmp_path, monkeypatch):
    seen_clients: list[httpx2.AsyncClient] = []
    provider = FakeChatProvider("p", text="direct")

    def spy_build(descriptor, client):
        del descriptor
        seen_clients.append(client)
        return provider

    monkeypatch.setattr("orchestrator.panel.build_provider", spy_build)
    _write_config(
        tmp_path,
        monkeypatch,
        [{"id": "p", "base_url": "http://127.0.0.1:9/v1", "model": "m", "roles": ["panel"]}],
    )

    result = await mcp_server.imladris(prompt="direct call")

    assert result["meta"]["ok"] == 1
    assert len(seen_clients) == 1
    assert seen_clients[0].is_closed is True


@pytest.mark.asyncio
async def test_shared_lifespan_client_does_not_leak_cookies_across_deliberations(
    tmp_path, monkeypatch
):
    seen_cookies: list[tuple[int, str | None]] = []

    async def start_cookie_server():
        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
            port = writer.get_extra_info("sockname")[1]
            try:
                head = await reader.readuntil(b"\r\n\r\n")
                cookie = None
                content_len = 0
                for line in head.decode("utf-8", "replace").split("\r\n"):
                    lower = line.lower()
                    if lower.startswith("cookie:"):
                        cookie = line.split(":", 1)[1].strip()
                    elif lower.startswith("content-length:"):
                        content_len = int(line.split(":", 1)[1].strip())
                if content_len:
                    await reader.readexactly(content_len)
                seen_cookies.append((port, cookie))
                body = json.dumps(
                    {
                        "id": "cmpl-cookie",
                        "model": "m",
                        "choices": [
                            {
                                "index": 0,
                                "message": {"role": "assistant", "content": "ok"},
                                "finish_reason": "stop",
                            }
                        ],
                    }
                ).encode("utf-8")
                response = (
                    b"HTTP/1.1 200 OK\r\n"
                    b"Content-Type: application/json\r\n"
                    b"Set-Cookie: routing=first; Path=/\r\n"
                    + f"Content-Length: {len(body)}\r\n".encode("ascii")
                    + b"Connection: close\r\n\r\n"
                    + body
                )
                writer.write(response)
                await writer.drain()
            except (asyncio.IncompleteReadError, ConnectionResetError):
                pass
            finally:
                writer.close()
                await writer.wait_closed()

        return await asyncio.start_server(handle, "127.0.0.1", 0)

    s1 = await start_cookie_server()
    s2 = await start_cookie_server()
    p1 = s1.sockets[0].getsockname()[1]
    p2 = s2.sockets[0].getsockname()[1]
    try:
        _write_config(
            tmp_path,
            monkeypatch,
            [
                {
                    "id": "p1",
                    "base_url": f"http://127.0.0.1:{p1}/v1",
                    "model": "m",
                    "roles": ["panel"],
                    "max_retries": 0,
                },
                {
                    "id": "p2",
                    "base_url": f"http://127.0.0.1:{p2}/v1",
                    "model": "m",
                    "roles": ["panel"],
                    "max_retries": 0,
                },
            ],
        )
        async with Client(mcp) as client:
            r1 = await client.call_tool("imladris", {"prompt": "one", "panel": ["p1"]})
            r2 = await client.call_tool("imladris", {"prompt": "two", "panel": ["p2"]})
        assert r1.data["meta"]["ok"] == 1
        assert r2.data["meta"]["ok"] == 1
        assert seen_cookies == [(p1, None), (p2, None)]
    finally:
        s1.close()
        s2.close()
        await s1.wait_closed()
        await s2.wait_closed()


@pytest.mark.asyncio
async def test_lifespan_local_only_uses_direct_no_proxy_client(tmp_path, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.example:8080")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    seen_clients: list[httpx2.AsyncClient] = []

    def spy_build(descriptor, client):
        seen_clients.append(client)
        return FakeChatProvider(descriptor.id, text="ok")

    monkeypatch.setattr("orchestrator.panel.build_provider", spy_build)
    _write_config(
        tmp_path,
        monkeypatch,
        [
            {
                "id": "lan",
                "base_url": "http://192.168.10.11:8000/v1",
                "model": "m",
                "roles": ["panel"],
            }
        ],
        presets={"local-only": {"panel": ["lan"]}},
    )
    async with Client(mcp) as client:
        res = await client.call_tool("imladris", {"prompt": "private", "preset": "local-only"})
    assert res.data["meta"]["ok"] == 1
    assert len(seen_clients) == 1
    assert seen_clients[0].trust_env is False


@pytest.mark.asyncio
async def test_malformed_yaml_and_oserror_return_redacted_envelopes(tmp_path, monkeypatch):
    secret = "sk-YAML-SECRET-999"
    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text(f"k: [{secret}\n", encoding="utf-8")
    monkeypatch.setenv("IMLADRIS_CONFIG", str(bad_yaml))

    with capture_logs() as yaml_logs:
        async with Client(mcp) as client:
            status_res = await client.call_tool("imladris_status", {})
            delib_res = await client.call_tool("imladris", {"prompt": "yaml check"})

    assert status_res.data == {"ok": False, "error": "failed to load Imladris configuration"}
    assert delib_res.data["meta"]["failure"] == "unexpected_error"
    assert delib_res.data["meta"]["error"] == "failed to load Imladris configuration"
    assert delib_res.data["meta"]["contract_version"] == "1"
    assert isinstance(delib_res.data["text"], str) and delib_res.data["text"]
    for blob in (
        json.dumps(status_res.data),
        json.dumps(delib_res.data),
        json.dumps(yaml_logs, default=str),
    ):
        assert secret not in blob

    dir_marker = "imladris-secret-dir-marker-777"
    cfg_dir = tmp_path / dir_marker
    cfg_dir.mkdir()
    monkeypatch.setenv("IMLADRIS_CONFIG", str(cfg_dir))

    with capture_logs() as os_logs:
        async with Client(mcp) as client:
            dir_status = await client.call_tool("imladris_status", {})
            dir_delib = await client.call_tool("imladris", {"prompt": "dir check"})

    assert dir_status.data == {"ok": False, "error": "failed to load Imladris configuration"}
    assert dir_delib.data["meta"]["failure"] == "unexpected_error"
    assert dir_delib.data["meta"]["error"] == "failed to load Imladris configuration"
    assert isinstance(dir_delib.data["text"], str) and dir_delib.data["text"]
    for value in (
        dir_status.data["error"],
        dir_delib.data["meta"]["error"],
        dir_delib.data["text"],
    ):
        assert str(cfg_dir) not in value
        assert dir_marker not in value
    for blob in (
        json.dumps(dir_status.data),
        json.dumps(dir_delib.data),
        json.dumps(os_logs, default=str),
    ):
        assert dir_marker not in blob
