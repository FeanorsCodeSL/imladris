# Harness wiring and CLI operations
[Configurator](../README.md) · [User stories](../../stories.md)

Connecting supported MCP harnesses (Claude Code, Codex, OpenCode) and running headless CLI help, diagnostics, catalog refreshes, and session cleanup via `imladris`. (The cross-platform installer scripts `scripts/install.sh` and `scripts/install.ps1` are documented in [CLI subcommands and installers](../cli-and-installers.md); live installation into the user's global `uv` environment remains human-gated per [Verification playbook](../../../agents/verify.md), while `scripts/install.ps1` fallback and error handling have an offline Windows shim test in `orchestrator/tests/test_cli_app.py::test_install_ps1_provisions_missing_python_and_surfaces_failures`.)

## User Stories

### Harness wiring

#### OPS-01 — Wire Claude Code, Codex, and OpenCode while preserving existing settings

**Story.** As a developer running Imladris from coding harnesses, I want to register the `imladris` MCP server in Claude Code, Codex, and OpenCode without losing existing settings, so that wiring is predictable and repeatable.

- **AC1:** Given an existing global Claude Code file, wiring backs it up, preserves unrelated servers, targets the active or existing JSON/YAML configuration (updating stale paths on re-run), and repeats identically; workspace Claude Code wiring writes `.mcp.json`; Codex wiring replaces `[mcp_servers.imladris]` and any nested `[mcp_servers.imladris.*]` subtables (or updates an inline `mcp_servers` map in place) while preserving unrelated tables, sibling servers, comments (including trailing inline comments on `tool_output_token_limit`), and multiline values, rejecting invalid TOML or non-table `mcp_servers` containers without touching disk, and repeating identically; and OpenCode wiring creates its local `mcp.imladris` entry.
- **AC2:** Given the configurator harness screen, when I check Claude Code and apply, then `~/.claude.json` updates and the dashboard shows Claude Code as wired; when I check Codex with a tool output token limit and apply, then `[mcp_servers.imladris]` and `tool_output_token_limit` are written to `~/.codex/config.toml` in a single write that copies the exact pre-Apply `config.toml` to `config.toml.bak` (and creates no backup for a brand-new file).
- **AC3:** Given harness files that contain comments, unrelated project paths mentioning `imladris`, wrong value types, or malformed syntax, when Imladris detects wired harnesses, then it reports a harness as wired only when a structured `imladris` server definition is present.

### CLI diagnostics and maintenance

#### OPS-02 — Inspect configuration health safely with `imladris doctor`

**Story.** As a developer verifying or troubleshooting my council, I want a terminal command that prints my active roster, roles, local versus off-prem status, and harness wiring without exposing secrets, so that I can inspect or share the output safely.

- **AC1:** Given a valid configuration with local and off-prem members, when I run `imladris doctor`, then it prints each enabled member's roles, model, `[local]` or `[off-prem]` tag, and wired harnesses without loading the TUI or printing API keys or environment variable names.
- **AC2:** Given a keyless member pointing to a remote endpoint, when `imladris doctor` renders the report, then it classifies that member as `[off-prem]` based on its endpoint URL and prints `ctx=?` when its context window is unknown.
- **AC3:** Given an invalid configuration containing custom authorization headers and missing secrets, when I run `imladris doctor`, then it exits with status `1` and never leaks header values or environment variable names.

#### OPS-03 — Refresh the local model catalog on demand

**Story.** As a developer relying on context-budget gauges, I want to refresh the local model metadata cache explicitly from the command line or the dashboard, so that new model context windows become available without network fetches during deliberations.

- **AC1:** Given `imladris refresh-catalog`, when the catalog refresh succeeds, then it prints the count of cached models and exits `0`.
- **AC2:** Given the configurator dashboard, when I run `Refresh model catalog`, then the catalog refreshes in the background and updates the dashboard status with the refreshed model count.

#### OPS-04 — Clear local council sessions from the command line

**Story.** As a developer controlling local conversation history, I want to clear a single session thread or all stored sessions from the command line, so that I can remove retained history on demand.

- **AC1:** Given saved local council sessions, when I run `imladris clear-sessions <thread_id>`, then only that session file is deleted; when I run `imladris clear-sessions` with no thread argument, all remaining session files are deleted.
- **AC2:** Given an invalid thread identifier such as `bad/id`, when I run `imladris clear-sessions bad/id`, then it writes an invalid thread identifier error to stderr, prints nothing to stdout, and exits `1`.

#### OPS-05 — View headless CLI usage help and reject invalid CLI arguments

**Story.** As a developer checking available commands in the terminal, I want `imladris --help` to print command usage and invalid flags or typos to fail with a clear usage error without starting the full-screen interface, so that I can verify installation and catch command mistakes quickly.

- **AC1:** Given a terminal invocation of `imladris --help` (or `<subcommand> --help`), when the command runs, then it prints `imladris` usage text without launching the Textual configurator app and exits `0`.
- **AC2:** Given unrecognized flags, typos, or unexpected extra arguments on the command line, when the command runs, then it prints a usage error to stderr without launching the Textual configurator app and exits `2`.

## Test contract

| Story | Criterion | Test |
|---|---|---|
| OPS-01 | AC1 | `orchestrator/tests/test_cli_harness.py::test_wire_claude_code_preserves_other_servers_and_backs_up`, `orchestrator/tests/test_cli_harness.py::test_wire_claude_code_is_idempotent`, `orchestrator/tests/test_cli_harness.py::test_wire_claude_code_workspace`, `orchestrator/tests/test_cli_harness.py::test_wire_claude_code_workspace_targets_home_yaml_when_workspace_has_no_config`, `orchestrator/tests/test_cli_harness.py::test_wire_codex_preserves_existing_and_is_idempotent`, `orchestrator/tests/test_cli_harness.py::test_wire_codex_replaces_nested_imladris_env_subtable_and_preserves_comments`, `orchestrator/tests/test_cli_harness.py::test_wire_codex_handles_inline_mcp_servers_maps_and_preserves_siblings`, `orchestrator/tests/test_cli_harness.py::test_wire_codex_preserves_dotted_mcp_servers_assignments_and_unrelated_env`, `orchestrator/tests/test_cli_harness.py::test_wire_codex_handles_inline_mcp_servers_with_commented_multiline_array`, `orchestrator/tests/test_cli_harness.py::test_wire_codex_replaces_nested_array_of_tables_under_imladris`, `orchestrator/tests/test_cli_harness.py::test_codex_tool_output_token_limit_preserves_trailing_inline_comment`, `orchestrator/tests/test_cli_harness.py::test_wire_codex_rejects_array_of_tables_mcp_servers_without_modifying_file`, `orchestrator/tests/test_cli_harness.py::test_wire_codex_rejects_malformed_bare_cr_toml_without_modifying_file`, `orchestrator/tests/test_cli_harness.py::test_set_codex_tool_output_token_limit_ignores_multiline_arrays_and_strings`, `orchestrator/tests/test_cli_harness.py::test_wire_codex_with_tool_output_token_limit_preserves_original_backup`, `orchestrator/tests/test_cli_harness.py::test_wire_codex_serializes_non_bmp_unicode_config_path_as_valid_toml`, `orchestrator/tests/test_cli_harness.py::test_wire_codex_and_token_limit_preserve_unicode_and_line_separator_paths`, `orchestrator/tests/test_cli_harness.py::test_set_codex_tool_output_token_limit_preserves_existing_tables`, `orchestrator/tests/test_cli_harness.py::test_wire_opencode`, `orchestrator/tests/test_cli_harness.py::test_harness_wiring_targets_existing_yaml_config_and_rewires_stale_entries` |
| OPS-01 | AC2 | `orchestrator/tests/test_tui_harness.py::test_wire_claude_code_from_tui_refreshes_dashboard`, `orchestrator/tests/test_tui_harness.py::test_wire_codex_from_tui_sets_tool_output_limit`, `orchestrator/tests/test_tui_harness.py::test_wire_codex_from_tui_with_limit_preserves_pre_wiring_backup`, `orchestrator/tests/test_tui_harness.py::test_wire_harnesses_from_tui_targets_existing_yaml_config`, `orchestrator/tests/test_tui_harness.py::test_harness_screen_preserves_explicit_missing_config_and_blocks_whitespace_selection` |
| OPS-01 | AC3 | `orchestrator/tests/test_cli_app.py::test_detect_wired_harnesses_all_three`, `orchestrator/tests/test_cli_app.py::test_detect_wired_harnesses_ignores_project_paths_and_unrelated_text`, `orchestrator/tests/test_cli_app.py::test_detect_wired_harnesses_handles_malformed_and_wrong_typed_files`, `orchestrator/tests/test_cli_app.py::test_detect_wired_harnesses_handles_huge_json_integer` |
| OPS-02 | AC1 | `orchestrator/tests/test_cli_app.py::test_doctor_report_has_roster_roles_url_egress_and_no_secrets`, `orchestrator/tests/test_tui_dashboard.py::test_main_help_and_doctor_paths_remain_textual_free` |
| OPS-02 | AC2 | `orchestrator/tests/test_cli_app.py::test_doctor_report_marks_keyless_remote_provider_off_prem` |
| OPS-02 | AC3 | `orchestrator/tests/test_cli_app.py::test_doctor_sanitizes_validation_errors_and_never_leaks_headers_or_env_names` |
| OPS-03 | AC1 | `orchestrator/tests/test_cli_app.py::test_refresh_catalog_command_reports_result` |
| OPS-03 | AC2 | `orchestrator/tests/test_tui_dashboard.py::test_dashboard_refresh_catalog_action_reports_status` |
| OPS-04 | AC1 | `orchestrator/tests/test_cli_app.py::test_clear_sessions_command_clears_local_session_files`, `orchestrator/tests/test_cli_app.py::test_clear_sessions_supports_end_of_options_for_leading_dash_thread_id` |
| OPS-04 | AC2 | `orchestrator/tests/test_cli_app.py::test_clear_sessions_command_rejects_invalid_thread_id_cleanly` |
| OPS-05 | AC1 | `orchestrator/tests/test_cli_app.py::test_main_help_returns_zero`, `orchestrator/tests/test_cli_app.py::test_main_subcommand_help_prints_usage_without_side_effects`, `orchestrator/tests/test_tui_dashboard.py::test_main_help_and_doctor_paths_remain_textual_free` |
| OPS-05 | AC2 | `orchestrator/tests/test_cli_app.py::test_main_rejects_unknown_flags_typos_and_extra_args_without_loading_tui` |
