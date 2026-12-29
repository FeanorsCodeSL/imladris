from __future__ import annotations

import json
import os
from pathlib import Path

import httpx2

from orchestrator.model_catalog import (
    ModelMetadata,
    cache_status,
    fetch_live_model_metadata,
    fetch_modelsdev_catalog,
    load_seed_catalog,
    merge_catalogs,
    models_for_provider,
    normalize_model_id,
    npm_catalog_allowed,
    read_cache,
    refresh_cache_if_stale,
    resolve_model_metadata,
    write_cache,
)


def test_normalize_model_id_and_npm_allowlist():
    assert normalize_model_id("  GPT-4O  Mini ") == "gpt-4o mini"
    assert normalize_model_id("qwen2.5-coder-2025-01-01") == "qwen2-5-coder"
    assert normalize_model_id("qwen2_5.coder") == "qwen2-5-coder"
    assert npm_catalog_allowed("@ai-sdk/openai-compatible") is True
    assert npm_catalog_allowed("@ai-sdk/deepseek") is True
    assert npm_catalog_allowed("@ai-sdk/fireworks") is True
    assert npm_catalog_allowed("@ai-sdk/anthropic") is False
    assert npm_catalog_allowed("left-pad") is False


def test_cache_round_trip_and_override_precedence(tmp_path):
    cache = tmp_path / "models.json"
    cached = [ModelMetadata("custom", "model-a", context_window=1000, source="cache")]
    override = [ModelMetadata("custom", "model-a", context_window=2000, source="override")]

    write_cache(cached, cache)
    assert read_cache(cache)[0].context_window == 1000
    merged = merge_catalogs(read_cache(cache), override)
    assert merged[0].context_window == 2000


def test_cache_status_uses_cache_timestamp_and_marks_stale(tmp_path):
    cache = tmp_path / "models.json"
    write_cache([ModelMetadata("custom", "fresh", context_window=1000, source="cache")], cache)

    fresh = cache_status(cache, max_age_seconds=10, now=cache_status(cache).updated_at)
    assert fresh.exists is True
    assert fresh.stale is False

    old = cache_status(cache, max_age_seconds=10, now=(fresh.updated_at or 0) + 11)
    assert old.stale is True


def test_seed_resolve_and_provider_filter(tmp_path):
    models = models_for_provider("openai", cache_path=tmp_path / "missing.json")
    assert any(model.id == "gpt-4o-mini" for model in models)
    resolved = resolve_model_metadata(
        "openai",
        "GPT-4O-MINI",
        cache_path=tmp_path / "missing.json",
    )
    assert resolved is not None
    assert resolved.context_window == 128000


def test_refresh_cache_if_stale_skips_network_for_fresh_cache(tmp_path):
    cache = tmp_path / "models.json"
    cached = [ModelMetadata("custom", "cached", context_window=1000, source="cache")]
    write_cache(cached, cache)

    def fail_on_call(request: httpx2.Request) -> httpx2.Response:
        raise AssertionError(f"unexpected network request to {request.url}")

    result = refresh_cache_if_stale(
        cache_path=cache,
        url="https://unused.test/api.json",
        now=cache_status(cache).updated_at,
        transport=httpx2.MockTransport(fail_on_call),
    )

    assert result.refreshed is False
    assert result.error is None
    assert result.models == cached


def test_refresh_cache_if_stale_refreshes_old_cache(tmp_path):
    cache = tmp_path / "models.json"
    write_cache([ModelMetadata("openai", "old", context_window=1000, source="cache")], cache)
    updated_at = cache_status(cache).updated_at or 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "https://models.test/api.json"
        return httpx2.Response(
            200,
            json={
                "openai": {
                    "id": "openai",
                    "npm": "@ai-sdk/openai",
                    "models": {
                        "gpt-4o": {
                            "id": "gpt-4o",
                            "name": "GPT-4o",
                            "limit": {"context": 128000},
                        }
                    },
                }
            },
        )

    result = refresh_cache_if_stale(
        cache_path=cache,
        url="https://models.test/api.json",
        max_age_seconds=10,
        now=updated_at + 11,
        transport=httpx2.MockTransport(handler),
    )

    assert result.refreshed is True
    assert resolve_model_metadata("openai", "gpt-4o", cache_path=cache).context_window == 128000


