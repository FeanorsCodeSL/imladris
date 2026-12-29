from __future__ import annotations

from pathlib import Path

from orchestrator.budget import (
    classify_budget,
    estimate_provider_budget,
    estimate_text_tokens,
    resolve_provider_context_window,
)
from orchestrator.model_catalog import ModelMetadata, write_cache
from orchestrator.settings import ProviderDescriptor


def test_estimate_text_tokens_is_advisory_and_nonzero():
    assert estimate_text_tokens("") == 0
    assert estimate_text_tokens("abcd") == 1
    assert estimate_text_tokens("abcde") == 2


def test_budget_thresholds():
    assert classify_budget(10, None) == ("unknown", None)
    assert classify_budget(10, 0) == ("unknown", None)
    assert classify_budget(10, -100) == ("unknown", None)
    assert classify_budget(10, True) == ("unknown", None)
    assert classify_budget(10, 100)[0] == "green"
    assert classify_budget(80, 100)[0] == "amber"
    assert classify_budget(95, 100)[0] == "red"


def test_provider_budget_uses_context_window_override():
    provider = ProviderDescriptor(
        id="p",
        base_url="https://api.example.test/v1",
        model="m",
        context_window=20,
    )
    budget = estimate_provider_budget(
        provider,
        prompt="x" * 40,
        context=None,
        expected_output_tokens=8,
    )
    assert budget.context_window == 20
    assert budget.state == "red"


def test_resolve_provider_context_window_precedence_and_refreshed_seed(tmp_path):
    missing_cache = tmp_path / "missing.json"

    explicit = ProviderDescriptor(
        id="explicit",
        base_url="https://api.openai.com/v1",
        model="gpt-5",
        context_window=32000,
        resolved_context_window=64000,
    )
    assert resolve_provider_context_window(explicit, cache_path=missing_cache) == 32000

    resolved_only = ProviderDescriptor(
        id="resolved",
        base_url="https://api.openai.com/v1",
        model="gpt-5",
        resolved_context_window=64000,
    )
    assert resolve_provider_context_window(resolved_only, cache_path=missing_cache) == 64000

    openai_seed = ProviderDescriptor(
        id="openai-gpt5",
        base_url="https://api.openai.com/v1",
        model="gpt-5",
    )
    assert resolve_provider_context_window(openai_seed, cache_path=missing_cache) == 400000

    deepseek_seed = ProviderDescriptor(
        id="deepseek",
        catalog_key="deepseek",
        base_url="https://api.deepseek.com/v1",
        model="deepseek-reasoner",
    )
    assert resolve_provider_context_window(deepseek_seed, cache_path=missing_cache) == 128000

    openrouter_seed = ProviderDescriptor(
        id="or-gemini",
        kind="openrouter",
        base_url="https://openrouter.ai/api/v1",
        model="google/gemini-2.5-pro",
    )
    assert resolve_provider_context_window(openrouter_seed, cache_path=missing_cache) == 1048576

    unknown = ProviderDescriptor(
        id="unknown",
        catalog_key="custom",
        base_url="https://api.example.test/v1",
        model="unlisted-model",
    )
    assert resolve_provider_context_window(unknown, cache_path=missing_cache) is None
    unknown_budget = estimate_provider_budget(
        unknown,
        prompt="hello",
        context=None,
        cache_path=missing_cache,
    )
    assert unknown_budget.context_window is None
    assert unknown_budget.state == "unknown"
    assert unknown_budget.ratio is None


def test_resolve_provider_context_window_uses_cached_catalog_index(tmp_path, monkeypatch):
    cache = tmp_path / "models.json"
    write_cache(
        [ModelMetadata("deepseek", "deepseek-chat", context_window=262144, source="cache")],
        cache,
    )
    provider = ProviderDescriptor(
        id="deepseek",
        catalog_key="deepseek",
        base_url="https://api.deepseek.com/v1",
        model="deepseek-chat",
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

    assert resolve_provider_context_window(provider, cache_path=cache) == 262144
    budget = estimate_provider_budget(
        provider,
        prompt="hello world",
        context=None,
        cache_path=cache,
    )
    assert budget.context_window == 262144
    assert budget.state == "green"
    assert reads == 1
