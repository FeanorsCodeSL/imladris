"""The ``imladris`` console script: configurator TUI + subcommands.

``main`` dispatches ``imladris`` (full-screen configurator), ``imladris doctor``,
``imladris refresh-catalog``, ``imladris clear-sessions``, and ``--help``.
"""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path
from typing import Any

from orchestrator.budget import resolve_provider_context_window
from orchestrator.cli.config_ops import compute_issues, load_draft
from orchestrator.cli.harness.claude_code import claude_code_path
from orchestrator.cli.harness.codex import codex_path
from orchestrator.cli.harness.opencode import opencode_path
from orchestrator.model_catalog import refresh_cache_if_stale
from orchestrator.sessions import clear_sessions
from orchestrator.settings import (
    ImladrisConfig,
    ProviderDescriptor,
    expand_user_path,
    is_local_base_url,
    load_config,
    load_env_file,
    safe_config_error,
)

HELP = """imladris - configure the multi-model deliberation council.

Usage:
  imladris            Run the full-screen configurator TUI.
  imladris doctor     Show the resolved roster, roles, and wired harnesses (no secrets).
  imladris refresh-catalog
                      Fetch models.dev metadata into the local catalog cache.
  imladris clear-sessions [thread_id]
                      Clear all local council sessions, or one thread when supplied.
  imladris --help     Show this help.

The configurator writes ~/.imladris/config.json and ~/.imladris/.env (0600), then wires
the harnesses you select (Claude Code / Codex / OpenCode) to launch `imladris-mcp` over
stdio.
"""


def _has_mapping_entry(data: Any, section: str, entry: str) -> bool:
    if not isinstance(data, dict):
        return False
    servers = data.get(section)
    return isinstance(servers, dict) and isinstance(servers.get(entry), dict)


def _json_has_server(path: Path, section: str, entry: str = "imladris") -> bool:
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        return False
    return _has_mapping_entry(data, section, entry)


def _toml_has_server(path: Path, section: str, entry: str = "imladris") -> bool:
    if not path.exists():
        return False
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ValueError, RecursionError):
        return False
    return _has_mapping_entry(data, section, entry)


def detect_wired_harnesses(home: Path) -> dict[str, bool]:
    """Detect which harnesses structurally define an ``imladris`` MCP server entry."""
    resolved_home = expand_user_path(home)
    return {
        "claude-code": _json_has_server(claude_code_path(resolved_home, "global"), "mcpServers"),
        "codex": _toml_has_server(codex_path(resolved_home), "mcp_servers"),
        "opencode": _json_has_server(opencode_path(resolved_home), "mcp"),
    }


def _doctor_member_line(p: ProviderDescriptor) -> str:
    where = "local" if is_local_base_url(p.base_url) else "off-prem"
    context_window = resolve_provider_context_window(p)
    ctx = f" ctx={context_window}" if context_window else " ctx=?"
    return f"  - {p.id}: roles={','.join(p.roles)} model={p.model}{ctx} [{where}]"


def doctor_report(
    config: ImladrisConfig,
    wired: dict[str, bool],
    issues: list[str] | None = None,
) -> str:
    """Render a secret-free health report: roster, roles, egress flag, harnesses."""
    lines = ["Imladris configuration", "=" * 22, "", "Council members:"]
    for p in config.providers:
        if p.enabled:
            lines.append(_doctor_member_line(p))
    lines.append("")
    lines.append(f"Default analysis (judge): {config.defaults.analysis_model or '(none)'}")
    lines.append(f"Default preset: {config.defaults.preset or '(none)'}")
    lines.append(
        "Budget thresholds: "
        f"{int(config.defaults.budget_warning_ratio * 100)}%"
        f"/{int(config.defaults.budget_error_ratio * 100)}%"
    )
    if config.presets:
        lines.append(f"Presets: {', '.join(config.presets)}")
    lines.append("")
    lines.append("Wired harnesses:")
    for name, ok in wired.items():
        lines.append(f"  - {name}: {'yes' if ok else 'no'}")
    if issues:
        lines.extend(["", "Configuration issues:"])
        lines.extend(f"  - {issue}" for issue in issues)
    return "\n".join(lines)


def doctor() -> int:
    load_env_file()
    wired = detect_wired_harnesses(expand_user_path("~"))
    try:
        config = load_config()
    except Exception as exc:
        print(f"No usable Imladris config found: {safe_config_error(exc)}")
        draft = load_draft()
        issues = compute_issues(draft, wired, include_env_names=False)
        for issue in issues:
            print(f"- {issue.label} -> {issue.action}")
        print("Run `imladris` to create or repair one.")
        return 1
    draft = load_draft()
    issues = [issue.label for issue in compute_issues(draft, wired, include_env_names=False)]
    print(doctor_report(config, wired, issues))
    return 0


def clear_sessions_command(thread_id: str | None = None) -> int:
    try:
        cleared = clear_sessions(thread_id=thread_id)
    except ValueError as exc:
        print(f"Invalid thread_id: {exc}", file=sys.stderr)
        return 1
    target = f"session {thread_id}" if thread_id else "sessions"
    print(f"Cleared {cleared} {target}.")
    return 0


def refresh_catalog_command() -> int:
    result = refresh_cache_if_stale(force=True)
    if result.refreshed:
        print(f"Refreshed model catalog: {len(result.models)} models cached.")
        return 0
    if result.error:
        print(
            f"Model catalog refresh skipped: {result.error}; "
            f"{len(result.models)} cached/seed models available."
        )
        return 1
    print(f"Model catalog already fresh: {len(result.models)} cached/seed models available.")
    return 0


def _usage_error(message: str) -> int:
    print(f"{message}\nRun 'imladris --help' for usage.", file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        from orchestrator.cli.tui import ImladrisApp

        result = ImladrisApp().run()
        return 0 if result is None else int(result)

    cmd, rest = args[0], args[1:]
    if cmd in ("-h", "--help"):
        if rest:
            return _usage_error(f"Unexpected arguments for {cmd}: {' '.join(rest)}")
        print(HELP)
        return 0
    if cmd == "doctor":
        if rest in (["-h"], ["--help"]):
            print(HELP)
            return 0
        if rest:
            return _usage_error(f"Unexpected arguments for doctor: {' '.join(rest)}")
        return doctor()
    if cmd == "refresh-catalog":
        if rest in (["-h"], ["--help"]):
            print(HELP)
            return 0
        if rest:
            return _usage_error(f"Unexpected arguments for refresh-catalog: {' '.join(rest)}")
        return refresh_catalog_command()
    if cmd == "clear-sessions":
        if rest in (["-h"], ["--help"]):
            print(HELP)
            return 0
        if rest and rest[0] == "--":
            if len(rest) != 2:
                return _usage_error("clear-sessions requires a single thread_id after '--'")
            return clear_sessions_command(rest[1])
        if rest and rest[0].startswith("-"):
            return _usage_error(f"Unknown option for clear-sessions: {rest[0]}")
        if len(rest) > 1:
            return _usage_error(f"Unexpected arguments for clear-sessions: {' '.join(rest[1:])}")
        return clear_sessions_command(rest[0] if rest else None)
    return _usage_error(f"Unknown command or option: {cmd}")


if __name__ == "__main__":
    raise SystemExit(main())
