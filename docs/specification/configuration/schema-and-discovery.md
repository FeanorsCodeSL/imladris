# Schema and discovery
[Configuration](README.md) · [System specification](../README.md)

Pydantic configuration models, JSON/YAML discovery precedence, `HOME`-aware `~` expansion, load-time validation and warnings, retired-field stripping, and the reference template `config/imladris.example.yaml`.

## Models and fields

`orchestrator/settings.py` defines five strict Pydantic v2 models (`ConfigDict(extra="forbid")`) plus two literal type aliases:

- `Role = Literal["panel", "judge"]`
- `ContextWindowSource = Literal["override", "endpoint", "modelsdev", "unknown"]`

### `ImladrisConfig`

| Field | Type | Default | Role |
|---|---|---|---|
| `defaults` | `Defaults` | `Defaults()` | Global execution, budget, session, and preset defaults. |
| `providers` | `list[ProviderDescriptor]` | required | All configured providers (enabled and disabled). |
| `presets` | `dict[str, Preset]` | `{}` | Named panel and judge selections. |
| `pricing` | `dict[str, Price]` | `{}` | Advisory per-1M-token USD pricing keyed by provider `id`. |

`ImladrisConfig.provider_map()` returns `{p.id: p for p in self.providers if p.enabled}`.

### `Defaults`

| Field | Type | Default | Constraint | Role |
|---|---|---|---|---|
| `preset` | `str \| None` | `None` | Must exist in `presets` when not `None` | Default preset applied when a call omits `preset`. |
| `analysis_model` | `str \| None` | `None` | Enabled provider with `judge` role when set | Default analysis judge provider ID. |
| `timeout_s` | `float` | `90` | `> 0`, finite (`allow_inf_nan=False`) | Overall deliberation deadline in seconds. |
| `max_depth` | `int` | `1` | `>= 1` | Recursion depth guard threshold checked by [Deliberation](../deliberation/README.md). |
| `max_tokens` | `int \| None` | `1024` | `>= 1` when set | Default output token limit per provider call and `safe_status()` budget estimate. |
| `temperature` | `float` | `0.2` | `0 <= x <= 2`, finite (`allow_inf_nan=False`) | Default panel sampling temperature (the judge always runs at `0`). |
| `budget_warning_ratio` | `float` | `0.75` | `0 < x < 1`, `< budget_error_ratio` | Advisory amber context-budget threshold ([Catalog and budget](../catalog-and-budget/README.md)). |
| `budget_error_ratio` | `float` | `0.9` | `0 < x <= 1`, `> budget_warning_ratio` | Advisory red context-budget threshold ([Catalog and budget](../catalog-and-budget/README.md)). |
| `session_max_turns` | `int` | `12` | `>= 1` | Maximum stored turns replayed before compaction ([Sessions](../sessions/README.md)). |

### `ProviderDescriptor`

