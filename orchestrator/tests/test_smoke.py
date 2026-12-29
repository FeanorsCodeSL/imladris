"""Smoke tests: package import, MCP tool surface, and mirrored skill parity."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp import Client

import orchestrator
from orchestrator.mcp_server import mcp

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_package_imports():
    assert orchestrator.__version__ == "0.1.0"


@pytest.mark.asyncio
async def test_mcp_tool_surface():
    async with Client(mcp) as client:
        names = {tool.name for tool in await client.list_tools()}
    assert {"imladris", "imladris_status", "imladris_clear_sessions"} <= names


def test_skill_mirrors_are_byte_identical():
    agents_skill = REPO_ROOT / ".agents/skills/imladris-deliberate/SKILL.md"
    claude_skill = REPO_ROOT / ".claude/skills/imladris-deliberate/SKILL.md"
    assert agents_skill.read_bytes() == claude_skill.read_bytes()
