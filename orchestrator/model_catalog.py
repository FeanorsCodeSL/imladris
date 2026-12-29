"""Offline-first provider/model metadata catalog.

The catalog deliberately avoids executing third-party package code. Bundled seed
data and optional JSON cache files are the only normal inputs; live ``/models``
fetching is an explicit refresh path.
"""

from __future__ import annotations

import functools
import json
import math
import os
import re
import tempfile
import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from types import MappingProxyType
from typing import Any

import httpx2

from orchestrator.settings import expand_user_path

MODELSDEV_API_URL = "https://models.dev/api.json"
OPENAI_COMPATIBLE_NPM_PACKAGES = frozenset(
    {
        "@ai-sdk/openai-compatible",
        "@ai-sdk/openai",
        "@ai-sdk/deepseek",
        "@ai-sdk/fireworks",
        "@ai-sdk/groq",
        "@ai-sdk/xai",
        "@ai-sdk/mistral",
        "@ai-sdk/cerebras",
        "@ai-sdk/deepinfra",
        "@ai-sdk/togetherai",
        "@ai-sdk/perplexity",
        "@openrouter/ai-sdk-provider",
    }
)
DEFAULT_CACHE_PATH = "~/.imladris/model-catalog-cache.json"
CACHE_MAX_AGE_SECONDS = 7 * 24 * 60 * 60
_DATE_SUFFIX_RE = re.compile(r"-20\d{2}-\d{2}-\d{2}$")
_MAX_CACHED_PATHS = 16
CacheSignature = tuple[int, int] | None


@dataclass(frozen=True)
class ModelMetadata:
    provider_key: str
    id: str
    display_name: str | None = None
    context_window: int | None = None
    source: str = "seed"

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "provider_key": self.provider_key,
            "id": self.id,
            "source": self.source,
        }
        if self.display_name:
            data["display_name"] = self.display_name
        if self.context_window:
            data["context_window"] = self.context_window
        return data


@dataclass(frozen=True)
class CacheStatus:
    path: str
    exists: bool
    updated_at: float | None
    age_seconds: float | None
    stale: bool


@dataclass(frozen=True)
class CatalogRefreshResult:
    refreshed: bool
    models: list[ModelMetadata]
    status: CacheStatus
    error: str | None = None


def normalize_model_id(value: str) -> str:
    """Normalize a model id for comparisons, not for display."""
    normalized = " ".join(value.strip().lower().split())
    normalized = normalized.replace("_", "-").replace(".", "-")
    normalized = re.sub(r"-{2,}", "-", normalized)
    return _DATE_SUFFIX_RE.sub("", normalized)


def npm_catalog_allowed(package_name: str) -> bool:
    """Return whether an npm catalog source is allowlisted.

    Imladris never installs or executes npm packages; this gate exists so any
    future imported package data path remains explicit.
    """
    return package_name in OPENAI_COMPATIBLE_NPM_PACKAGES


def _metadata_from_dict(raw: dict[str, Any], *, source: str) -> ModelMetadata | None:
    model_id = raw.get("id")
    provider_key = raw.get("provider_key") or raw.get("provider")
    if not isinstance(model_id, str) or not model_id.strip():
        return None
    if not isinstance(provider_key, str) or not provider_key.strip():
        return None
    context = _coerce_context_window(raw)
    display = raw.get("display_name") or raw.get("name")
    return ModelMetadata(
        provider_key=provider_key.strip(),
        id=model_id.strip(),
        display_name=str(display).strip() if display else None,
        context_window=context,
        source=str(raw.get("source") or source),
    )