def test_refresh_cache_if_stale_falls_back_to_cache_on_fetch_failure(tmp_path):
    cache = tmp_path / "models.json"
    cached = [ModelMetadata("custom", "cached", context_window=1000, source="cache")]
    write_cache(cached, cache)
    updated_at = cache_status(cache).updated_at or 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "https://models.test/api.json"
        return httpx2.Response(500)

    result = refresh_cache_if_stale(
        cache_path=cache,
        url="https://models.test/api.json",
        max_age_seconds=10,
        now=updated_at + 11,
        transport=httpx2.MockTransport(handler),
    )

    assert result.refreshed is False
    assert result.error == "models.dev fetch failed"
    assert result.models == cached


def test_fetch_live_model_metadata_parses_context_window():
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "https://api.example.test/v1/models"
        return httpx2.Response(
            200,
            json={
                "data": [
                    {"id": "model-a", "context_window": 4096},
                    {"id": "model-b", "context_length": "8192"},
                    {"id": "model-c", "metadata": {"context_length": 16384}},
                    {"id": "model-d", "limits": {"max_context_length": 32768}},
                ]
            },
        )

    models = fetch_live_model_metadata(
        "https://api.example.test/v1",
        provider_key="custom",
        token="secret",
        transport=httpx2.MockTransport(handler),
    )
    assert models is not None
    assert [model.context_window for model in models] == [4096, 8192, 16384, 32768]


def test_fetch_live_model_metadata_returns_none_on_failure():
    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500, text="boom")

    assert (
        fetch_live_model_metadata(
            "https://api.example.test/v1",
            provider_key="custom",
            transport=httpx2.MockTransport(handler),
        )
        is None
    )


def test_fetch_modelsdev_catalog_filters_to_openai_compatible_npm_packages():
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "https://models.test/api.json"
        return httpx2.Response(
            200,
            json={
                "openai": {
                    "id": "openai",
                    "npm": "@ai-sdk/openai",
                    "models": {
                        "gpt-4o": {
                            "id": "gpt-4o",
                            "name": "GPT-4o",
                            "limit": {"context": 128000, "output": 16384},
                        }
                    },
                },
                "deepseek": {
                    "id": "deepseek",
                    "npm": "@ai-sdk/deepseek",
                    "models": {
                        "deepseek-reasoner": {
                            "id": "deepseek-reasoner",
                            "name": "DeepSeek Reasoner",
                            "limit": {"context": 128000},
                        }
                    },
                },
                "fireworks": {
                    "id": "fireworks",
                    "npm": "@ai-sdk/fireworks",
                    "models": {
                        "accounts/fireworks/models/deepseek-v3": {
                            "id": "accounts/fireworks/models/deepseek-v3",
                            "name": "DeepSeek V3",
                            "limit": {"context": 131072},
                        }
                    },
                },
                "anthropic": {
                    "id": "anthropic",
                    "npm": "@ai-sdk/anthropic",
                    "models": {
                        "claude": {
                            "id": "claude",
                            "name": "Claude",
                            "limit": {"context": 200000},
                        }
                    },
                },
            },
        )

    models = fetch_modelsdev_catalog(
        url="https://models.test/api.json",
        transport=httpx2.MockTransport(handler),
    )

    assert models == [
        ModelMetadata(
            provider_key="openai",
            id="gpt-4o",
            display_name="GPT-4o",
            context_window=128000,
            source="modelsdev",
        ),
        ModelMetadata(
            provider_key="deepseek",
            id="deepseek-reasoner",
            display_name="DeepSeek Reasoner",
            context_window=128000,
            source="modelsdev",
        ),
        ModelMetadata(
            provider_key="fireworks",
            id="accounts/fireworks/models/deepseek-v3",
            display_name="DeepSeek V3",
            context_window=131072,
            source="modelsdev",
        ),
    ]


def test_repeated_lookups_read_disk_cache_once(tmp_path, monkeypatch):
    cache = tmp_path / "models.json"
    missing_cache = tmp_path / "missing.json"
    write_cache(
        [
            ModelMetadata("custom", "model-a", context_window=65536, source="cache"),
            ModelMetadata("openai", "gpt-4o", context_window=256000, source="cache"),
        ],
        cache,
    )

    assert load_seed_catalog()
    assert resolve_model_metadata("openai", "gpt-5", cache_path=missing_cache).context_window == (
        400000
    )

    reads = 0
    original_read_text = Path.read_text
    resolved_cache = cache.resolve()

    def counting_read_text(self: Path, *args, **kwargs) -> str:
        nonlocal reads
        if self.resolve() == resolved_cache:
            reads += 1
        return original_read_text(self, *args, **kwargs)

    json_loads_calls = 0
    original_json_loads = json.loads

    def counting_json_loads(*args, **kwargs):
        nonlocal json_loads_calls
        json_loads_calls += 1
        return original_json_loads(*args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting_read_text)
    monkeypatch.setattr(json, "loads", counting_json_loads)

    assert load_seed_catalog()
    assert resolve_model_metadata("openai", "gpt-5", cache_path=missing_cache).context_window == (
        400000
    )
    assert models_for_provider("openai", cache_path=missing_cache)
    assert json_loads_calls == 0

    assert resolve_model_metadata("custom", "model-a", cache_path=cache).context_window == 65536
    assert resolve_model_metadata("openai", "gpt-4o", cache_path=cache).context_window == 256000
    assert resolve_model_metadata("openai", "gpt-5", cache_path=cache).context_window == 400000
    assert resolve_model_metadata("custom", "missing", cache_path=cache) is None
    assert [m.id for m in models_for_provider("custom", cache_path=cache)] == ["model-a"]
    assert [m.id for m in read_cache(cache)] == ["model-a", "gpt-4o"]
    assert reads == 1
    assert json_loads_calls == 1


