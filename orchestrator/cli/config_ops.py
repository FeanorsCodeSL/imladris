"""Pure config loading, mutation, and persistence helpers for the configurator TUI."""

from __future__ import annotations

import json
import os
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from orchestrator.cli.secrets import (
    DEFAULT_ENV_PATH,
    expand_user_path,
    render_env_text,
    validate_env_entries,
    write_env,
)
from orchestrator.settings import (
    Defaults,
    ImladrisConfig,
    Preset,
    Price,
    ProviderDescriptor,
    _strip_legacy_config,
    is_local_base_url,
    parse_env_file,
)

DEFAULT_DRAFT_TARGET = "~/.imladris/config.json"
COUNCIL_PRESET = "council"
LOCAL_ONLY_PRESET = "local-only"
_UNCHANGED = object()
_MISSING = object()


@dataclass(frozen=True)
class ParseError:
    location: str
    message: str
    raw: Any = None


@dataclass(frozen=True)
class Issue:
    label: str
    action: str


@dataclass
class Draft:
    source_path: Path
    env_path: Path
    providers: list[ProviderDescriptor] = field(default_factory=list)
    defaults: Defaults = field(default_factory=Defaults)
    presets: dict[str, Preset] = field(default_factory=dict)
    pricing: dict[str, Price] = field(default_factory=dict)
    token_present: dict[str, bool] = field(default_factory=dict)
    parse_errors: list[ParseError] = field(default_factory=list)
    full_validation_error: str | None = None
    source_explicit: bool = False
    source_path_invalid: bool = False

    def to_config(self) -> ImladrisConfig:
        if self.parse_errors:
            raise ValueError("cannot modify a config with malformed records")
        staged = _stage_environment(_validation_stage_values(env_path=self.env_path))
        try:
            return ImladrisConfig.model_validate(
                _config_data(self.defaults, self.providers, self.presets, self.pricing)
            )
        except Exception as exc:
            raise ValueError(_validation_message(exc)) from exc
        finally:
            _restore_environment(staged)


@dataclass(frozen=True)
class TokenUpdate:
    changes: dict[str, str]
    prune_env_keys: tuple[str, ...] = ()


ConfigSource = ImladrisConfig | Draft | None


def _default_target_path() -> Path:
    return expand_user_path(DEFAULT_DRAFT_TARGET)


def default_env_path(home: str | Path | None = None) -> Path:
    if home is not None:
        return expand_user_path(home) / ".imladris/.env"
    return expand_user_path(DEFAULT_ENV_PATH)


def _validation_message(exc: Exception) -> str:
    if isinstance(exc, ValidationError) and exc.errors():
        err = exc.errors()[0]
        loc = ".".join(str(part) for part in err.get("loc", ()))
        message = str(err.get("msg", exc))
        return f"{loc}: {message}" if loc else message
    return str(exc)


def _parse_env_file(path: str | Path = DEFAULT_ENV_PATH) -> dict[str, str]:
    return parse_env_file(path)


def _env_key_id(key: str) -> str:
    return key.upper() if os.name == "nt" else key


def _merge_env_sources(env_file_values: dict[str, str]) -> dict[str, str]:
    merged_by_id: dict[str, tuple[str, str]] = {}
    for key, value in env_file_values.items():
        key_id = _env_key_id(key)
        if key_id not in merged_by_id:
            merged_by_id[key_id] = (key, value)
    for key, value in os.environ.items():
        merged_by_id[_env_key_id(key)] = (key, value)
    return {key: value for key, value in merged_by_id.values()}


def _loaded_env(path: str | Path = DEFAULT_ENV_PATH) -> dict[str, str]:
    return _merge_env_sources(_parse_env_file(path))


def loaded_env_values(path: str | Path = DEFAULT_ENV_PATH) -> dict[str, str]:
    """Return env-file values overlaid by the current process environment."""
    return _loaded_env(path)


def _mapping_lookup(mapping: dict[str, str], key: str) -> str | None:
    if key in mapping:
        return mapping[key]
    if os.name != "nt":
        return None
    target = _env_key_id(key)
    for candidate_key, candidate_val in mapping.items():
        if _env_key_id(candidate_key) == target:
            return candidate_val
    return None


def lookup_env_value(mapping: dict[str, str], key: str) -> str | None:
    """Look up an environment variable using platform-consistent key identity."""
    return _mapping_lookup(mapping, key)


