# Secrets and redaction
[Configuration](README.md) · [System specification](../README.md)

Environment-only credential referencing (`api_key_env`), literal `.env` file parsing and non-clobbering startup loading (`parse_env_file`, `load_env_file`), POSIX `0600` permission warnings, secret-safe status snapshots (`safe_status`), and sanitized error reporting (`safe_config_error`) in `orchestrator/settings.py` and `.env.example`.

## Env-only credentials

- Managed provider API keys are referenced in configuration files solely by environment variable name (`api_key_env`), never by an inline API key field. `ProviderDescriptor.validate_api_key_env()` allows `None` or a non-empty valid environment variable name (rejecting empty strings, whitespace, line breaks, `=`, `\x00`, or leading `#`, matching `validate_env_entries()`). `ProviderDescriptor.api_key` returns `os.environ.get(self.api_key_env)` when `api_key_env` is truthy, else `None`.
- Custom HTTP headers (`ProviderDescriptor.headers`) accept arbitrary string values and serialize literally into `config.json` (and `.bak` backups) when saved by `write_config()`. Operators must avoid placing bearer tokens or credentials in custom `headers`, even though `safe_status()` and `safe_config_error()` redact header values.
- `_validate_enabled_secrets()` fails config load with `ValueError` whenever an enabled provider defines a truthy `api_key_env` whose environment variable is missing or empty in `os.environ`. Disabled providers (`enabled: false`) skip this check.
- Enabled keyless providers (`api_key_env: null`) send `Authorization: Bearer none` through `OpenAiCompatibleProvider` ([Deliberation](../deliberation/README.md)); local endpoints are silent while remote endpoints emit a non-fatal `UserWarning`.
- `.env.example` documents the expected key-value format (`MINIMAX_API_KEY`, `DEEPSEEK_API_KEY`, `OPENROUTER_API_KEY`, and a commented `IMLADRIS_CONFIG` example). Secret file creation, validation (`validate_env_entries`), merging, and pruning (`write_env`) belong to [Configurator](../configurator/README.md).

## Literal `.env` parsing and startup loading

`load_env_file(path: str | Path | None = None) -> None` and `parse_env_file(path: str | Path) -> dict[str, str]` load secrets with stdlib code only:

1. Expand `path` (default `"~/.imladris/.env"`) via `expand_user_path()` so `HOME` overrides `~` consistently on Windows and POSIX. If the target file does not exist, `load_env_file()` returns without error and `parse_env_file()` returns `{}`.
2. In `load_env_file()`, call `_warn_if_env_permissive(target)`: when `os.name == "posix"`, inspect `target.stat().st_mode` via `_mode_is_group_or_other_readable()` (`stat.S_IRGRP | stat.S_IROTH`) and emit a `UserWarning` advising `0600` without including file contents. On non-POSIX systems (including Windows), this check is a no-op.
3. Read the file as UTF-8, split lines via `.splitlines()`, and parse each line with `_parse_env_line()`:
   1. Strip surrounding whitespace; skip blank lines, `#` comment lines, and lines lacking `=`.
   2. Partition on the first `=`; trim the key, strip an optional leading `"export "` prefix, re-trim, and skip empty keys.
   3. Trim the value. When the value begins with `'` or `"`, call `_parse_literal_quoted()`: locate the next matching quote and return the inner substring literally when nothing or only a `#` comment follows (otherwise return `value[1:-1]` when the final character matches the opening quote). Backslashes and `#` characters inside matching quotes are preserved verbatim without escape interpretation.
   4. For unquoted values (or values with an unclosed leading quote), strip everything from the first `#` onward and trim whitespace.
   5. Store `values[key] = value`; later lines overwrite earlier duplicate keys within the same file.
4. In `load_env_file()`, copy each parsed `(key, value)` into `os.environ` only when `key not in os.environ`. Already-set process environment variables always win and are never clobbered.