def test_rewriting_or_deleting_cache_invalidates_immediately(tmp_path):
    cache = tmp_path / "models.json"
    write_cache(
        [ModelMetadata("openai", "gpt-4o", context_window=200000, source="cache")],
        cache,
    )
    assert resolve_model_metadata("openai", "gpt-4o", cache_path=cache).context_window == 200000

    write_cache(
        [ModelMetadata("openai", "gpt-4o", context_window=300000, source="cache")],
        cache,
    )
    assert resolve_model_metadata("openai", "gpt-4o", cache_path=cache).context_window == 300000

    external_payload = {
        "updated_at": 1000.0,
        "models": [
            {
                "provider_key": "openai",
                "id": "gpt-4o",
                "context_window": 400000,
                "source": "cache",
            },
            {
                "provider_key": "custom",
                "id": "external-model",
                "context_window": 98304,
                "source": "cache",
            },
        ],
    }
    cache.write_text(json.dumps(external_payload), encoding="utf-8")
    assert resolve_model_metadata("openai", "gpt-4o", cache_path=cache).context_window == 400000
    assert (
        resolve_model_metadata("custom", "external-model", cache_path=cache).context_window == 98304
    )

    stat_before = cache.stat()
    same_size_payload = dict(external_payload)
    same_size_payload["models"] = [
        {
            "provider_key": "openai",
            "id": "gpt-4o",
            "context_window": 500000,
            "source": "cache",
        },
        {
            "provider_key": "custom",
            "id": "external-model",
            "context_window": 98304,
            "source": "cache",
        },
    ]
    same_size_text = json.dumps(same_size_payload)
    assert len(same_size_text.encode("utf-8")) == stat_before.st_size
    cache.write_text(same_size_text, encoding="utf-8")
    os.utime(cache, ns=(stat_before.st_atime_ns, stat_before.st_mtime_ns + 1_000_000_000))
    assert resolve_model_metadata("openai", "gpt-4o", cache_path=cache).context_window == 500000

    cache.write_text("{corrupt json", encoding="utf-8")
    assert resolve_model_metadata("openai", "gpt-4o", cache_path=cache).context_window == 128000
    assert read_cache(cache) == []

    cache.unlink()
    assert resolve_model_metadata("openai", "gpt-4o", cache_path=cache).context_window == 128000
    assert resolve_model_metadata("custom", "external-model", cache_path=cache) is None
    assert models_for_provider("custom", cache_path=cache) == []
    assert read_cache(cache) == []

    write_cache(
        [ModelMetadata("custom", "recreated", context_window=49152, source="cache")],
        cache,
    )
    assert resolve_model_metadata("custom", "recreated", cache_path=cache).context_window == 49152