def _stage_environment(values: dict[str, str]) -> dict[str, tuple[str, str | object]]:
    previous: dict[str, tuple[str, str | object]] = {}
    for key in values:
        key_id = _env_key_id(key)
        if key_id not in previous:
            previous[key_id] = (key, os.environ.get(key, _MISSING))
    try:
        for key, value in values.items():
            os.environ[key] = value
    except Exception:
        _restore_environment(previous)
        raise
    return previous


def _restore_environment(previous: dict[str, tuple[str, str | object]]) -> None:
    for key, value in previous.values():
        if value is _MISSING:
            os.environ.pop(key, None)
        else:
            os.environ[key] = str(value)


def _validation_stage_values(
    token_changes: dict[str, str] | None = None,
    *,
    env_path: str | Path = DEFAULT_ENV_PATH,
) -> dict[str, str]:
    existing_env_ids = {_env_key_id(key) for key in os.environ}
    staged_by_id: dict[str, tuple[str, str]] = {}
    for key, value in _parse_env_file(env_path).items():
        key_id = _env_key_id(key)
        if key_id not in existing_env_ids and key_id not in staged_by_id:
            staged_by_id[key_id] = (key, value)
    for key, value in (token_changes or {}).items():
        if key and value:
            staged_by_id[_env_key_id(key)] = (key, value)
    return {key: value for key, value in staged_by_id.values()}


def _env_lookup(env_file_values: dict[str, str], key: str) -> str | None:
    if os.name != "nt":
        if key in os.environ:
            return os.environ[key]
        return env_file_values.get(key)
    target = _env_key_id(key)
    for env_key, env_val in os.environ.items():
        if _env_key_id(env_key) == target:
            return env_val
    for file_key, file_val in env_file_values.items():
        if _env_key_id(file_key) == target:
            return file_val
    return None


def _resolve_draft_path(
    path: str | Path | None,
    *,
    env_config: str | None = None,
) -> tuple[Path, list[ParseError], bool, bool]:
    if path is not None:
        raw_path = os.fspath(path)
        if not raw_path.strip():
            return (
                _default_target_path(),
                [ParseError("config", "explicit config path must not be blank")],
                True,
                True,
            )
        return expand_user_path(raw_path), [], True, False

    raw_env = os.environ.get("IMLADRIS_CONFIG") if env_config is None else env_config
    if raw_env:
        if not raw_env.strip():
            return (
                _default_target_path(),
                [ParseError("config", "IMLADRIS_CONFIG must not be whitespace-only")],
                True,
                True,
            )
        return expand_user_path(raw_env), [], True, False

    for candidate in (
        "./imladris.json",
        "./imladris.yaml",
        "./imladris.yml",
        DEFAULT_DRAFT_TARGET,
        "~/.imladris/config.yaml",
        "~/.imladris/config.yml",
    ):
        resolved = expand_user_path(candidate)
        if resolved.exists():
            return resolved, [], False, False
    return _default_target_path(), [], False, False


def _read_config_data(path: Path) -> tuple[dict[str, Any], list[ParseError]]:
    if not path.exists():
        return {}, []
    try:
        text = path.read_text(encoding="utf-8")
        if path.suffix.lower() == ".json":
            data = json.loads(text) if text.strip() else {}
        else:
            data = yaml.safe_load(text) or {}
    except Exception as exc:
        return {}, [ParseError("config", _validation_message(exc))]
    if not isinstance(data, dict):
        return {}, [ParseError("config", "config root must be a mapping", data)]
    return _strip_legacy_config(data), []


def _parse_providers(data: dict[str, Any], errors: list[ParseError]) -> list[ProviderDescriptor]:
    raw_providers = data.get("providers", [])
    if raw_providers is None:
        raw_providers = []
    if not isinstance(raw_providers, list):
        errors.append(ParseError("providers", "providers must be a list", raw_providers))
        return []

    providers: list[ProviderDescriptor] = []
    for index, raw in enumerate(raw_providers):
        if not isinstance(raw, dict):
            errors.append(ParseError(f"providers[{index}]", "provider row must be a mapping", raw))
            continue
        try:
            providers.append(ProviderDescriptor.model_validate(raw))
        except ValidationError as exc:
            errors.append(ParseError(f"providers[{index}]", _validation_message(exc), raw))
    return providers


