"""Write secret tokens to ``~/.imladris/.env`` at 0600.

Merge-not-clobber: existing keys are preserved, provided keys updated. Token values
are never echoed or logged; the config stores only ``api_key_env`` names.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from orchestrator.settings import expand_user_path, parse_env_file

DEFAULT_ENV_PATH = "~/.imladris/.env"

__all__ = [
    "DEFAULT_ENV_PATH",
    "expand_user_path",
    "render_env_text",
    "validate_env_entries",
    "write_env",
]


def _env_key_id(key: str) -> str:
    return key.upper() if os.name == "nt" else key


def _contains_line_break(value: str) -> bool:
    return len(f"{value}x".splitlines()) > 1


def _validate_env_key(key: str) -> None:
    if (
        not key
        or "=" in key
        or "\x00" in key
        or key.startswith("#")
        or any(ch.isspace() for ch in key)
        or _contains_line_break(key)
    ):
        raise ValueError(f"invalid environment variable name: {key!r}")


def _validate_env_value_chars(key: str, value: str) -> None:
    if "\x00" in value or _contains_line_break(value):
        raise ValueError(
            f"environment variable {key!r} value must not contain line breaks or NUL bytes"
        )


def validate_env_entries(values: dict[str, str]) -> None:
    """Reject malformed keys, NUL/line breaks, or values mixing single and double quotes."""
    for key, value in values.items():
        _validate_env_key(key)
        _validate_env_value_chars(key, value)
        if "'" in value and '"' in value:
            raise ValueError(
                f"environment variable {key!r} value must not contain both single and double quotes"
            )


def _needs_quoting(value: str) -> bool:
    return value == "" or any(ch.isspace() or ch in "#\"'" for ch in value)


def _format_env_value(value: str) -> str:
    if not _needs_quoting(value):
        return value
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    if value.strip() == value and "#" not in value and not value.startswith(("'", '"')):
        return value
    raise ValueError("environment variable value must not contain both single and double quotes")


def render_env_text(
    values: dict[str, str],
    path: str | Path = DEFAULT_ENV_PATH,
    *,
    prune_keys: list[str] | tuple[str, ...] | set[str] = (),
) -> str:
    """Validate and format the merged ``.env`` file content without writing to disk."""
    validate_env_entries(values)
    target = expand_user_path(path)
    merged = parse_env_file(target)
    value_ids = {_env_key_id(key) for key in values}
    prune_ids = {
        _env_key_id(key) for key in prune_keys if key and _env_key_id(key) not in value_ids
    }
    if prune_ids:
        merged = {key: value for key, value in merged.items() if _env_key_id(key) not in prune_ids}
    for key, value in values.items():
        if value:
            target_id = _env_key_id(key)
            stale_keys = [
                existing
                for existing in merged
                if existing != key and _env_key_id(existing) == target_id
            ]
            for existing in stale_keys:
                merged.pop(existing, None)
            merged[key] = value

    lines: list[str] = []
    for key, value in merged.items():
        _validate_env_key(key)
        _validate_env_value_chars(key, value)
        lines.append(f"{key}={_format_env_value(value)}")
    return ("\n".join(lines) + "\n") if lines else ""


def write_env(
    values: dict[str, str],
    path: str | Path = DEFAULT_ENV_PATH,
    *,
    prune_keys: list[str] | tuple[str, ...] | set[str] = (),
) -> Path:
    """Merge ``values`` into the env file atomically, set 0600, and return the path.

    Only non-empty values are written. Existing unrelated keys are kept unless
    explicitly pruned.
    """
    target = expand_user_path(path)
    content = render_env_text(values, target, prune_keys=prune_keys)
    destination = target.resolve(strict=False) if target.is_symlink() else target
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".env.", suffix=".tmp", dir=destination.parent)
    tmp_path = Path(tmp_name)
    try:
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        try:
            handle = open(fd, "w", encoding="utf-8", newline="\n")
        except BaseException:
            os.close(fd)
            raise
        with handle:
            handle.write(content)
        os.replace(tmp_path, destination)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    try:
        os.chmod(destination, 0o600)
    except OSError:
        pass
    return target
