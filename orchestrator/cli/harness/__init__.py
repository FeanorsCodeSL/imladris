"""Wire the ``imladris`` MCP entry into each harness.

Every writer is idempotent, backs up an existing file first, and never clobbers
other MCP servers. Each launches ``imladris-mcp`` over stdio with ``IMLADRIS_CONFIG``
pointed at the resolved configuration target (defaulting to ``~/.imladris/config.json``).
"""

from __future__ import annotations

from orchestrator.cli.harness.claude_code import wire_claude_code
from orchestrator.cli.harness.codex import (
    codex_tool_output_token_limit,
    set_codex_tool_output_token_limit,
    wire_codex,
)
from orchestrator.cli.harness.common import (
    IMLADRIS_CONFIG_VALUE,
    MCP_COMMAND,
    resolve_harness_config_value,
)
from orchestrator.cli.harness.opencode import wire_opencode

__all__ = [
    "IMLADRIS_CONFIG_VALUE",
    "MCP_COMMAND",
    "codex_tool_output_token_limit",
    "resolve_harness_config_value",
    "set_codex_tool_output_token_limit",
    "wire_claude_code",
    "wire_codex",
    "wire_opencode",
]