def _parse_defaults(data: dict[str, Any], errors: list[ParseError]) -> Defaults:
    raw_defaults = data.get("defaults", {})
    if raw_defaults is None:
        raw_defaults = {}
    try:
        return Defaults.model_validate(raw_defaults)
    except ValidationError as exc:
        errors.append(ParseError("defaults", _validation_message(exc), raw_defaults))
        return Defaults()


def _parse_presets(data: dict[str, Any], errors: list[ParseError]) -> dict[str, Preset]:
    raw_presets = data.get("presets", {})
    if raw_presets is None:
        raw_presets = {}
    if not isinstance(raw_presets, dict):
        errors.append(ParseError("presets", "presets must be a mapping", raw_presets))
        return {}

    presets: dict[str, Preset] = {}
    for name, raw in raw_presets.items():
        try:
            presets[str(name)] = Preset.model_validate(raw)
        except ValidationError as exc:
            errors.append(ParseError(f"presets.{name}", _validation_message(exc), raw))
    return presets


def _parse_pricing(data: dict[str, Any], errors: list[ParseError]) -> dict[str, Price]:
    raw_pricing = data.get("pricing", {})
    if raw_pricing is None:
        raw_pricing = {}
    if not isinstance(raw_pricing, dict):
        errors.append(ParseError("pricing", "pricing must be a mapping", raw_pricing))
        return {}

    pricing: dict[str, Price] = {}
    for name, raw in raw_pricing.items():
        try:
            pricing[str(name)] = Price.model_validate(raw)
        except ValidationError as exc:
            errors.append(ParseError(f"pricing.{name}", _validation_message(exc), raw))
    return pricing


def _config_data(
    defaults: Defaults,
    providers: list[ProviderDescriptor],
    presets: dict[str, Preset],
    pricing: dict[str, Price],
) -> dict[str, Any]:
    return {
        "defaults": defaults.model_dump(exclude_none=True),
        "providers": [p.model_dump(exclude_none=True) for p in providers],
        "presets": {name: preset.model_dump(exclude_none=True) for name, preset in presets.items()},
        "pricing": {name: price.model_dump(by_alias=True) for name, price in pricing.items()},
    }


def _role_error(
    enabled: dict[str, ProviderDescriptor], provider_id: str | None, role: str, where: str
) -> str | None:
    if provider_id is None:
        return None
    provider = enabled.get(provider_id)
    if provider is None or role not in provider.roles:
        return f"{where} must reference an enabled provider with the '{role}' role: {provider_id!r}"
    return None


def _preset_error(name: str, preset: Preset, enabled: dict[str, ProviderDescriptor]) -> str | None:
    if not preset.panel:
        return f"preset {name} has empty panel"
    if len(preset.panel) > 8:
        return f"preset {name} panel exceeds 8 members"
    if len(preset.panel) != len(set(preset.panel)):
        return f"preset {name} panel contains duplicate providers"
    unknown = [provider_id for provider_id in preset.panel if provider_id not in enabled]
    if unknown:
        return f"preset {name} references unknown providers: {unknown}"
    non_panel = [
        provider_id for provider_id in preset.panel if "panel" not in enabled[provider_id].roles
    ]
    if non_panel:
        return f"preset {name} references non-panel providers: {non_panel}"
    if error := _role_error(enabled, preset.analysis, "judge", f"preset {name} analysis"):
        return error
    if name == LOCAL_ONLY_PRESET:
        remote_panel = [
            provider_id
            for provider_id in preset.panel
            if not is_local_base_url(enabled[provider_id].base_url)
        ]
        if remote_panel:
            return f"preset local-only references non-local panel providers: {remote_panel}"
        if preset.analysis is not None and not is_local_base_url(enabled[preset.analysis].base_url):
            return f"preset local-only analysis references non-local provider: {preset.analysis!r}"
    return None


def _full_validation_error_for_draft(
    providers: list[ProviderDescriptor],
    defaults: Defaults,
    presets: dict[str, Preset],
    loaded_env: dict[str, str],
) -> str | None:
    ids = [p.id for p in providers]
    if len(ids) != len(set(ids)):
        return "provider ids must be unique"

    enabled = {p.id: p for p in providers if p.enabled}
    if not enabled:
        return "at least one provider must be enabled"

    for provider in enabled.values():
        if provider.api_key_env and not _mapping_lookup(loaded_env, provider.api_key_env):
            return f"missing environment variable {provider.api_key_env} for provider {provider.id}"

    if error := _role_error(enabled, defaults.analysis_model, "judge", "defaults.analysis_model"):
        return error
    if defaults.preset is not None and defaults.preset not in presets:
        return f"defaults.preset references unknown preset: {defaults.preset!r}"
    for name, preset in presets.items():
        if error := _preset_error(name, preset, enabled):
            return error

    return None


