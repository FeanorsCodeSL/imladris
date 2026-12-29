from __future__ import annotations

import ipaddress
import json
import os
import re
import stat
import warnings
from copy import deepcopy
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx2
import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

Role = Literal["panel", "judge"]
ContextWindowSource = Literal["override", "endpoint", "modelsdev", "unknown"]

_HOST_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_HEX_LABEL_RE = re.compile(r"^0x[0-9a-f]+$")


def _has_valid_authority(netloc: str) -> bool:
    hostport = netloc.rsplit("@", 1)[-1]
    if not hostport:
        return False
    if hostport.startswith("["):
        if "]" not in hostport:
            return False
        _, rest = hostport.split("]", 1)
        if not rest:
            return True
        if not rest.startswith(":"):
            return False
        raw_port = rest[1:]
    else:
        if "[" in hostport or "]" in hostport:
            return False
        if ":" not in hostport:
            return True
        if hostport.count(":") > 1:
            return False
        raw_host, raw_port = hostport.split(":", 1)
        if not raw_host:
            return False
    if not raw_port:
        return True
    return raw_port.isascii() and raw_port.isdigit() and 1 <= int(raw_port) <= 65535


def _is_valid_dns_hostname(host: str) -> bool:
    if not host or len(host) > 253 or host.startswith(".") or ".." in host:
        return False
    labels = host.split(".")
    if not all(_HOST_LABEL_RE.fullmatch(label) for label in labels):
        return False
    last = labels[-1]
    return not (last.isdigit() or _HEX_LABEL_RE.fullmatch(last))


def _parse_http_base_url(base_url: str) -> tuple[str, str] | None:
    if (
        not isinstance(base_url, str)
        or not base_url
        or "\\" in base_url
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in base_url)
    ):
        return None
    try:
        split = urlsplit(base_url)
        split_scheme = split.scheme.lower()
        split_port = split.port
        split_host = split.hostname
    except ValueError:
        return None
    if (
        split_scheme not in {"http", "https"}
        or not split_host
        or not _has_valid_authority(split.netloc)
        or (split_port is not None and not (1 <= split_port <= 65535))
    ):
        return None
    try:
        parsed = httpx2.URL(base_url)
        raw_host = parsed.raw_host.decode("ascii").lower()
        port = parsed.port
    except (httpx2.InvalidURL, UnicodeDecodeError, ValueError):
        return None
    scheme = parsed.scheme.lower()
    if scheme != split_scheme or not raw_host:
        return None
    if port is not None and not (1 <= port <= 65535):
        return None
    try:
        ipaddress.ip_address(raw_host)
        return scheme, raw_host
    except ValueError:
        pass
    if ":" in raw_host or "[" in raw_host or "]" in raw_host:
        return None
    canonical = raw_host[:-1] if raw_host.endswith(".") else raw_host
    if not _is_valid_dns_hostname(canonical):
        return None
    return scheme, raw_host


def _is_valid_env_var_name(name: str) -> bool:
    return not (
        not name
        or "=" in name
        or "\x00" in name
        or name.startswith("#")
        or any(ch.isspace() for ch in name)
        or len(f"{name}x".splitlines()) > 1
    )


def is_local_base_url(base_url: str) -> bool:
    """True when ``base_url`` points at this host or the LAN (on-prem): loopback,
    a private IP, a single-label intranet hostname, or a ``.local``/``.internal``
    domain. Fails closed on malformed, schemeless, or non-HTTP(S) URLs. Used for
    sovereignty egress disclosure and the keyless-remote warning; never decides
    anything secret-related."""
    parsed = _parse_http_base_url(base_url)
    if parsed is None:
        return False
    _, host = parsed
    is_fqdn = host.endswith(".")
    canonical = host[:-1] if is_fqdn else host
    if canonical == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(canonical)
        return ip.is_loopback or ip.is_private
    except ValueError:
        pass
    if not is_fqdn and "." not in host:
        return True
    return canonical.endswith(".local") or canonical.endswith(".internal")


def expand_user_path(path: str | Path) -> Path:
    """Expand ``~`` with an explicit HOME override when one is present."""
    raw = os.fspath(path)
    if raw == "~":
        return Path(os.environ.get("HOME") or Path.home())
    if raw.startswith("~/") or raw.startswith("~\\"):
        home = os.environ.get("HOME")
        if home:
            return Path(home) / raw[2:].lstrip("/\\")
    return Path(path).expanduser()