def test_alternating_overrides_stay_isolated_and_match_merge_precedence(tmp_path, monkeypatch):
    cache = tmp_path / "models.json"
    write_cache(
        [
            ModelMetadata("openai", "gpt-4o", context_window=256000, source="cache"),
            ModelMetadata("custom", "alpha", context_window=1000, source="cache"),
        ],
        cache,
    )

    reads = 0
    original_read_text = Path.read_text
    resolved_cache = cache.resolve()

    def counting_read_text(self: Path, *args, **kwargs) -> str:
        nonlocal reads
        if self.resolve() == resolved_cache:
            reads += 1
        return original_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting_read_text)

    overrides_a = [
        ModelMetadata("openai", "gpt-4o", context_window=4096, source="override"),
        ModelMetadata("openai", "GPT-4O", context_window=8192, source="override"),
        ModelMetadata("custom", "beta", context_window=32768, source="override"),
        ModelMetadata("override-only", "gamma", context_window=7777, source="override"),
    ]
    overrides_b = [
        ModelMetadata("openai", "gpt-4o", context_window=16384, source="override"),
    ]

    assert (
        resolve_model_metadata(
            "openai", "gpt-4o", cache_path=cache, overrides=overrides_a
        ).context_window
        == 8192
    )
    assert (
        resolve_model_metadata(
            "override-only", "gamma", cache_path=cache, overrides=overrides_a
        ).context_window
        == 7777
    )
    expected_openai_a = [
        m
        for m in merge_catalogs(load_seed_catalog(), read_cache(cache), overrides_a)
        if m.provider_key == "openai"
    ]
    assert models_for_provider("openai", cache_path=cache, overrides=overrides_a) == (
        expected_openai_a
    )
    assert [
        m.id for m in models_for_provider("custom", cache_path=cache, overrides=overrides_a)
    ] == ["alpha", "beta"]
    assert [
        m.id for m in models_for_provider("override-only", cache_path=cache, overrides=overrides_a)
    ] == ["gamma"]

    assert (
        resolve_model_metadata(
            "openai", "gpt-4o", cache_path=cache, overrides=overrides_b
        ).context_window
        == 16384
    )
    assert resolve_model_metadata("custom", "beta", cache_path=cache, overrides=overrides_b) is None
    assert (
        resolve_model_metadata("override-only", "gamma", cache_path=cache, overrides=overrides_b)
        is None
    )

    assert resolve_model_metadata("openai", "gpt-4o", cache_path=cache).context_window == 256000
    assert resolve_model_metadata("custom", "beta", cache_path=cache) is None
    assert resolve_model_metadata("override-only", "gamma", cache_path=cache) is None
    assert [m.id for m in models_for_provider("custom", cache_path=cache)] == ["alpha"]
    assert models_for_provider("override-only", cache_path=cache) == []
    assert reads == 1


def test_mutating_returned_lists_cannot_corrupt_cached_catalog(tmp_path):
    cache = tmp_path / "models.json"
    write_cache([ModelMetadata("custom", "alpha", context_window=4096, source="cache")], cache)

    seed = load_seed_catalog()
    seed_count = len(seed)
    seed.clear()
    seed.append(ModelMetadata("poison", "bad", context_window=1, source="seed"))
    fresh_seed = load_seed_catalog()
    assert len(fresh_seed) == seed_count
    assert all(model.provider_key != "poison" for model in fresh_seed)

    cached = read_cache(cache)
    cached.clear()
    assert [m.id for m in read_cache(cache)] == ["alpha"]

    provider_models = models_for_provider("openai", cache_path=cache)
    provider_count = len(provider_models)
    provider_models.clear()
    assert len(models_for_provider("openai", cache_path=cache)) == provider_count
    assert resolve_model_metadata("openai", "gpt-5", cache_path=cache).context_window == 400000


def test_refreshed_seed_covers_featured_providers_and_current_models(tmp_path):
    missing_cache = tmp_path / "missing.json"
    featured_providers = (
        "openai",
        "openrouter",
        "deepseek",
        "minimax",
        "groq",
        "together",
        "fireworks",
        "mistral",
        "vllm",
        "ollama",
        "lmstudio",
    )
    for provider_key in featured_providers:
        assert models_for_provider(provider_key, cache_path=missing_cache)

    seed = load_seed_catalog()
    keys = [(m.provider_key, normalize_model_id(m.id)) for m in seed]
    assert len(keys) == len(set(keys))
    assert all(m.context_window and m.context_window > 0 for m in seed)

    expected = [
        ("openai", "gpt-5", 400000),
        ("openai", "gpt-5-mini", 400000),
        ("openai", "o3", 200000),
        ("openai", "o4-mini", 200000),
        ("openai", "gpt-4o", 128000),
        ("openai", "gpt-4o-mini", 128000),
        ("openrouter", "openai/gpt-5", 400000),
        ("openrouter", "anthropic/claude-sonnet-4", 200000),
        ("openrouter", "google/gemini-2.5-pro", 1048576),
        ("deepseek", "deepseek-chat", 128000),
        ("deepseek", "deepseek-reasoner", 128000),
        ("minimax", "MiniMax-M2.5", 204800),
        ("groq", "llama-3.3-70b-versatile", 128000),
        ("together", "meta-llama/Llama-3.3-70B-Instruct-Turbo", 131072),
        ("fireworks", "accounts/fireworks/models/llama-v3p3-70b-instruct", 131072),
        ("mistral", "mistral-large-latest", 128000),
        ("vllm", "local", 32768),
        ("ollama", "local", 32768),
        ("lmstudio", "local", 32768),
    ]
    for provider_key, model_id, context_window in expected:
        resolved = resolve_model_metadata(provider_key, model_id, cache_path=missing_cache)
        assert resolved is not None
        assert resolved.context_window == context_window


