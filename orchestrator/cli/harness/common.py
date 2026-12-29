"""Shared constants + helpers for harness writers."""

from __future__ import annotations

import json
import os
import shutil
from collections.abc import Callable
from pathlib import Path

from orchestrator.settings import expand_user_path

MCP_COMMAND = "imladris-mcp"
IMLADRIS_CONFIG_VALUE = "~/.imladris/config.json"
HOME_CONFIG_CANDIDATES = (
    ".imladris/config.json",
    ".imladris/config.yaml",
    ".imladris/config.yml",
)
WORKSPACE_CONFIG_CANDIDATES = (
    "imladris.json",
    "imladris.yaml",
    "imladris.yml",
)


def _format_config_value(resolved_home: Path, target: Path) -> str:
    resolved_target = target.resolve()
    try:
        rel = resolved_target.relative_to(resolved_home.resolve())
        return f"~/{rel.as_posix()}"
    except ValueError:
        return str(resolved_target)


def resolve_harness_config_value(
    base: Path,
    config_path: str | Path | None = None,
    *,
    scope: str = "global",
    home: Path | None = None,
) -> str:
    resolved_base = expand_user_path(base)
    if config_path is not None:
        raw = os.fspath(config_path)
        if not raw.strip():
            raise ValueError("config_path must not be blank")
        resolved_cfg = expand_user_path(raw)
        if scope == "global":
            return _format_config_value(resolved_base, resolved_cfg)
        return str(resolved_cfg.resolve())

    if scope == "global":
        for rel in HOME_CONFIG_CANDIDATES:
            if (resolved_base / rel).exists():
                return f"~/{rel}"
    else:
        for rel in WORKSPACE_CONFIG_CANDIDATES:
            candidate = resolved_base / rel
            if candidate.exists():
                return str(candidate.resolve())
        resolved_home = expand_user_path(home if home is not None else "~")
        for rel in HOME_CONFIG_CANDIDATES:
            if (resolved_home / rel).exists():
                return f"~/{rel}"
    return IMLADRIS_CONFIG_VALUE


def backup(path: Path) -> Path | None:
    """Copy ``path`` to ``path.bak`` if it exists; return the backup path or None."""
    if path.exists():
        bak = path.with_suffix(path.suffix + ".bak")
        shutil.copy2(path, bak)
        return bak
    return None


def merge_json(path: Path, mutate: Callable[[dict], None]) -> Path:
    """Load JSON (or {}), apply ``mutate`` in place, back up, write pretty JSON.

    Preserves all unrelated keys; safe to re-run (idempotent when ``mutate`` is).
    """
    data: dict = {}
    if path.exists():
        text = path.read_text(encoding="utf-8").strip()
        data = json.loads(text) if text else {}
        backup(path)
    mutate(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path
