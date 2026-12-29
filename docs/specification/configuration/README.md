# Configuration
[System specification](../README.md)

JSON/YAML config schemas and discovery, fail-closed presets and URL-based egress locality, retired-field stripping, env-only `.env` loading, and secret-safe status/error redaction. Terms are in the [glossary](../../../GLOSSARY.md); the decisions that govern this capability are listed under `Architectural decisions`.

## What it owns

- Strict Pydantic configuration models (`Defaults`, `ProviderDescriptor`, `Preset`, `Price`, `ImladrisConfig`), `HOME`-aware `~` path expansion (`expand_user_path`), and JSON/YAML discovery (`load_config`) in `orchestrator/settings.py`.
- Load-time validation, non-fatal configuration warnings (keyless remote providers, unmatched pricing keys, stripped retired keys), and retired curator/anonymization field stripping (`_strip_legacy_config`).
- Named preset validation, URL-based egress locality classification (`is_local_base_url`), and `local-only` locality rules enforced at config load and runtime pre-flight.
- Environment-only credential referencing (`api_key_env`), literal `.env` parsing and non-clobbering startup loading (`parse_env_file`, `load_env_file`), POSIX `0600` permission warnings, secret-safe status snapshots (`safe_status`), and sanitized configuration error strings (`safe_config_error`).
- Reference templates `config/imladris.example.yaml` and `.env.example`.

## How it behaves

- `load_config()` locates JSON or YAML configuration in fixed precedence (`load_config(path)` -> `IMLADRIS_CONFIG` -> `./imladris.{json,yaml,yml}` -> `~/.imladris/config.{json,yaml,yml}`) with `HOME`-aware `~` expansion, failing closed with `FileNotFoundError` when an explicit `path` or non-empty `IMLADRIS_CONFIG` does not exist; it strips retired curator/anonymization keys with a warning and validates every model under `extra="forbid"` ([Schema and discovery](schema-and-discovery.md)).
- Config load fails fast on out-of-range or non-finite numeric fields, malformed or non-HTTP(S) `base_url` values, blank or invalid `api_key_env` names, duplicate provider IDs, zero enabled providers, missing `api_key_env` values for enabled providers, invalid budget ratios, non-judge `analysis_model` references, unknown `defaults.preset`, invalid preset panels, and off-prem endpoints inside `local-only`, while warning without aborting on keyless remote providers and unmatched pricing keys ([Schema and discovery](schema-and-discovery.md), [Presets and egress](presets-and-egress.md)).
- `is_local_base_url()` classifies endpoints as `on-prem` or `off-prem` from the canonical `httpx2.URL` host alone (failing closed to `off-prem` on empty, malformed, schemeless, or non-HTTP(S) URLs and normalizing Unicode hostname separators identically to the HTTP client); runtime pre-flight resolves `panel` and `analysis_model` by precedence and fails closed on unknown presets, off-prem overrides under `local-only`, or proxy-capable HTTP clients before any outbound request or session write ([Presets and egress](presets-and-egress.md)).
- Managed API keys stay outside config files via `api_key_env` (while custom `ProviderDescriptor.headers` values serialize literally into `config.json`); `load_env_file()` parses single- and double-quoted values literally without clobbering existing process environment variables and warns on group/other-readable POSIX modes, while `safe_status()` and `safe_config_error()` omit secret values, `api_key_env` names, and header values ([Secrets and redaction](secrets-and-redaction.md)).

## Where to change it

| Change | Start in |
|---|---|
| Config schemas, defaults, discovery precedence, `expand_user_path()`, or retired-field stripping | `orchestrator/settings.py` |
| Preset validation, `is_local_base_url()` egress rules, or runtime pre-flight enforcement | `orchestrator/settings.py`, `orchestrator/panel.py` |
| `.env` parsing, POSIX permission warnings, `safe_status()`, or `safe_config_error()` | `orchestrator/settings.py` |
| Example configuration or secrets templates | `config/imladris.example.yaml`, `.env.example` |

## Source and verification

