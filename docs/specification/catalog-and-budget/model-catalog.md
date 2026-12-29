# Model metadata catalog
[Catalog and budget](README.md) · [System specification](../README.md)

Owns offline-first model metadata loading, bounded disk-cache indexing, model-ID normalization, data-only `models.dev` refresh, and live `/models` metadata parsing in `orchestrator/model_catalog.py` and `orchestrator/data/model_catalog_seed.json`. Read this topic when changing catalog lookup precedence, cache invalidation, `models.dev` filtering, or bundled seed entries.

## Data model and sources

`orchestrator/model_catalog.py` defines three frozen dataclasses:

- `ModelMetadata(provider_key: str, id: str, display_name: str | None = None, context_window: int | None = None, source: str = "seed")`: `.as_dict()` emits `provider_key`, `id`, and `source`, plus `display_name` and `context_window` only when truthy.
- `CacheStatus(path: str, exists: bool, updated_at: float | None, age_seconds: float | None, stale: bool)`: describes the local cache file and staleness relative to `max_age_seconds`.
- `CatalogRefreshResult(refreshed: bool, models: list[ModelMetadata], status: CacheStatus, error: str | None = None)`: summarizes an explicit or stale-triggered refresh attempt.

Catalog metadata comes from four sources, ordered from lowest to highest lookup precedence when merged:

1. **Bundled seed** (`source="seed"`): `orchestrator/data/model_catalog_seed.json`, packaged via `[tool.setuptools.package-data]` (`"orchestrator.data" = ["*.json"]`) and read through `importlib.resources.files("orchestrator.data")`. It contains 32 models across 11 provider keys (`openai`, `openrouter`, `deepseek`, `minimax`, `groq`, `together`, `fireworks`, `mistral`, `vllm`, `ollama`, `lmstudio`). `_load_seed_catalog_cached()` caches the parsed tuple via `@functools.lru_cache(maxsize=1)`; `load_seed_catalog()` returns a fresh `list` copy.
2. **Local disk cache** (`source="cache"` or preserved item `source`, such as `"modelsdev"`): stored by default at `DEFAULT_CACHE_PATH = "~/.imladris/model-catalog-cache.json"`, expanded through `expand_user_path()` ([Configuration](../configuration/README.md)) so `HOME` overrides `USERPROFILE` on Windows. Default cache age limit is `CACHE_MAX_AGE_SECONDS = 7 * 24 * 60 * 60` (`604800` seconds).
3. **Per-call overrides** (`overrides: list[ModelMetadata] | None`): transient metadata supplied by a caller to `models_for_provider()` or `resolve_model_metadata()` without mutating cached indexes.
4. **Explicit network sources**: `MODELSDEV_API_URL = "https://models.dev/api.json"` (`source="modelsdev"`) via `fetch_modelsdev_catalog()` / `refresh_cache_if_stale()`, and provider `GET {base_url}/models` (`source="live"`) via `fetch_live_model_metadata()`.

## Normalization and metadata parsing

- `normalize_model_id(value: str) -> str` computes comparison keys without modifying display IDs: it strips outer whitespace, lowercases, collapses internal whitespace runs to a single space, replaces `_` and `.` with `-`, collapses consecutive hyphens (`-{2,}` to `-`), and strips a trailing `-20\d{2}-\d{2}-\d{2}$` suffix (`_DATE_SUFFIX_RE`). For example, `"qwen2.5-coder-2025-01-01"` normalizes to `"qwen2-5-coder"` and `"  GPT-4O  Mini "` normalizes to `"gpt-4o mini"`.
- `_metadata_from_dict(raw, *, source)` requires non-empty strings for `id` and `provider_key` (falling back to `provider`), reads `display_name` or `name`, keeps `raw["source"]` when truthy or falls back to `source`, and parses `context_window` via `_coerce_context_window(raw)`.
- `_coerce_context_window(raw)` checks top-level keys in order (`context_window`, `context_length`, `contextLength`, `context_size`, `max_context_length`, `max_context_tokens`, `max_model_len`), ignores `bool` values and non-finite floats (catching `TypeError`, `ValueError`, and `OverflowError`), returns the first `int(value) > 0`, and recurses into nested dict values under `metadata`, `limits`, and `top_provider`.

