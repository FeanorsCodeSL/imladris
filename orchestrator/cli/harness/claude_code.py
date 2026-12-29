"""Wire Claude Code: ``mcpServers.imladris`` in ``~/.claude.json`` (global) or a
project ``.mcp.json`` (workspace)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from orchestrator.cli.harness.common import (
    MCP_COMMAND,
    merge_json,
    resolve_harness_config_value,
)
from orchestrator.settings import expand_user_path

Scope = Literal["global", "workspace"]


def claude_code_path(base: Path, scope: Scope) -> Path:
    base = expand_user_path(base)
    return base / ".claude.json" if scope == "global" else base / ".mcp.json"


def wire_claude_code(
    base: Path,
    scope: Scope = "global",
    *,
    config_path: str | Path | None = None,
) -> Path:
    """Merge the imladris MCP entry into Claude Code config.

    ``base`` is the home directory for ``global`` scope, or the project root for
    ``workspace`` scope.
    """
    path = claude_code_path(base, scope)
    config_value = resolve_harness_config_value(base, config_path, scope=scope)

    def mutate(data: dict) -> None:
        servers = data.setdefault("mcpServers", {})
        servers["imladris"] = {
            "command": MCP_COMMAND,
            "env": {"IMLADRIS_CONFIG": config_value},
        }

    return merge_json(path, mutate)