| Behavior | Implementation | Tests |
|---|---|---|
| [Schema and discovery](schema-and-discovery.md) | `orchestrator/settings.py`, `config/imladris.example.yaml` | `orchestrator/tests/test_config.py`, `orchestrator/tests/test_engine.py`, `orchestrator/tests/test_resilience.py` |
| [Presets and egress](presets-and-egress.md) | `orchestrator/settings.py`, `orchestrator/panel.py` | `orchestrator/tests/test_config.py`, `orchestrator/tests/test_panel.py`, `orchestrator/tests/test_mcp.py`, `orchestrator/tests/test_cli_app.py` |
| [Secrets and redaction](secrets-and-redaction.md) | `orchestrator/settings.py`, `.env.example` | `orchestrator/tests/test_config.py`, `orchestrator/tests/test_mcp.py`, `orchestrator/tests/test_cli_app.py` |

## Outcomes to preserve

| Outcome | How to check it | Proving test |
|---|---|---|
| JSON and YAML configs load to identical models | Load equivalent `.json` and `.yaml` files with `load_config()` and compare `model_dump()` | `test_json_and_yaml_load_identically` |
| `~` expands against `HOME` across explicit paths, `IMLADRIS_CONFIG`, default configs, and `.env` | Set `HOME` to a temporary directory and load `~/...` config and env paths | `test_load_config_expands_tilde_in_imladris_config_env`, `test_load_config_expands_tilde_in_explicit_path_and_default_home`, `test_load_env_file_expands_tilde_path_and_default_home` |
| Unknown keys fail validation while retired curator/anonymization keys strip with a warning | Load configs containing unknown keys versus retired `curator`, `curation_model`, `anonymize`, `include_raw`, and `curation` keys | `test_config_dtos_forbid_unknown_keys`, `test_unknown_top_level_config_key_errors_after_strip`, `test_legacy_curator_config_loads_with_removed_fields_stripped` |
| Invalid provider IDs, roles, numeric bounds, endpoint URLs, blank/invalid `api_key_env` names, budget ratios, missing secrets, and unknown default presets fail fast | Validate `Defaults`, `ProviderDescriptor`, `Price`, and `ImladrisConfig` against each invalid state | `test_duplicate_ids_rejected`, `test_analysis_model_must_be_judge_capable`, `test_defaults_rejects_budget_warning_ratio_at_or_above_error_ratio`, `test_missing_env_var_fails_fast`, `test_unknown_defaults_preset_rejected`, `test_empty_default_preset_is_rejected`, `test_config_models_enforce_numeric_bounds`, `test_is_local_base_url_fails_closed_on_invalid_urls_and_provider_rejects_bad_base_url`, `test_provider_rejects_blank_or_invalid_api_key_env` |
| Missing explicit config paths and missing non-empty `IMLADRIS_CONFIG` fail closed without falling back to default files | Call `load_config(missing)` and `load_config()` with missing `IMLADRIS_CONFIG` while `./imladris.json` and `~/.imladris/config.json` exist | `test_load_config_fails_closed_when_explicit_path_or_env_is_missing`, `orchestrator/tests/test_cli_config_ops.py::test_load_draft_keeps_explicit_missing_imladris_config_without_fallback` |
| Keyless remote providers and unmatched pricing keys warn without failing while keyless local providers stay quiet | Validate configs with keyless remote/local URLs and an unknown pricing key | `test_keyless_remote_provider_warns`, `test_keyless_local_provider_does_not_warn`, `test_unknown_pricing_key_warns` |
| `local-only` rejects off-prem panel or judge providers (including Unicode-separator and trailing-dot absolute hostnames) at load time and runtime before outbound calls or session writes | Validate `local-only` configs and run `run_deliberation()` with unknown presets and remote overrides | `orchestrator/tests/test_config.py::test_local_only_preset_rejects_remote_panel_provider`, `orchestrator/tests/test_config.py::test_local_only_preset_rejects_remote_analysis_judge`, `orchestrator/tests/test_config.py::test_unicode_separator_hostname_classifies_off_prem_and_rejected_by_local_only`, `orchestrator/tests/test_config.py::test_trailing_dot_absolute_hostname_classifies_off_prem_and_rejected_by_local_only`, `orchestrator/tests/test_panel.py::test_unknown_preset_fails_closed_with_zero_outbound_hits_and_no_session_mutation`, `orchestrator/tests/test_panel.py::test_local_only_rejects_remote_panel_override_before_session_mutation`, `orchestrator/tests/test_panel.py::test_local_only_rejects_inherited_remote_default_judge_before_session_mutation`, `orchestrator/tests/test_panel.py::test_local_only_rejects_unicode_separator_remote_url_with_zero_transport_calls`, `orchestrator/tests/test_panel.py::test_local_only_rejects_trailing_dot_remote_url_with_zero_transport_calls` |
| `local-only` bypasses proxy environment variables and rejects proxy-capable injected HTTP clients | Run `local-only` with `HTTP_PROXY` set and with proxy-enabled clients | `orchestrator/tests/test_panel.py::test_local_only_bypasses_environment_http_proxy`, `orchestrator/tests/test_panel.py::test_local_only_rejects_proxy_capable_injected_clients_without_mutating_session`, `orchestrator/tests/test_mcp.py::test_lifespan_local_only_uses_direct_no_proxy_client` |
| `.env` loading preserves process env vars, unwraps quotes literally, and detects permissive POSIX modes | Load `.env` with comments, `export`, backslashes, and pre-set vars; test mode bitmask | `orchestrator/tests/test_config.py::test_env_loader_sets_unset_without_overriding`, `orchestrator/tests/test_config.py::test_parse_env_file_handles_legacy_backslashes_and_quotes`, `orchestrator/tests/test_config.py::test_env_permission_mode_classification` |
| `safe_status()` and `safe_config_error()` never leak secrets, `api_key_env` names, or header values and make no network calls | Inspect `safe_status()`, `imladris_status`, `imladris`, and `imladris doctor` outputs with secrets and custom headers | `orchestrator/tests/test_config.py::test_safe_status_hides_secret_names`, `orchestrator/tests/test_config.py::test_safe_status_redacts_header_values`, `orchestrator/tests/test_config.py::test_status_makes_no_network_calls`, `orchestrator/tests/test_mcp.py::test_config_load_error_does_not_leak_secrets`, `orchestrator/tests/test_mcp.py::test_status_config_load_error_does_not_leak_secrets`, `orchestrator/tests/test_cli_app.py::test_doctor_sanitizes_validation_errors_and_never_leaks_headers_or_env_names` |