def _coerce_context_window(raw: dict[str, Any]) -> int | None:
    for key in (
        "context_window",
        "context_length",
        "contextLength",
        "context_size",
        "max_context_length",
        "max_context_tokens",
        "max_model_len",
    ):
        value = raw.get(key)
        if value is None or isinstance(value, bool):
            continue
        if isinstance(value, float) and not math.isfinite(value):
            continue
        try:
            parsed = int(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if parsed > 0:
            return parsed
    for nested_key in ("metadata", "limits", "top_provider"):
        nested = raw.get(nested_key)
        if isinstance(nested, dict):
            context = _coerce_context_window(nested)
            if context is not None:
                return context
    return None


@dataclass(frozen=True)
class _DiskCacheEntry:
    models: tuple[ModelMetadata, ...]
    payload_updated_at: float | None


@dataclass(frozen=True)
class _BaseCatalogIndex:
    by_provider: Mapping[str, Mapping[str, ModelMetadata]]
    sorted_by_provider: Mapping[str, tuple[ModelMetadata, ...]]


_EMPTY_DISK_ENTRY = _DiskCacheEntry(models=(), payload_updated_at=None)
_CACHE_LOCK = threading.Lock()
_DISK_CACHE: OrderedDict[Path, tuple[CacheSignature, _DiskCacheEntry]] = OrderedDict()
_BASE_INDEX_CACHE: OrderedDict[Path, tuple[CacheSignature, _BaseCatalogIndex]] = OrderedDict()


def _resolve_cache_target(path: str | Path) -> Path:
    expanded = expand_user_path(path)
    try:
        return expanded.resolve()
    except OSError:
        return expanded


def _stat_cache_target(target: Path) -> os.stat_result | None:
    try:
        return target.stat()
    except OSError:
        return None


def _evict_cache_path(target: Path) -> None:
    with _CACHE_LOCK:
        _DISK_CACHE.pop(target, None)
        _BASE_INDEX_CACHE.pop(target, None)


def _store_bounded(cache: OrderedDict[Path, Any], key: Path, value: Any) -> None:
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > _MAX_CACHED_PATHS:
        cache.popitem(last=False)


def _parse_payload_updated_at(payload: Any) -> float | None:
    if not isinstance(payload, dict):
        return None
    try:
        parsed = float(payload.get("updated_at"))
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) and parsed > 0 else None


def _parse_disk_cache_file(target: Path) -> tuple[_DiskCacheEntry, bool]:
    try:
        raw_text = target.read_text(encoding="utf-8")
    except OSError:
        return _EMPTY_DISK_ENTRY, False
    except UnicodeDecodeError:
        return _EMPTY_DISK_ENTRY, True
    try:
        payload = json.loads(raw_text)
    except ValueError:
        return _EMPTY_DISK_ENTRY, True
    models_raw = payload.get("models") if isinstance(payload, dict) else payload
    if not isinstance(models_raw, list):
        models: tuple[ModelMetadata, ...] = ()
    else:
        models = tuple(
            model
            for item in models_raw
            if isinstance(item, dict)
            for model in [_metadata_from_dict(item, source="cache")]
            if model is not None
        )
    return (
        _DiskCacheEntry(
            models=models,
            payload_updated_at=_parse_payload_updated_at(payload),
        ),
        True,
    )


def _get_disk_cache_entry(target: Path, signature: CacheSignature) -> tuple[_DiskCacheEntry, bool]:
    if signature is None:
        _evict_cache_path(target)
        return _EMPTY_DISK_ENTRY, False
    with _CACHE_LOCK:
        cached = _DISK_CACHE.get(target)
        if cached is not None and cached[0] == signature:
            _DISK_CACHE.move_to_end(target)
            return cached[1], True
    entry, cacheable = _parse_disk_cache_file(target)
    if cacheable:
        with _CACHE_LOCK:
            _store_bounded(_DISK_CACHE, target, (signature, entry))
    return entry, cacheable


@functools.lru_cache(maxsize=1)
def _load_seed_catalog_cached() -> tuple[ModelMetadata, ...]:
    resource = files("orchestrator.data").joinpath("model_catalog_seed.json")
    data = json.loads(resource.read_text(encoding="utf-8"))
    models = data.get("models") if isinstance(data, dict) else None
    if not isinstance(models, list):
        return ()
    return tuple(
        model
        for item in models
        if isinstance(item, dict)
        for model in [_metadata_from_dict(item, source="seed")]
        if model is not None
    )


def load_seed_catalog() -> list[ModelMetadata]:
    return list(_load_seed_catalog_cached())


def _build_base_catalog_index(
    seed_models: tuple[ModelMetadata, ...],
    disk_models: tuple[ModelMetadata, ...],
) -> _BaseCatalogIndex:
    by_provider_mut: dict[str, dict[str, ModelMetadata]] = {}
    for catalog in (seed_models, disk_models):
        for model in catalog:
            provider_bucket = by_provider_mut.setdefault(model.provider_key, {})
            provider_bucket[normalize_model_id(model.id)] = model

    by_provider = MappingProxyType(
        {provider_key: MappingProxyType(models) for provider_key, models in by_provider_mut.items()}
    )
    sorted_by_provider = MappingProxyType(
        {
            provider_key: tuple(models[norm_id] for norm_id in sorted(models))
            for provider_key, models in by_provider_mut.items()
        }
    )
    return _BaseCatalogIndex(
        by_provider=by_provider,
        sorted_by_provider=sorted_by_provider,
    )


@functools.lru_cache(maxsize=1)
def _seed_only_base_index() -> _BaseCatalogIndex:
    return _build_base_catalog_index(_load_seed_catalog_cached(), ())