## Data-only models.dev allowlist

`npm_catalog_allowed(package_name: str) -> bool` admits only the 12 package identifiers in `OPENAI_COMPATIBLE_NPM_PACKAGES`:

- `@ai-sdk/openai-compatible`
- `@ai-sdk/openai`
- `@ai-sdk/deepseek`
- `@ai-sdk/fireworks`
- `@ai-sdk/groq`
- `@ai-sdk/xai`
- `@ai-sdk/mistral`
- `@ai-sdk/cerebras`
- `@ai-sdk/deepinfra`
- `@ai-sdk/togetherai`
- `@ai-sdk/perplexity`
- `@openrouter/ai-sdk-provider`

Imladris reads `models.dev/api.json` strictly as JSON data and never installs or executes any npm package.

## Cache indexing and override isolation

- `_DISK_CACHE` and `_BASE_INDEX_CACHE` are `OrderedDict` LRU caches guarded by `_CACHE_LOCK` (`threading.Lock`) and bounded to `_MAX_CACHED_PATHS = 16` resolved paths.
- Each cached entry pairs a resolved `Path` with `CacheSignature = tuple[int, int] | None` containing `(st_mtime_ns, st_size)`. A change that alters `st_mtime_ns` or `st_size`, or deleting the file, invalidates the cached entry on the next call (an external rewrite that leaves both `st_mtime_ns` and `st_size` identical reuses the cached entry); `write_cache()` also calls `_evict_cache_path()` immediately after writing.
- Missing cache files evict any prior entry for that path and reuse `_seed_only_base_index()` (`@functools.lru_cache(maxsize=1)`).
- Disk read errors (`OSError`) return `_EMPTY_DISK_ENTRY` as non-cacheable so transient filesystem failures retry; UTF-8 decode or JSON parse failures (`UnicodeDecodeError`, `ValueError`) cache `_EMPTY_DISK_ENTRY` under `(st_mtime_ns, st_size)` so corrupt files degrade to seed data without reparsing on every lookup until changed.
- `_BaseCatalogIndex` wraps its `by_provider` and `sorted_by_provider` maps in `MappingProxyType` with immutable tuples. `load_seed_catalog()`, `read_cache()`, and `models_for_provider()` return fresh `list` copies so caller mutations cannot corrupt cached state.
- `resolve_model_metadata()` scans per-call `overrides` in order (last matching `(provider_key, normalize_model_id(id))` wins) before falling back to `_get_base_catalog_index(cache_path)`. `models_for_provider()` merges matching `overrides` into a call-local copy of `base_index.by_provider.get(provider_key, {})`, matching `merge_catalogs()` precedence (seed -> disk cache -> overrides) without mutating `_BASE_INDEX_CACHE`.

## Flow

### Offline lookup (`resolve_model_metadata` and `models_for_provider`)

1. Normalize the requested `model_id` via `normalize_model_id()` (for `resolve_model_metadata`).
2. When `overrides` are provided, evaluate them first (last matching normalized ID wins for the given `provider_key`).
3. Resolve `cache_path` via `expand_user_path()` and `Path.resolve()`, then call `stat()` to build `(st_mtime_ns, st_size)`.
4. If the cache file is absent, evict the path and return `_seed_only_base_index()`. Otherwise look up `(target, signature)` in `_BASE_INDEX_CACHE`, building it from `_load_seed_catalog_cached()` plus `_get_disk_cache_entry(target, signature)` on cache miss and storing it under the 16-path LRU bound.
5. Return the matching `ModelMetadata` (or `None`), or return a fresh sorted `list[ModelMetadata]` for the provider.

### Explicit catalog refresh (`refresh_cache_if_stale` and `fetch_modelsdev_catalog`)

