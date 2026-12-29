"""Wire OpenCode: the ``imladris`` server in ``~/.config/opencode/opencode.json``
(stdio / ``type: local``). This writer is authoritative on key names."""

from __future__ import annotations

from pathlib import Path

from orchestrator.cli.harness.common import (
    MCP_COMMAND,
    merge_json,
    resolve_harness_config_value,
)
from orchestrator.settings import expand_user_path


def opencode_path(home: Path) -> Path:
    return expand_user_path(home) / ".config" / "opencode" / "opencode.json"


def wire_opencode(home: Path, *, config_path: str | Path | None = None) -> Path:
    path = opencode_path(home)
    config_value = resolve_harness_config_value(home, config_path, scope="global")

    def mutate(data: dict) -> None:
        servers = data.setdefault("mcp", {})
        servers["imladris"] = {
            "type": "local",
            "command": [MCP_COMMAND],
            "environment": {"IMLADRIS_CONFIG": config_value},
        }

    return merge_json(path, mutate)