## Surface

Configuration has no entry point of its own; [Deliberation](../deliberation/README.md#surface) lists `imladris` and `imladris_status`, and [Configurator](../configurator/README.md#surface) lists `imladris` and `imladris doctor` that reach it.

## Architectural decisions

- [Fail-Closed Presets and URL-Based Local-Only Enforcement](../../adr/0002-fail-closed-presets-and-local-only-enforcement.md)
- [Env-Only Secrets, Literal Dotenv Parsing, and Non-Secret Redaction](../../adr/0400-env-only-secrets-and-literal-dotenv-parsing.md)
- [Auto-Strip Retired Curator and Anonymization Config Fields on Load](../../adr/0401-legacy-curator-config-auto-stripping.md)

## Topics

- [Schema and discovery](schema-and-discovery.md): Config models, `extra="forbid"`, JSON/YAML discovery precedence with `HOME`-aware `~` expansion, validation rules, warnings, retired-field stripping, and `config/imladris.example.yaml`.
- [Presets and egress](presets-and-egress.md): Named preset validation, `panel` and `analysis_model` resolution precedence, `is_local_base_url()` egress classification, and fail-closed `local-only` runtime enforcement.
- [Secrets and redaction](secrets-and-redaction.md): Env-only `api_key_env` credentials, literal `.env` parsing and non-clobbering loading, POSIX `0600` warnings, `safe_status()` redaction, and `safe_config_error()` sanitization.