def load_draft(
    path: str | Path | None = None,
    *,
    env_path: str | Path | None = None,
) -> Draft:
    """Load config rows without requiring full config validity."""
    resolved_env_path = default_env_path() if env_path is None else expand_user_path(env_path)
    env_file_values = _parse_env_file(resolved_env_path)
    loaded_env = _merge_env_sources(env_file_values)
    source_path, path_errors, source_explicit, source_path_invalid = _resolve_draft_path(
        path,
        env_config=_env_lookup(env_file_values, "IMLADRIS_CONFIG") or "",
    )
    if path_errors:
        return Draft(
            source_path=source_path,
            env_path=resolved_env_path,
            parse_errors=path_errors,
            source_explicit=source_explicit,
            source_path_invalid=source_path_invalid,
        )
    data, parse_errors = _read_config_data(source_path)
    providers = _parse_providers(data, parse_errors)
    defaults = _parse_defaults(data, parse_errors)
    presets = _parse_presets(data, parse_errors)
    pricing = _parse_pricing(data, parse_errors)

    token_present = {
        p.api_key_env: bool(_env_lookup(env_file_values, p.api_key_env))
        for p in providers
        if p.api_key_env
    }

    full_validation_error = None
    if source_path.exists() and not parse_errors:
        full_validation_error = _full_validation_error_for_draft(
            providers, defaults, presets, loaded_env
        )

    return Draft(
        source_path=source_path,
        env_path=resolved_env_path,
        providers=providers,
        defaults=defaults,
        presets=presets,
        pricing=pricing,
        token_present=token_present,
        parse_errors=parse_errors,
        full_validation_error=full_validation_error,
        source_explicit=source_explicit,
        source_path_invalid=source_path_invalid,
    )


def compute_issues(
    draft: Draft,
    harness_status: dict[str, bool] | None = None,
    *,
    include_env_names: bool = True,
) -> list[Issue]:
    issues: list[Issue] = []
    enabled = {p.id: p for p in draft.providers if p.enabled}

    if not draft.providers:
        issues.append(Issue("No council members", "Add member"))

    judge_id = draft.defaults.analysis_model
    judge = enabled.get(judge_id) if judge_id else None
    if judge is None or "judge" not in judge.roles:
        issues.append(Issue("Judge: not assigned", "Reassign roles"))

    if not any(p.enabled and "panel" in p.roles for p in draft.providers):
        issues.append(Issue("No enabled panel member", "Reassign roles"))

    for provider in draft.providers:
        if (
            provider.enabled
            and provider.api_key_env
            and not draft.token_present.get(provider.api_key_env, False)
        ):
            label = (
                f"{provider.id}: token not set ({provider.api_key_env})"
                if include_env_names
                else f"{provider.id}: token not set"
            )
            issues.append(Issue(label, "Edit member"))

    for error in draft.parse_errors:
        label = (
            f"Malformed {error.location}: {error.message}"
            if include_env_names
            else f"Malformed {error.location}"
        )
        issues.append(Issue(label, "Manual config repair"))

    if draft.full_validation_error:
        label = (
            f"Invalid config: {draft.full_validation_error}"
            if include_env_names
            else "Invalid config (run `imladris` to inspect and repair)"
        )
        issues.append(Issue(label, "Manual config repair"))

    if harness_status is not None and not any(harness_status.values()):
        issues.append(Issue("No harness wired", "Wire harnesses"))

    return issues


def _provider_to_data(provider: ProviderDescriptor | dict[str, Any]) -> dict[str, Any]:
    if isinstance(provider, ProviderDescriptor):
        return provider.model_dump(exclude_none=True)
    try:
        return ProviderDescriptor.model_validate(provider).model_dump(exclude_none=True)
    except ValidationError as exc:
        raise ValueError(_validation_message(exc)) from exc


def _data_from_source(source: ConfigSource) -> dict[str, Any]:
    if source is None:
        return _config_data(Defaults(), [], {}, {})
    if isinstance(source, Draft):
        if source.parse_errors:
            raise ValueError("cannot modify a config with malformed records")
        return _config_data(source.defaults, source.providers, source.presets, source.pricing)
    return source.model_dump(by_alias=True, exclude_none=True)