`orchestrator/mcp_server.py:main()` (`imladris-mcp`) and `orchestrator/cli/app.py:doctor()` call `load_env_file()` before loading configuration.

## Safe status redaction

`ImladrisConfig.safe_status() -> dict` produces the non-secret configuration snapshot returned by `imladris_status` ([Deliberation](../deliberation/README.md#surface)):

- `defaults`: `self.defaults.model_dump()`.
- `providers`: one dict per configured provider (both enabled and disabled) with:
  - `api_key_env` omitted so neither secret values nor env-var names appear;
  - `requires_secret`: boolean `bool(p.api_key_env)`;
  - `egress`: `"on-prem"` when `is_local_base_url(p.base_url)` is `True`, else `"off-prem"`;
  - `headers`: `sorted(p.headers)` (alphabetically sorted header names only; header values are redacted).
- `presets`: `{name: preset.model_dump()}`.
- `pricing`: `{provider_id: price.model_dump(by_alias=True)}` (using `"in"` and `"out"` keys).
- `budget`: `{warning_ratio, error_ratio, providers}` where `providers` holds advisory `estimate_provider_budget()` dicts ([Catalog and budget](../catalog-and-budget/README.md)) for **enabled** providers only, evaluated with `prompt=""`, `context=None`, and `expected_output_tokens=self.defaults.max_tokens or 0`.

`safe_status()` reads only the local model-catalog cache and bundled seed and performs no network calls.

## Sanitized configuration errors

`safe_config_error(exc: Exception) -> str` redacts configuration and request validation failures before returning them from MCP tools (`imladris`, `imladris_status`), printing them in `imladris doctor`, or logging them:

1. For `pydantic.ValidationError`: format only each error's dotted location (`".".join(str(p) for p in err.get("loc", ())) or "<root>"`) and error type (`err.get("type", "error")`), returning `"request or configuration is invalid: " + ("; ".join(parts) or "validation error")`. Input payloads, error messages, and `ctx` values are excluded so `api_key_env` names, secret values, and custom header values never leak.
2. For `FileNotFoundError`: return `"no Imladris configuration found"`.
3. For every other exception passed to `safe_config_error()` (such as `json.JSONDecodeError`, `yaml.YAMLError`, or `OSError`): return `"failed to load Imladris configuration"`.

Callers differ in which exceptions they catch into `safe_config_error()`:

- `imladris doctor` (`orchestrator/cli/app.py`) catches every `Exception`, printing `safe_config_error(exc)` and redacted draft issues.
- MCP `imladris_status` and `imladris` (`orchestrator/mcp_server.py`) catch `(ValueError, OSError, yaml.YAMLError)` (including `ValidationError`, `json.JSONDecodeError`, `UnicodeDecodeError`, `FileNotFoundError`, directory or permission `OSError`, and malformed YAML), returning `{"ok": False, "error": safe_config_error(exc)}` or `failure="unexpected_error"` ([MCP surface and lifespan](../deliberation/mcp-surface-and-lifespan.md)).

## Limits

- `_warn_if_env_permissive()` inspects only POSIX group/other read bits (`stat.S_IRGRP | stat.S_IROTH`) when `os.name == "posix"`; Windows ACLs and POSIX group/other write-only bits are not checked.
- Because `load_env_file()` skips any key already present in `os.environ`, an exported empty string (`KEY=""`) blocks loading `KEY` from `~/.imladris/.env` and causes `_validate_enabled_secrets()` to fail if an enabled provider references `KEY`.
- `_parse_literal_quoted()` performs literal quote stripping without escape sequences; values containing both single and double quotes cannot be safely quoted by `write_env()` and are rejected by `validate_env_entries()` ([Configurator](../configurator/README.md)).

## Decision

[Env-Only Secrets, Literal Dotenv Parsing, and Non-Secret Redaction](../../adr/0400-env-only-secrets-and-literal-dotenv-parsing.md)