def _get_base_catalog_index(path: str | Path = DEFAULT_CACHE_PATH) -> _BaseCatalogIndex:
    target = _resolve_cache_target(path)
    stat_result = _stat_cache_target(target)
    if stat_result is None:
        _evict_cache_path(target)
        return _seed_only_base_index()
    signature = (stat_result.st_mtime_ns, stat_result.st_size)
    with _CACHE_LOCK:
        cached = _BASE_INDEX_CACHE.get(target)
        if cached is not None and cached[0] == signature:
            _BASE_INDEX_CACHE.move_to_end(target)
            return cached[1]
    disk_entry, cacheable = _get_disk_cache_entry(target, signature)
    index = _build_base_catalog_index(_load_seed_catalog_cached(), disk_entry.models)
    if cacheable:
        with _CACHE_LOCK:
            _store_bounded(_BASE_INDEX_CACHE, target, (signature, index))
    return index


def cache_status(
    path: str | Path = DEFAULT_CACHE_PATH,
    *,
    max_age_seconds: int = CACHE_MAX_AGE_SECONDS,
    now: float | None = None,
) -> CacheStatus:
    display_target = expand_user_path(path)
    target = _resolve_cache_target(display_target)
    stat_result = _stat_cache_target(target)
    if stat_result is None:
        _evict_cache_path(target)
        return CacheStatus(
            path=str(display_target),
            exists=False,
            updated_at=None,
            age_seconds=None,
            stale=False,
        )
    signature = (stat_result.st_mtime_ns, stat_result.st_size)
    entry, _ = _get_disk_cache_entry(target, signature)
    updated_at = entry.payload_updated_at
    if updated_at is None:
        updated_at = stat_result.st_mtime
    current = time.time() if now is None else now
    age = max(0.0, current - updated_at)
    return CacheStatus(
        path=str(display_target),
        exists=True,
        updated_at=updated_at,
        age_seconds=age,
        stale=age > max_age_seconds,
    )


def read_cache(path: str | Path = DEFAULT_CACHE_PATH) -> list[ModelMetadata]:
    target = _resolve_cache_target(path)
    stat_result = _stat_cache_target(target)
    if stat_result is None:
        _evict_cache_path(target)
        return []
    signature = (stat_result.st_mtime_ns, stat_result.st_size)
    entry, _ = _get_disk_cache_entry(target, signature)
    return list(entry.models)


def write_cache(models: list[ModelMetadata], path: str | Path = DEFAULT_CACHE_PATH) -> Path:
    target = expand_user_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"updated_at": time.time(), "models": [model.as_dict() for model in models]}
    serialized = json.dumps(payload, indent=2) + "\n"
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(serialized)
            tmp_path = Path(handle.name)
        os.replace(tmp_path, target)
    except BaseException:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise
    _evict_cache_path(_resolve_cache_target(target))
    return target


def merge_catalogs(*catalogs: list[ModelMetadata]) -> list[ModelMetadata]:
    """Merge catalogs in order; later entries override earlier metadata."""
    merged: dict[tuple[str, str], ModelMetadata] = {}
    for catalog in catalogs:
        for model in catalog:
            key = (model.provider_key, normalize_model_id(model.id))
            merged[key] = model
    return sorted(merged.values(), key=lambda m: (m.provider_key, normalize_model_id(m.id)))


def models_for_provider(
    provider_key: str,
    *,
    cache_path: str | Path = DEFAULT_CACHE_PATH,
    overrides: list[ModelMetadata] | None = None,
) -> list[ModelMetadata]:
    base_index = _get_base_catalog_index(cache_path)
    if not overrides:
        return list(base_index.sorted_by_provider.get(provider_key, ()))
    provider_overrides = [model for model in overrides if model.provider_key == provider_key]
    if not provider_overrides:
        return list(base_index.sorted_by_provider.get(provider_key, ()))
    merged = dict(base_index.by_provider.get(provider_key, {}))
    for model in provider_overrides:
        merged[normalize_model_id(model.id)] = model
    return [merged[norm_id] for norm_id in sorted(merged)]


def resolve_model_metadata(
    provider_key: str,
    model_id: str,
    *,
    cache_path: str | Path = DEFAULT_CACHE_PATH,
    overrides: list[ModelMetadata] | None = None,
) -> ModelMetadata | None:
    wanted = normalize_model_id(model_id)
    if overrides:
        matched: ModelMetadata | None = None
        for model in overrides:
            if model.provider_key == provider_key and normalize_model_id(model.id) == wanted:
                matched = model
        if matched is not None:
            return matched
    base_index = _get_base_catalog_index(cache_path)
    provider_models = base_index.by_provider.get(provider_key)
    if not provider_models:
        return None
    return provider_models.get(wanted)