def _dedupe_roles(roles: list[str]) -> list[str]:
    return list(dict.fromkeys(roles))


def _roles(provider: dict[str, Any]) -> list[str]:
    raw_roles = provider.get("roles") or []
    return [str(role) for role in raw_roles]


def _set_roles(provider: dict[str, Any], roles: list[str]) -> None:
    provider["roles"] = _dedupe_roles(roles)


def _find_provider_data(data: dict[str, Any], provider_id: str) -> dict[str, Any]:
    for provider in data["providers"]:
        if provider.get("id") == provider_id:
            return provider
    raise ValueError(f"unknown provider: {provider_id}")


def _replace_preset_id(preset: dict[str, Any], old_id: str, new_id: str) -> None:
    panel = preset.get("panel") or []
    preset["panel"] = [new_id if item == old_id else item for item in panel]
    if preset.get("analysis") == old_id:
        preset["analysis"] = new_id


def _remove_preset_id(preset: dict[str, Any], provider_id: str) -> None:
    preset["panel"] = [item for item in preset.get("panel") or [] if item != provider_id]
    if preset.get("analysis") == provider_id:
        preset["analysis"] = None


def _preset_to_data(preset: Any) -> dict[str, Any]:
    if isinstance(preset, Preset):
        return preset.model_dump(exclude_none=True)
    if isinstance(preset, dict):
        return dict(preset)
    return {}


def _preset_valid(preset: dict[str, Any], enabled: dict[str, dict[str, Any]]) -> bool:
    panel = preset.get("panel") or []
    if not panel or len(panel) > 8 or len(panel) != len(set(panel)):
        return False
    if any(pid not in enabled or "panel" not in _roles(enabled[pid]) for pid in panel):
        return False

    analysis = preset.get("analysis")
    if analysis is not None:
        provider = enabled.get(analysis)
        if provider is None or "judge" not in _roles(provider):
            return False

    return True