| Field | Type | Default | Constraint | Role |
|---|---|---|---|---|
| `id` | `str` | required | Unique across all `providers` | Identifier referenced by panels, presets, pricing, and `analysis_model`. |
| `kind` | `Literal["openai", "openrouter"]` | `"openai"` | Exact literal | Provider tag; both values construct `OpenAiCompatibleProvider` ([Deliberation](../deliberation/README.md)). |
| `catalog_key` | `str \| None` | `None` | — | Optional catalog lookup key ([Catalog and budget](../catalog-and-budget/README.md)). |
| `base_url` | `str` | required | Valid `http`/`https` URL passing strict `urlsplit` authority/ASCII-digit port (`1..65535`) and `httpx2.URL` canonical validation, valid IPv4/IPv6 literal or RFC 1123 hostname (non-numeric/non-hex final label), and no whitespace, control chars, or `\` | OpenAI-compatible API base URL; the OpenAI SDK appends `/chat/completions`. |
| `model` | `str` | required | — | Model identifier sent in completion requests. |
| `context_window` | `int \| None` | `None` | `> 0` when set | Manual user override for context window; wins over cached metadata. |
| `resolved_context_window` | `int \| None` | `None` | `> 0` when set | Endpoint- or models.dev-discovered context window. |
| `context_window_source` | `ContextWindowSource` | `"unknown"` | Literal | Provenance tag (`override`, `endpoint`, `modelsdev`, or `unknown`). |
| `roles` | `list[Role]` | `["panel"]` | Elements in `Role` | Any combination of `panel` and `judge`. |
| `enabled` | `bool` | `True` | — | Disabled providers are excluded from runtime resolution, secret checks, and `safe_status()` budget estimates (the TUI dashboard still evaluates draft providers). |
| `api_key_env` | `str \| None` | `None` | `None` or valid env-var name (non-empty; no whitespace, line breaks, `=`, `\x00`, or leading `#`) | Environment variable name holding the secret ([Secrets and redaction](secrets-and-redaction.md)). |
| `headers` | `dict[str, str]` | `{}` | — | Extra HTTP headers sent to the provider endpoint. |
| `timeout_s` | `float` | `60` | `> 0`, finite (`allow_inf_nan=False`) | Per-provider request timeout, bounded by the overall deadline. |
| `max_retries` | `int` | `1` | `>= 0` | Additional retry attempts on retryable statuses and transport errors ([Deliberation](../deliberation/README.md)). |

`ProviderDescriptor.api_key` returns `os.environ.get(self.api_key_env)` when `self.api_key_env` is truthy, else `None`.

### `Preset` and `Price`

- `Preset` defines `panel: list[str] = []` and `analysis: str | None = None`.
- `Price` defines `input: float = Field(default=0, alias="in", ge=0, allow_inf_nan=False)` and `output: float = Field(default=0, alias="out", ge=0, allow_inf_nan=False)`, representing advisory USD cost per 1M tokens. Config files and `safe_status()` serialize `Price` with the `in` and `out` keys.

## Discovery and path expansion

Neither `imladris` (`orchestrator/cli/app.py`) nor `imladris-mcp` (`orchestrator/mcp_server.py`) parses a `--config` CLI flag. Callers select a non-default configuration file via `IMLADRIS_CONFIG` or an explicit `load_config(path)` argument.

`load_config(path: str | Path | None = None) -> ImladrisConfig` runs these steps:

1. `_resolve_path(path)` resolves the configuration file with fail-closed explicit targets and `HOME`-aware `~` expansion (`expand_user_path()` expands a leading `~`, `~/`, or `~\` against `os.environ.get("HOME")` when set, falling back to `Path.home()` or `Path(path).expanduser()`):
   1. When an explicit `path` argument is passed (`path is not None`), reject empty or whitespace-only strings and immediately raise `FileNotFoundError` if the expanded path does not exist (never falling back to `IMLADRIS_CONFIG` or default discovery paths).
   2. Otherwise, when `os.environ.get("IMLADRIS_CONFIG")` is set and non-empty, reject whitespace-only values and immediately raise `FileNotFoundError` if the expanded path does not exist (never falling back to `./imladris.*` or `~/.imladris/config.*`). An unset or empty `IMLADRIS_CONFIG=""` falls through to default discovery.
   3. Otherwise, scan default candidates in order—`./imladris.json`, `./imladris.yaml`, `./imladris.yml`, `~/.imladris/config.json`, `~/.imladris/config.yaml`, `~/.imladris/config.yml`—returning the first existing path or raising `FileNotFoundError("No Imladris config found")`.
2. `load_config()` reads the resolved file as UTF-8. When `resolved.suffix.lower() == ".json"`, it parses with `json.loads(text)` (whitespace-only text becomes `{}`); for every other suffix (`.yaml`, `.yml`), it parses with `yaml.safe_load(text) or {}`.
3. `load_config()` passes the parsed mapping through `_strip_legacy_config(data, warn=True)`.
4. `load_config()` validates and returns `ImladrisConfig.model_validate(...)`.

`expand_user_path()` is re-exported by `orchestrator/cli/secrets.py` so configuration loading, `.env` reading, and configurator writes expand `~` identically on Windows and POSIX when `HOME` overrides `USERPROFILE`.

## Validation and warnings

`Defaults.validate_budget_ratios()` and `ImladrisConfig.validate_config()` enforce these load-time checks in order:

1. Reject `defaults.budget_warning_ratio >= defaults.budget_error_ratio`.
2. Reject duplicate `provider.id` values across all entries in `providers` (enabled and disabled).
3. Reject configurations with zero enabled providers.
4. Reject any enabled provider with a truthy `api_key_env` whose environment variable is unset or empty ([Secrets and redaction](secrets-and-redaction.md)).
5. Emit a non-fatal `UserWarning` for each enabled provider with `not p.api_key_env` (`api_key_env is None`) and `not is_local_base_url(base_url)` because remote endpoints receive `Authorization: Bearer none` (keyless local/LAN providers never warn).
6. Emit a non-fatal `UserWarning` listing sorted `pricing` keys that match no `provider.id` (enabled or disabled).
7. Require `defaults.analysis_model` (when not `None`) to reference an enabled provider with the `judge` role.
8. Require `defaults.preset` (when not `None`, including `""`) to exist in `presets`.
9. Validate every entry in `presets` via `_validate_preset()` ([Presets and egress](presets-and-egress.md)).

## Retired-field stripping

`_strip_legacy_config(data, *, warn=False)` keeps older configuration files loadable without relaxing `extra="forbid"` for arbitrary keys:

1. Return non-`dict` inputs unchanged; otherwise deep-copy `data`.
2. Remove `curation_model`, `anonymize`, and `include_raw` from `defaults` when `defaults` is a `dict`.
3. Remove `"curator"` from each `providers[].roles` list when `providers` is a `list` of `dict`s.
4. Remove `curation` from each mapping value inside `presets`.
5. When `warn=True` and at least one field is removed, emit `UserWarning("Ignoring removed Imladris config fields: ...")` with sorted removed field paths (`defaults.<key>`, `presets[].curation`, `providers[].roles[curator]`).

Every other unknown field still fails Pydantic `extra="forbid"`. Configurator draft loading in `orchestrator/cli/config_ops.py` calls `_strip_legacy_config()` with `warn=False` ([Configurator](../configurator/README.md)).

## Reference template

`config/imladris.example.yaml` provides a complete YAML configuration example containing:

- `defaults` (`preset: quality`, `analysis_model: local`, `timeout_s: 90`, `max_depth: 1`, `max_tokens: 1024`, `budget_warning_ratio: 0.75`, `budget_error_ratio: 0.90`, `session_max_turns: 12`),
- four providers: a keyless single-label LAN host `local` (`catalog_key: vllm`, `context_window: 131072`, `roles: [panel, judge]`, `timeout_s: 120`), `minimax`, `deepseek` (`resolved_context_window: 64000`, `context_window_source: modelsdev`), and `or-gemini` (`kind: openrouter`, `headers: {"X-Title": "Imladris"}`),
- presets `quality` (four-member panel with `local` judge) and `local-only` (`local` panel and judge),
- advisory `pricing` entries (`in`/`out`) for `deepseek` and `or-gemini`.

## Limits

- `expand_user_path()` honors `HOME` only for `~`, `~/...`, and `~\...`; other-user tilde forms (`~user/...`) delegate to `Path.expanduser()`.

## Decisions

- [Auto-Strip Retired Curator and Anonymization Config Fields on Load](../../adr/0401-legacy-curator-config-auto-stripping.md)
- [Fail-Closed Presets and URL-Based Local-Only Enforcement](../../adr/0002-fail-closed-presets-and-local-only-enforcement.md)