def fetch_live_model_metadata(
    base_url: str,
    *,
    provider_key: str,
    token: str | None = None,
    headers: dict[str, str] | None = None,
    timeout_s: float = 15,
    transport: httpx2.BaseTransport | None = None,
) -> list[ModelMetadata] | None:
    """Fetch ``GET {base_url}/models`` and parse best-effort metadata.

    Returns ``None`` on any failure so callers can fall back to bundled/cache data.
    """
    request_headers = dict(headers or {})
    if token:
        request_headers["Authorization"] = f"Bearer {token}"
    try:
        with httpx2.Client(timeout=timeout_s, transport=transport) as client:
            response = client.get(
                base_url.rstrip("/") + "/models",
                headers=request_headers,
            )
            response.raise_for_status()
            data = response.json()
        items = data.get("data") if isinstance(data, dict) else data
        if not isinstance(items, list):
            return None
        parsed = [
            model
            for item in items
            if isinstance(item, dict)
            for model in [
                _metadata_from_dict(
                    {**item, "provider_key": provider_key, "source": "live"},
                    source="live",
                )
            ]
            if model is not None
        ]
    except Exception:
        return None
    return parsed or None


def _modelsdev_metadata(
    provider_key: str, provider_data: dict, model_id: str, model_data: dict
) -> ModelMetadata | None:
    limit = model_data.get("limit")
    raw_context = limit.get("context") if isinstance(limit, dict) else None
    return _metadata_from_dict(
        {
            "provider_key": str(provider_data.get("id") or provider_key),
            "id": str(model_data.get("id") or model_id),
            "display_name": model_data.get("name"),
            "context_window": raw_context,
            "source": "modelsdev",
        },
        source="modelsdev",
    )


def _models_from_provider(provider_key: str, provider_data: dict) -> list[ModelMetadata]:
    models = provider_data.get("models")
    if not isinstance(models, dict):
        return []
    parsed: list[ModelMetadata] = []
    for model_id, model_data in models.items():
        if not isinstance(model_id, str) or not isinstance(model_data, dict):
            continue
        metadata = _modelsdev_metadata(provider_key, provider_data, model_id, model_data)
        if metadata is not None:
            parsed.append(metadata)
    return parsed


def fetch_modelsdev_catalog(
    *,
    url: str = MODELSDEV_API_URL,
    timeout_s: float = 15,
    transport: httpx2.BaseTransport | None = None,
) -> list[ModelMetadata] | None:
    """Fetch models.dev ``api.json`` and return OpenAI-compatible model metadata.

    The response is parsed as data only. Imladris never installs or executes the
    provider npm packages listed by models.dev.
    """
    try:
        with httpx2.Client(timeout=timeout_s, transport=transport) as client:
            response = client.get(url)
            response.raise_for_status()
            data = response.json()
        if not isinstance(data, dict):
            return None

        parsed: list[ModelMetadata] = []
        for provider_key, provider_data in data.items():
            if not isinstance(provider_data, dict):
                continue
            npm = provider_data.get("npm")
            if not isinstance(npm, str) or not npm_catalog_allowed(npm):
                continue
            parsed.extend(_models_from_provider(provider_key, provider_data))
    except Exception:
        return None
    return parsed or None


def refresh_cache_if_stale(
    *,
    cache_path: str | Path = DEFAULT_CACHE_PATH,
    url: str = MODELSDEV_API_URL,
    max_age_seconds: int = CACHE_MAX_AGE_SECONDS,
    force: bool = False,
    now: float | None = None,
    transport: httpx2.BaseTransport | None = None,
) -> CatalogRefreshResult:
    status = cache_status(cache_path, max_age_seconds=max_age_seconds, now=now)
    cached = read_cache(cache_path)
    if not force and not status.stale:
        return CatalogRefreshResult(
            refreshed=False,
            models=cached or load_seed_catalog(),
            status=status,
        )

    live = fetch_modelsdev_catalog(url=url, transport=transport)
    if live is None:
        return CatalogRefreshResult(
            refreshed=False,
            models=cached or load_seed_catalog(),
            status=status,
            error="models.dev fetch failed",
        )

    merged = merge_catalogs(cached, live)
    write_cache(merged, cache_path)
    return CatalogRefreshResult(
        refreshed=True,
        models=merged,
        status=cache_status(cache_path, max_age_seconds=max_age_seconds, now=now),
    )