def test_catalog_default_paths_honor_home_env_when_userprofile_differs(tmp_path, monkeypatch):
    home_dir = tmp_path / "custom-home"
    profile_dir = tmp_path / "user-profile"
    home_dir.mkdir()
    profile_dir.mkdir()
    monkeypatch.setenv("HOME", str(home_dir))
    monkeypatch.setenv("USERPROFILE", str(profile_dir))

    written = write_cache([ModelMetadata("custom", "home-model", context_window=4096)])
    assert written == home_dir / ".imladris/model-catalog-cache.json"
    assert cache_status().path == str(home_dir / ".imladris/model-catalog-cache.json")
    assert resolve_model_metadata("custom", "home-model").context_window == 4096


def test_fetch_live_model_metadata_ignores_bool_and_non_finite_and_preserves_provider_key():
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == "https://api.example.test/v1/models"
        body = (
            '{"data": ['
            '{"id": "bool-model", "provider_key": "spoofed", "context_window": true},'
            '{"id": "inf-model", "provider_key": "spoofed", "context_window": Infinity},'
            '{"id": "ok-model", "provider_key": "spoofed", "context_window": 32768}'
            "]}"
        )
        return httpx2.Response(
            200,
            content=body.encode("utf-8"),
            headers={"content-type": "application/json"},
        )

    models = fetch_live_model_metadata(
        "https://api.example.test/v1",
        provider_key="custom",
        transport=httpx2.MockTransport(handler),
    )

    assert models == [
        ModelMetadata("custom", "bool-model", context_window=None, source="live"),
        ModelMetadata("custom", "inf-model", context_window=None, source="live"),
        ModelMetadata("custom", "ok-model", context_window=32768, source="live"),
    ]


def test_fetch_modelsdev_catalog_handles_non_finite_and_unexpected_parse_errors(monkeypatch):
    def non_finite_handler(request: httpx2.Request) -> httpx2.Response:
        body = (
            '{"openai": {"id": "openai", "npm": "@ai-sdk/openai", "models": {'
            '"bad-ctx": {"id": "bad-ctx", "name": "Bad", "limit": {"context": Infinity}},'
            '"bool-ctx": {"id": "bool-ctx", "name": "Bool", "limit": {"context": true}}'
            "}}}"
        )
        return httpx2.Response(
            200,
            content=body.encode("utf-8"),
            headers={"content-type": "application/json"},
        )

    models = fetch_modelsdev_catalog(
        url="https://models.test/api.json",
        transport=httpx2.MockTransport(non_finite_handler),
    )
    assert models == [
        ModelMetadata(
            "openai", "bad-ctx", display_name="Bad", context_window=None, source="modelsdev"
        ),
        ModelMetadata(
            "openai", "bool-ctx", display_name="Bool", context_window=None, source="modelsdev"
        ),
    ]

    def exploding_metadata(*args, **kwargs):
        raise RuntimeError("boom during parse")

    monkeypatch.setattr("orchestrator.model_catalog._metadata_from_dict", exploding_metadata)
    assert (
        fetch_modelsdev_catalog(
            url="https://models.test/api.json",
            transport=httpx2.MockTransport(non_finite_handler),
        )
        is None
    )
    assert (
        fetch_live_model_metadata(
            "https://api.example.test/v1",
            provider_key="custom",
            transport=httpx2.MockTransport(
                lambda request: httpx2.Response(200, json={"data": [{"id": "m"}]})
            ),
        )
        is None
    )


def test_write_cache_is_atomic_and_cleans_temp_file_on_replace_failure(tmp_path, monkeypatch):
    cache = tmp_path / "models.json"
    write_cache([ModelMetadata("custom", "original", context_window=4096, source="cache")], cache)
    original_text = cache.read_text(encoding="utf-8")

    def failing_replace(src, dst):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(os, "replace", failing_replace)
    try:
        write_cache(
            [ModelMetadata("custom", "updated", context_window=8192, source="cache")], cache
        )
    except OSError as exc:
        assert "simulated replace failure" in str(exc)
    else:
        raise AssertionError("expected OSError from failing os.replace")

    assert cache.read_text(encoding="utf-8") == original_text
    assert [p.name for p in tmp_path.iterdir()] == ["models.json"]