1. Compute `CacheStatus` via `cache_status(cache_path, max_age_seconds=max_age_seconds, now=now)`. If the file is missing, `cache_status()` returns `exists=False`, `updated_at=None`, `age_seconds=None`, and `stale=False`. If present, `updated_at` prefers a finite positive JSON `updated_at` field and falls back to `st_mtime`; `age_seconds = max(0.0, current - updated_at)` and `stale = age_seconds > max_age_seconds`.
2. Read existing disk entries via `read_cache(cache_path)`.
3. When `not force and not status.stale`, return `CatalogRefreshResult(refreshed=False, models=cached or load_seed_catalog(), status=status)` without opening any network connection.
4. Otherwise call `fetch_modelsdev_catalog(url=url, timeout_s=15, transport=transport)` using a synchronous `httpx2.Client`, parse the JSON object, keep only providers whose `npm` string passes `npm_catalog_allowed()`, and convert each provider's `models` map (`limit.context` -> `context_window`, `source="modelsdev"`).
5. If fetching or parsing fails or returns no models, return `CatalogRefreshResult(refreshed=False, models=cached or load_seed_catalog(), status=status, error="models.dev fetch failed")`.
6. Otherwise merge `merge_catalogs(cached, live)` (later entries win per `(provider_key, normalize_model_id(id))`), persist `{"updated_at": time.time(), "models": [...]}` via `write_cache()`, evict the cached path, and return `CatalogRefreshResult(refreshed=True, models=merged, status=cache_status(...))`.

### Live endpoint discovery (`fetch_live_model_metadata`)

1. Called by `orchestrator/cli/probe.py::list_model_metadata()` for [Configurator](../configurator/README.md) model discovery, never during runtime deliberation.
2. Build request headers from `headers`, adding `Authorization: Bearer {token}` when `token` is truthy, and issue `GET {base_url.rstrip("/")}/models` via synchronous `httpx2.Client(timeout=timeout_s, transport=transport)` (default `timeout_s=15`).
3. Extract the model list from `data["data"]` when the response JSON is a dict or from top-level `data` when it is a list, parsing each dict item through `_metadata_from_dict({**item, "provider_key": provider_key, "source": "live"}, source="live")` so the queried `provider_key` and `"live"` source take precedence over any keys in `item`.
4. Return the non-empty `list[ModelMetadata]`, or `None` on any HTTP, transport, JSON, or empty-list failure so callers degrade to catalog lookup or free-text entry.

## Limits

- Model-catalog resolution during runtime deliberation ([Deliberation](../deliberation/README.md)) and `imladris_status` stays offline and never calls `fetch_modelsdev_catalog()` or `fetch_live_model_metadata()` (deliberation itself still sends outbound chat requests to configured panel and judge providers).
- A missing disk cache reports `exists=False` and `stale=False`, so non-forced `refresh_cache_if_stale()` performs no network request until `force=True` (`imladris refresh-catalog` or the dashboard refresh action in [Configurator](../configurator/README.md)) creates the file.
- `_DISK_CACHE` and `_BASE_INDEX_CACHE` hold at most `_MAX_CACHED_PATHS = 16` resolved paths each.
- `write_cache()` writes atomically via a temporary file in the target directory plus `os.replace()` (removing the temporary file on error); corrupt cache JSON falls back to the bundled seed on read.
- `fetch_live_model_metadata()` and `fetch_modelsdev_catalog()` default to `timeout_s=15` and catch `Exception` across both the HTTP fetch and response-to-`ModelMetadata` parsing, returning `None` on any failure.

## Decision

- [Offline-First Data-Only Catalog and Advisory Context Budget](../../adr/0500-offline-first-data-only-catalog-and-advisory-budget.md)
- [Lifespan-Scoped HTTP Client, Refcounted Session Locks, and Cached Catalog Index](../../adr/0003-lifespan-http-client-and-refcounted-session-locks.md)