class Defaults(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preset: str | None = None
    analysis_model: str | None = None
    timeout_s: float = Field(default=90, gt=0, allow_inf_nan=False)
    max_depth: int = Field(default=1, ge=1)
    max_tokens: int | None = Field(default=1024, ge=1)
    temperature: float = Field(default=0.2, ge=0, le=2, allow_inf_nan=False)
    budget_warning_ratio: float = Field(default=0.75, gt=0, lt=1)
    budget_error_ratio: float = Field(default=0.9, gt=0, le=1)
    session_max_turns: int = Field(default=12, ge=1)

    @model_validator(mode="after")
    def validate_budget_ratios(self) -> Defaults:
        if self.budget_warning_ratio >= self.budget_error_ratio:
            raise ValueError("budget_warning_ratio must be less than budget_error_ratio")
        return self


class ProviderDescriptor(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    kind: Literal["openai", "openrouter"] = "openai"
    catalog_key: str | None = None
    base_url: str
    model: str
    context_window: int | None = Field(default=None, gt=0)
    resolved_context_window: int | None = Field(default=None, gt=0)
    context_window_source: ContextWindowSource = "unknown"
    roles: list[Role] = Field(default_factory=lambda: ["panel"])
    enabled: bool = True
    api_key_env: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    timeout_s: float = Field(default=60, gt=0, allow_inf_nan=False)
    max_retries: int = Field(default=1, ge=0)

    @field_validator("base_url")
    @classmethod
    def validate_base_url(cls, value: str) -> str:
        if _parse_http_base_url(value) is None:
            raise ValueError("base_url must be a valid http(s) URL with a host")
        return value

    @field_validator("api_key_env")
    @classmethod
    def validate_api_key_env(cls, value: str | None) -> str | None:
        if value is not None and not _is_valid_env_var_name(value):
            raise ValueError("api_key_env must be null or a valid environment variable name")
        return value

    @property
    def api_key(self) -> str | None:
        return os.environ.get(self.api_key_env) if self.api_key_env else None


class Preset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    panel: list[str] = Field(default_factory=list)
    analysis: str | None = None


class Price(BaseModel):
    model_config = ConfigDict(extra="forbid")
    input: float = Field(default=0, alias="in", ge=0, allow_inf_nan=False)
    output: float = Field(default=0, alias="out", ge=0, allow_inf_nan=False)


def _require_role(
    enabled: dict[str, ProviderDescriptor], pid: str | None, role: Role, where: str
) -> None:
    if pid is None:
        return
    p = enabled.get(pid)
    if not p or role not in p.roles:
        raise ValueError(
            f"{where} must reference an enabled provider with the '{role}' role: {pid!r}"
        )


def _validate_enabled_secrets(enabled: dict[str, ProviderDescriptor]) -> None:
    for p in enabled.values():
        if p.api_key_env and not os.environ.get(p.api_key_env):
            raise ValueError(f"missing environment variable {p.api_key_env} for provider {p.id}")


def _warn_keyless_remote_providers(enabled: dict[str, ProviderDescriptor]) -> None:
    """Non-fatal: a remote (off-prem) provider with no ``api_key_env`` will send
    ``Authorization: Bearer none`` and fail remotely with a confusing 401 rather than
    a clear local config error. Keyless local/LAN endpoints (vLLM, etc.)
    are legitimate and never warned."""
    for p in enabled.values():
        if not p.api_key_env and not is_local_base_url(p.base_url):
            warnings.warn(
                f"provider {p.id!r} targets a remote base_url with no api_key_env; "
                "a cloud endpoint will receive 'Authorization: Bearer none' (likely 401)",
                stacklevel=2,
            )


def _validate_preset(name: str, preset: Preset, enabled: dict[str, ProviderDescriptor]) -> None:
    if not preset.panel:
        raise ValueError(f"preset {name} has empty panel")
    if len(preset.panel) > 8:
        raise ValueError(f"preset {name} panel exceeds 8 members")
    if len(preset.panel) != len(set(preset.panel)):
        raise ValueError(f"preset {name} panel contains duplicate providers")
    unknown = [pid for pid in preset.panel if pid not in enabled]
    if unknown:
        raise ValueError(f"preset {name} references unknown providers: {unknown}")
    non_panel = [pid for pid in preset.panel if "panel" not in enabled[pid].roles]
    if non_panel:
        raise ValueError(f"preset {name} references non-panel providers: {non_panel}")
    _require_role(enabled, preset.analysis, "judge", f"preset {name} analysis")
    if name == "local-only":
        remote_panel = [pid for pid in preset.panel if not is_local_base_url(enabled[pid].base_url)]
        if remote_panel:
            raise ValueError(
                f"preset local-only references non-local panel providers: {remote_panel}"
            )
        if preset.analysis is not None and not is_local_base_url(enabled[preset.analysis].base_url):
            raise ValueError(
                f"preset local-only analysis references non-local provider: {preset.analysis!r}"
            )


class ImladrisConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    defaults: Defaults = Field(default_factory=Defaults)
    providers: list[ProviderDescriptor]
    presets: dict[str, Preset] = Field(default_factory=dict)
    pricing: dict[str, Price] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_config(self):
        ids = [p.id for p in self.providers]
        if len(ids) != len(set(ids)):
            raise ValueError("provider ids must be unique")
        enabled = {p.id: p for p in self.providers if p.enabled}
        if not enabled:
            raise ValueError("at least one provider must be enabled")
        _validate_enabled_secrets(enabled)
        _warn_keyless_remote_providers(enabled)
        self._warn_unknown_pricing_keys()
        _require_role(enabled, self.defaults.analysis_model, "judge", "defaults.analysis_model")
        if self.defaults.preset is not None and self.defaults.preset not in self.presets:
            raise ValueError(f"defaults.preset references unknown preset: {self.defaults.preset!r}")
        for name, preset in self.presets.items():
            _validate_preset(name, preset, enabled)
        return self

    def _warn_unknown_pricing_keys(self) -> None:
        """Non-fatal: a ``pricing`` key that matches no provider id is a likely typo
        that would silently cost $0 for that provider."""
        ids = {p.id for p in self.providers}
        unknown = sorted(k for k in self.pricing if k not in ids)
        if unknown:
            warnings.warn(f"pricing references unknown provider ids: {unknown}", stacklevel=2)

    def provider_map(self) -> dict[str, ProviderDescriptor]:
        return {p.id: p for p in self.providers if p.enabled}

    def safe_status(self) -> dict:
        """Non-secret config snapshot.

        Never leaks secret values or ``api_key_env`` *names*; reports only whether a
        provider requires a secret. The ``budget`` block holds
        **advisory** context-budget estimates computed for *enabled* providers; this
        reads the on-disk model-catalog cache (no network) and so can vary with cache
        freshness.
        """

        def provider_view(p: ProviderDescriptor) -> dict:
            data = {k: v for k, v in p.model_dump().items() if k != "api_key_env"}
            data["requires_secret"] = bool(p.api_key_env)
            data["egress"] = "on-prem" if is_local_base_url(p.base_url) else "off-prem"
            data["headers"] = sorted(p.headers)
            return data

        from orchestrator.budget import estimate_provider_budget

        expected_output = self.defaults.max_tokens or 0
        provider_budgets = [
            estimate_provider_budget(
                p,
                prompt="",
                context=None,
                expected_output_tokens=expected_output,
                warning_ratio=self.defaults.budget_warning_ratio,
                error_ratio=self.defaults.budget_error_ratio,
            ).as_dict()
            for p in self.provider_map().values()
        ]

        return {
            "defaults": self.defaults.model_dump(),
            "providers": [provider_view(p) for p in self.providers],
            "presets": {k: v.model_dump() for k, v in self.presets.items()},
            "pricing": {k: v.model_dump(by_alias=True) for k, v in self.pricing.items()},
            "budget": {
                "warning_ratio": self.defaults.budget_warning_ratio,
                "error_ratio": self.defaults.budget_error_ratio,
                "providers": provider_budgets,
            },
        }


def _resolve_path(path: str | Path | None) -> Path:
    if path is not None:
        raw_path = os.fspath(path)
        if not raw_path.strip():
            raise FileNotFoundError("No Imladris config found")
        candidate = expand_user_path(raw_path)
        if candidate.exists():
            return candidate
        raise FileNotFoundError(f"Imladris config not found: {candidate}")

    env_path = os.environ.get("IMLADRIS_CONFIG")
    if env_path:
        if not env_path.strip():
            raise FileNotFoundError("No Imladris config found")
        candidate = expand_user_path(env_path)
        if candidate.exists():
            return candidate
        raise FileNotFoundError(f"Imladris config not found: {candidate}")

    for item in (
        "./imladris.json",
        "./imladris.yaml",
        "./imladris.yml",
        "~/.imladris/config.json",
        "~/.imladris/config.yaml",
        "~/.imladris/config.yml",
    ):
        candidate = expand_user_path(item)
        if candidate.exists():
            return candidate
    raise FileNotFoundError("No Imladris config found")


def _strip_legacy_defaults(stripped: dict, removed: set[str]) -> None:
    defaults = stripped.get("defaults")
    if isinstance(defaults, dict):
        for key in ("curation_model", "anonymize", "include_raw"):
            if key in defaults:
                defaults.pop(key, None)
                removed.add(f"defaults.{key}")


def _strip_legacy_provider_roles(stripped: dict, removed: set[str]) -> None:
    providers = stripped.get("providers")
    if not isinstance(providers, list):
        return
    for provider in providers:
        if not isinstance(provider, dict):
            continue
        roles = provider.get("roles")
        if isinstance(roles, list) and "curator" in roles:
            provider["roles"] = [role for role in roles if role != "curator"]
            removed.add("providers[].roles[curator]")


def _strip_legacy_presets(stripped: dict, removed: set[str]) -> None:
    presets = stripped.get("presets")
    if isinstance(presets, dict):
        for preset in presets.values():
            if isinstance(preset, dict) and "curation" in preset:
                preset.pop("curation", None)
                removed.add("presets[].curation")


def _strip_legacy_config(data: Any, *, warn: bool = False) -> Any:
    """Leniently strip curator/anonymization keys from older config files."""
    if not isinstance(data, dict):
        return data

    stripped = deepcopy(data)
    removed: set[str] = set()
    _strip_legacy_defaults(stripped, removed)
    _strip_legacy_provider_roles(stripped, removed)
    _strip_legacy_presets(stripped, removed)

    if warn and removed:
        warnings.warn(
            "Ignoring removed Imladris config fields: " + ", ".join(sorted(removed)),
            stacklevel=2,
        )
    return stripped


def load_config(path: str | Path | None = None) -> ImladrisConfig:
    resolved = _resolve_path(path)
    text = resolved.read_text(encoding="utf-8")
    if resolved.suffix.lower() == ".json":
        data = json.loads(text) if text.strip() else {}
    else:
        data = yaml.safe_load(text) or {}
    return ImladrisConfig.model_validate(_strip_legacy_config(data, warn=True))


def safe_config_error(exc: Exception) -> str:
    """Sanitize a request/config-load error before exposing or logging it."""
    if isinstance(exc, ValidationError):
        parts = [
            f"{'.'.join(str(p) for p in err.get('loc', ())) or '<root>'} "
            f"({err.get('type', 'error')})"
            for err in exc.errors()
        ]
        return "request or configuration is invalid: " + ("; ".join(parts) or "validation error")
    if isinstance(exc, FileNotFoundError):
        return "no Imladris configuration found"
    return "failed to load Imladris configuration"


def _parse_literal_quoted(value: str, quote: str) -> str | None:
    end = value.find(quote, 1)
    if end != -1:
        rest = value[end + 1 :].strip()
        if not rest or rest.startswith("#"):
            return value[1:end]
    if len(value) >= 2 and value[-1] == quote:
        return value[1:-1]
    return None


def _parse_env_line(line: str) -> tuple[str, str] | None:
    """Parse one ``.env`` line into ``(key, value)``, or ``None`` to skip it."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        return None
    key, _, value = stripped.partition("=")
    key = key.strip()
    if key.startswith("export "):
        key = key[len("export ") :].strip()
    if not key:
        return None
    value = value.strip()
    if value.startswith("'"):
        parsed = _parse_literal_quoted(value, "'")
        if parsed is not None:
            return key, parsed
    elif value.startswith('"'):
        parsed = _parse_literal_quoted(value, '"')
        if parsed is not None:
            return key, parsed
    if "#" in value:
        value = value.split("#", 1)[0].strip()
    return key, value


def parse_env_file(path: str | Path) -> dict[str, str]:
    """Parse a ``.env`` file into a key/value mapping; missing files return ``{}``."""
    target = expand_user_path(path)
    values: dict[str, str] = {}
    if not target.exists():
        return values
    for raw in target.read_text(encoding="utf-8").splitlines():
        parsed = _parse_env_line(raw)
        if parsed is None:
            continue
        key, value = parsed
        values[key] = value
    return values


def _mode_is_group_or_other_readable(mode: int) -> bool:
    return bool(mode & (stat.S_IRGRP | stat.S_IROTH))


def _warn_if_env_permissive(target: Path) -> None:
    """On POSIX, warn (never the contents) if the ``.env`` is group/other-readable —
    defense-in-depth for invariant 4. No-op on Windows."""
    if os.name != "posix":
        return
    try:
        mode = target.stat().st_mode
    except OSError:
        return
    if _mode_is_group_or_other_readable(mode):
        warnings.warn(
            f"{target} is group/other-readable; restrict it to 0600 to protect secrets",
            stacklevel=2,
        )


def load_env_file(path: str | Path | None = None) -> None:
    """Load ``~/.imladris/.env`` into the environment without overriding set vars.

    Tiny stdlib loader (no new dependency): tolerates a missing file, ignores blank
    lines and ``#`` comments, accepts an optional ``export`` prefix, and unwraps
    matching single/double quotes while preserving legacy backslashes. Existing
    environment variables win — already-exported secrets are never clobbered.
    """
    target = expand_user_path(path if path is not None else "~/.imladris/.env")
    if not target.exists():
        return
    _warn_if_env_permissive(target)
    for key, value in parse_env_file(target).items():
        if key not in os.environ:
            os.environ[key] = value