def _carryover_presets(
    existing: dict[str, Any], enabled: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    presets: dict[str, dict[str, Any]] = {}
    for name, raw_preset in existing.items():
        if name in {COUNCIL_PRESET, LOCAL_ONLY_PRESET}:
            continue
        preset = _preset_to_data(raw_preset)
        if _preset_valid(preset, enabled):
            presets[str(name)] = preset
    return presets


def _local_role_holder(
    enabled: dict[str, dict[str, Any]], provider_id: str | None, role: str
) -> bool:
    if provider_id is None:
        return False
    provider = enabled.get(provider_id)
    return bool(
        provider
        and role in _roles(provider)
        and is_local_base_url(str(provider.get("base_url") or ""))
    )


def _regenerate_presets_data(data: dict[str, Any]) -> None:
    defaults = data.setdefault("defaults", {})
    providers = data.setdefault("providers", [])
    enabled = {p["id"]: p for p in providers if p.get("enabled", True) and p.get("id")}
    presets = _carryover_presets(data.get("presets") or {}, enabled)

    panel = [p["id"] for p in providers if p.get("enabled", True) and "panel" in _roles(p)]
    analysis = defaults.get("analysis_model")
    if panel:
        presets[COUNCIL_PRESET] = {
            "panel": panel,
            "analysis": analysis,
        }

    local_panel = [
        p["id"]
        for p in providers
        if p.get("enabled", True)
        and "panel" in _roles(p)
        and is_local_base_url(str(p.get("base_url") or ""))
    ]
    if local_panel and (analysis is None or _local_role_holder(enabled, analysis, "judge")):
        presets[LOCAL_ONLY_PRESET] = {
            "panel": local_panel,
            "analysis": analysis,
        }

    default_preset = defaults.get("preset")
    if default_preset not in presets:
        if default_preset == LOCAL_ONLY_PRESET:
            raise ValueError(
                "cannot remove or invalidate 'local-only' while defaults.preset is 'local-only'; "
                "change defaults.preset first"
            )
        defaults["preset"] = COUNCIL_PRESET if COUNCIL_PRESET in presets else None

    data["presets"] = presets


def _assert_config_ops_invariants(config: ImladrisConfig) -> None:
    enabled = {p.id: p for p in config.providers if p.enabled}
    if not any("panel" in p.roles for p in enabled.values()):
        raise ValueError("at least one enabled panel member is required")

    judges = [p.id for p in enabled.values() if "judge" in p.roles]
    if len(judges) > 1:
        raise ValueError("at most one judge may be assigned")
    if config.defaults.analysis_model is None:
        if judges:
            raise ValueError("judge role must be cleared when defaults.analysis_model is empty")
    elif judges != [config.defaults.analysis_model]:
        raise ValueError("defaults.analysis_model must match the assigned judge role")


def _validate_mutation_data(
    data: dict[str, Any],
    *,
    token_changes: dict[str, str] | None = None,
    env_path: str | Path = DEFAULT_ENV_PATH,
) -> ImladrisConfig:
    staged = _stage_environment(_validation_stage_values(token_changes, env_path=env_path))
    try:
        try:
            config = ImladrisConfig.model_validate(data)
        except Exception as exc:
            raise ValueError(_validation_message(exc)) from exc
        _assert_config_ops_invariants(config)
        return config
    finally:
        _restore_environment(staged)


def _source_env_path(source: ConfigSource, env_path: str | Path | None = None) -> str | Path:
    if env_path is not None:
        return env_path
    return source.env_path if isinstance(source, Draft) else DEFAULT_ENV_PATH


def update_defaults(source: ConfigSource, **changes: Any) -> ImladrisConfig:
    data = _data_from_source(source)
    defaults = dict(data.get("defaults") or {})
    defaults.update(changes)
    data["defaults"] = defaults
    return _validate_mutation_data(data, env_path=_source_env_path(source))


def _finalize_mutation(
    data: dict[str, Any],
    *,
    token_changes: dict[str, str] | None = None,
    env_path: str | Path = DEFAULT_ENV_PATH,
) -> ImladrisConfig:
    _regenerate_presets_data(data)
    return _validate_mutation_data(data, token_changes=token_changes, env_path=env_path)


def regenerate_presets(
    config: ConfigSource,
    *,
    env_path: str | Path | None = None,
) -> ImladrisConfig:
    data = _data_from_source(config)
    return _finalize_mutation(data, env_path=_source_env_path(config, env_path))


def add_member(
    config: ConfigSource,
    member: ProviderDescriptor | dict[str, Any],
    *,
    token_changes: dict[str, str] | None = None,
    env_path: str | Path | None = None,
) -> ImladrisConfig:
    data = _data_from_source(config)
    member_data = _provider_to_data(member)
    member_id = member_data["id"]
    if any(provider.get("id") == member_id for provider in data["providers"]):
        raise ValueError(f"provider id already exists: {member_id}")

    member_roles = _roles(member_data) or ["panel"]
    _set_roles(member_data, member_roles)
    if "judge" in member_roles:
        for provider in data["providers"]:
            _set_roles(provider, [role for role in _roles(provider) if role != "judge"])
        data["defaults"]["analysis_model"] = member_id

    data["providers"].append(member_data)
    return _finalize_mutation(
        data,
        token_changes=token_changes,
        env_path=_source_env_path(config, env_path),
    )


def _rename_member_references(data: dict[str, Any], old_id: str, new_id: str) -> None:
    if data["defaults"].get("analysis_model") == old_id:
        data["defaults"]["analysis_model"] = new_id
    for preset in (data.get("presets") or {}).values():
        _replace_preset_id(preset, old_id, new_id)


def _disable_member(data: dict[str, Any], provider: dict[str, Any], new_id: str) -> None:
    if data["defaults"].get("analysis_model") == new_id:
        data["defaults"]["analysis_model"] = None
    _set_roles(provider, [role for role in _roles(provider) if role != "judge"])


def _apply_member_role_changes(data: dict[str, Any], provider: dict[str, Any], new_id: str) -> None:
    roles = _roles(provider)
    if "judge" in roles:
        for item in data["providers"]:
            if item is not provider:
                _set_roles(item, [role for role in _roles(item) if role != "judge"])
        data["defaults"]["analysis_model"] = new_id
    elif data["defaults"].get("analysis_model") == new_id:
        data["defaults"]["analysis_model"] = None


def update_member(
    config: ConfigSource,
    provider_id: str,
    *,
    token_changes: dict[str, str] | None = None,
    env_path: str | Path | None = None,
    **changes: Any,
) -> ImladrisConfig:
    data = _data_from_source(config)
    provider = _find_provider_data(data, provider_id)
    old_id = str(provider["id"])
    updated = dict(provider)
    updated.update(changes)
    updated = _provider_to_data(updated)
    new_id = str(updated["id"])

    if old_id != new_id and any(
        item.get("id") == new_id for item in data["providers"] if item is not provider
    ):
        raise ValueError(f"provider id already exists: {new_id}")

    provider.clear()
    provider.update(updated)

    if old_id != new_id:
        _rename_member_references(data, old_id, new_id)
    if not provider.get("enabled", True):
        _disable_member(data, provider, new_id)
    if "roles" in changes:
        _apply_member_role_changes(data, provider, new_id)

    return _finalize_mutation(
        data,
        token_changes=token_changes,
        env_path=_source_env_path(config, env_path),
    )


def delete_member(
    config: ConfigSource,
    provider_id: str,
    *,
    env_path: str | Path | None = None,
) -> ImladrisConfig:
    data = _data_from_source(config)
    provider = _find_provider_data(data, provider_id)
    enabled_panel = [
        item for item in data["providers"] if item.get("enabled", True) and "panel" in _roles(item)
    ]
    if provider.get("enabled", True) and "panel" in _roles(provider) and len(enabled_panel) == 1:
        raise ValueError("cannot delete the last enabled panel member")

    data["providers"] = [item for item in data["providers"] if item.get("id") != provider_id]
    if data["defaults"].get("analysis_model") == provider_id:
        data["defaults"]["analysis_model"] = None
    for preset in (data.get("presets") or {}).values():
        _remove_preset_id(preset, provider_id)

    return _finalize_mutation(data, env_path=_source_env_path(config, env_path))


def set_judge(
    config: ConfigSource,
    provider_id: str | None,
    *,
    env_path: str | Path | None = None,
) -> ImladrisConfig:
    data = _data_from_source(config)
    if provider_id is not None:
        provider = _find_provider_data(data, provider_id)
        if not provider.get("enabled", True):
            raise ValueError(f"judge must be an enabled provider: {provider_id}")
    else:
        provider = None

    for item in data["providers"]:
        _set_roles(item, [role for role in _roles(item) if role != "judge"])
    data["defaults"]["analysis_model"] = provider_id
    if provider is not None:
        _set_roles(provider, [*_roles(provider), "judge"])
    return _finalize_mutation(data, env_path=_source_env_path(config, env_path))


def set_panel(
    config: ConfigSource,
    provider_id: str,
    enabled: bool,
    *,
    env_path: str | Path | None = None,
) -> ImladrisConfig:
    data = _data_from_source(config)
    provider = _find_provider_data(data, provider_id)
    roles = [role for role in _roles(provider) if role != "panel"]
    if enabled:
        roles.insert(0, "panel")
    _set_roles(provider, roles)
    return _finalize_mutation(data, env_path=_source_env_path(config, env_path))


def set_roles(
    config: ConfigSource,
    *,
    judge_id: str | None,
    panel_ids: Collection[str],
    env_path: str | Path | None = None,
) -> ImladrisConfig:
    data = _data_from_source(config)
    if judge_id is not None:
        judge_provider = _find_provider_data(data, judge_id)
        if not judge_provider.get("enabled", True):
            raise ValueError(f"judge must be an enabled provider: {judge_id}")
    else:
        judge_provider = None

    panel_set = set(panel_ids)
    for provider_id in panel_set:
        _find_provider_data(data, provider_id)

    for item in data["providers"]:
        roles = [role for role in _roles(item) if role not in {"panel", "judge"}]
        if item.get("id") in panel_set:
            roles.insert(0, "panel")
        if item is judge_provider:
            roles.append("judge")
        _set_roles(item, roles)

    data["defaults"]["analysis_model"] = judge_id
    return _finalize_mutation(data, env_path=_source_env_path(config, env_path))


def referenced_env_keys(config: ImladrisConfig | Draft) -> set[str]:
    return {p.api_key_env for p in config.providers if p.api_key_env}


def orphaned_env_keys(
    before: ImladrisConfig | Draft,
    after: ImladrisConfig | Draft,
    candidates: list[str] | tuple[str, ...] | set[str] | None = None,
) -> tuple[str, ...]:
    before_keys = referenced_env_keys(before)
    before_ids = {_env_key_id(key) for key in before_keys}
    after_ids = {_env_key_id(key) for key in referenced_env_keys(after)}
    candidate_keys = set(candidates) if candidates is not None else before_keys
    return tuple(
        sorted(key for key in candidate_keys if key and _env_key_id(key) in before_ids - after_ids)
    )


def _token_update_with_token(
    token: str, old_env: str | None, new_env: str | None | object
) -> TokenUpdate:
    if not new_env:
        raise ValueError("api_key_env is required when a token is provided")
    prune = [old_env] if (old_env and _env_key_id(str(new_env)) != _env_key_id(old_env)) else []
    return TokenUpdate(changes={str(new_env): token}, prune_env_keys=tuple(prune))


def _token_update_env_change(
    old_env: str | None,
    new_env: str | None | object,
    loaded_env: dict[str, str] | None,
    *,
    env_path: str | Path = DEFAULT_ENV_PATH,
) -> TokenUpdate:
    changes: dict[str, str] = {}
    if new_env:
        env = loaded_env if loaded_env is not None else _loaded_env(env_path)
        old_value = _mapping_lookup(env, old_env) if old_env else None
        if old_env and old_value:
            changes[str(new_env)] = old_value
        else:
            raise ValueError(f"token required for {new_env}")
    prune = (
        [old_env]
        if (old_env and (not new_env or _env_key_id(str(new_env)) != _env_key_id(old_env)))
        else []
    )
    return TokenUpdate(changes=changes, prune_env_keys=tuple(prune))


def plan_token_update(
    config: ImladrisConfig | Draft,
    provider_id: str,
    *,
    api_key_env: str | None | object = _UNCHANGED,
    token: str | None = None,
    loaded_env: dict[str, str] | None = None,
    env_path: str | Path | None = None,
) -> TokenUpdate:
    provider = next((p for p in config.providers if p.id == provider_id), None)
    if provider is None:
        raise ValueError(f"unknown provider: {provider_id}")

    old_env = provider.api_key_env
    new_env = old_env if api_key_env is _UNCHANGED else api_key_env

    if token:
        return _token_update_with_token(token, old_env, new_env)
    if new_env != old_env:
        return _token_update_env_change(
            old_env,
            new_env,
            loaded_env,
            env_path=_source_env_path(config, env_path),
        )
    return TokenUpdate(changes={}, prune_env_keys=())


def _snapshot_file(path: Path) -> bytes | None:
    return path.read_bytes() if path.exists() else None


def _restore_file_if_changed(path: Path, snapshot: bytes | None) -> None:
    try:
        if snapshot is None:
            if path.exists():
                path.unlink(missing_ok=True)
            return
        if path.exists() and path.read_bytes() == snapshot:
            return
        path.write_bytes(snapshot)
    except OSError:
        pass


def persist(
    config: ImladrisConfig,
    token_changes: dict[str, str],
    target_path: str | Path,
    prune_env_keys: list[str] | tuple[str, ...] | set[str] = (),
    *,
    env_path: str | Path = DEFAULT_ENV_PATH,
) -> Path:
    validate_env_entries(token_changes)
    token_values = {key: value for key, value in token_changes.items() if key and value}
    staged_values = _validation_stage_values(token_values, env_path=env_path)
    previous = _stage_environment(staged_values)
    try:
        try:
            validated = ImladrisConfig.model_validate(config.model_dump(by_alias=True))
            _assert_config_ops_invariants(validated)
        except Exception as exc:
            raise ValueError(_validation_message(exc)) from exc

        still_referenced_ids = {_env_key_id(key) for key in referenced_env_keys(validated)}
        token_ids = {_env_key_id(key) for key in token_values}
        effective_prune = [
            key
            for key in prune_env_keys
            if key
            and _env_key_id(key) not in still_referenced_ids
            and _env_key_id(key) not in token_ids
        ]
        render_env_text(token_values, env_path, prune_keys=effective_prune)

        from orchestrator.cli.config_writer import write_config

        resolved_target = expand_user_path(target_path)
        write_target = (
            resolved_target.resolve(strict=False)
            if resolved_target.is_symlink()
            else resolved_target
        )
        backup_target = resolved_target.with_suffix(resolved_target.suffix + ".bak")
        prior_target = _snapshot_file(write_target)
        prior_backup = _snapshot_file(backup_target)
        try:
            target = write_config(validated, resolved_target)
            write_env(token_values, env_path, prune_keys=effective_prune)
        except Exception:
            _restore_file_if_changed(write_target, prior_target)
            _restore_file_if_changed(backup_target, prior_backup)
            raise
    except Exception:
        _restore_environment(previous)
        raise

    for key in effective_prune:
        prior = previous.get(_env_key_id(key))
        if prior is not None and prior[1] is _MISSING:
            os.environ.pop(key, None)
    return target
