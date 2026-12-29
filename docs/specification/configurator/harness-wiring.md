# Harness wiring
[Configurator](README.md) · [System specification](../README.md)

This topic owns structural harness detection in `orchestrator/cli/app.py`, the non-destructive harness writers in `orchestrator/cli/harness/`, and the `HarnessScreen` wiring workflow. Read it before adding a harness target, changing MCP launch payloads, or modifying TOML/JSON merge logic.

## Shared wiring contract (`harness/common.py`)

Every harness writer registers `imladris` to spawn `MCP_COMMAND = "imladris-mcp"` over stdio with `IMLADRIS_CONFIG` resolved by `resolve_harness_config_value(base, config_path=None, *, scope="global", home=None)` (default fallback `IMLADRIS_CONFIG_VALUE = "~/.imladris/config.json"`):

- `resolve_harness_config_value()` preserves any explicit non-blank `config_path` even if the file does not exist yet (raising `ValueError` on blank strings, formatting as `~/<rel>` when inside `home` for `"global"` scope or absolute resolved path otherwise), else scans `<home>/.imladris/config.{json,yaml,yml}` for `"global"` scope (returning `~/<rel>`) or `<base>/imladris.{json,yaml,yml}` followed by `<home>/.imladris/config.{json,yaml,yml}` for `"workspace"` scope, else falls back to `IMLADRIS_CONFIG_VALUE` (`"~/.imladris/config.json"`).
- `backup(path)` copies an existing file with `shutil.copy2()` to `<path><suffix>.bak` (for example `.claude.json.bak`, `config.toml.bak`, `opencode.json.bak`) and returns the backup path, or `None` when the file does not exist.
- `merge_json(path, mutate)` loads existing JSON (or `{}` when missing or blank), backs up an existing file via `backup(path)`, applies `mutate(data)` in place, creates missing parent directories, and writes formatted JSON (`indent=2` + trailing newline). Unrelated keys remain intact and re-running produces identical output.

## Structural harness detection (`detect_wired_harnesses`)

`orchestrator/cli/app.py::detect_wired_harnesses(home)` expands `home` via `expand_user_path(home)` and inspects each global harness file structurally rather than by substring matching:

1. `claude-code`: parses `<home>/.claude.json` as JSON and checks `isinstance(data["mcpServers"]["imladris"], dict)`.
2. `codex`: parses `<home>/.codex/config.toml` with `tomllib.loads()` and checks `isinstance(data["mcp_servers"]["imladris"], dict)`.
3. `opencode`: parses `<home>/.config/opencode/opencode.json` as JSON and checks `isinstance(data["mcp"]["imladris"], dict)`.

Missing files, malformed JSON/TOML, wrong-typed containers, oversized JSON integers (`ValueError`), recursion errors, and unrelated mentions of `"imladris"` in project paths, comments, or strings all evaluate to `False`.

## Per-harness writers

| Harness | Function | Target path | Entry written |
|---|---|---|---|
| Claude Code (`global`) | `wire_claude_code(base, "global", config_path=None)` | `<base>/.claude.json` | `mcpServers.imladris = {"command": "imladris-mcp", "env": {"IMLADRIS_CONFIG": "<resolved>"}}` |
| Claude Code (`workspace`) | `wire_claude_code(base, "workspace", config_path=None)` | `<base>/.mcp.json` | Same `mcpServers.imladris` payload |
| Codex | `wire_codex(home, config_path=None, tool_output_token_limit=None)` | `<home>/.codex/config.toml` | `[mcp_servers.imladris]` table with `command = "imladris-mcp"` and `env = { IMLADRIS_CONFIG = "<resolved>" }` (UTF-8 TOML 1.0 basic string escaping control chars and Unicode line separators `U+0085`/`U+2028`/`U+2029`), plus optional top-level `tool_output_token_limit` in the same write, validated via `tomllib.loads()` |
| OpenCode | `wire_opencode(home, config_path=None)` | `<home>/.config/opencode/opencode.json` | `mcp.imladris = {"type": "local", "command": ["imladris-mcp"], "environment": {"IMLADRIS_CONFIG": "<resolved>"}}` |

### Codex textual TOML splicing and `tool_output_token_limit`

`orchestrator/cli/harness/codex.py` uses a stdlib-only TOML 1.0 structure scanner (`_parse_sections()`, tracking multiline basic/literal strings, arrays, inline tables, comments, and `tomllib`-parsed table headers) instead of re-serializing `~/.codex/config.toml`:

1. `wire_codex(home, *, config_path=None, tool_output_token_limit=None)`:
   - Validates `tool_output_token_limit` (when supplied, positive `int` excluding `bool`), reads raw UTF-8 bytes without universal newline translation so bare `\r` is rejected, parses any existing `config.toml` via `tomllib.loads()`, and rejects incompatible non-table `mcp_servers` containers (such as `[[mcp_servers]]` arrays of tables or scalar values) before modifying disk.
   - Splices `imladris` in place inside an existing inline `mcp_servers = { ... }` map while preserving sibling servers, or replaces `[mcp_servers.imladris]` and any nested `[mcp_servers.imladris.*]` subtables (such as `[mcp_servers.imladris.env]`, as well as colliding `imladris`-only dotted/inline assignments) with the single three-line `[mcp_servers.imladris]` block while preserving unrelated tables, comments, and formatting, or appends the block when absent.
   - When `tool_output_token_limit` is provided, updates top-level `tool_output_token_limit = <limit>` (preserving any trailing inline comment) or inserts it before the first real table header in the same in-memory splice.
   - Verifies the resulting document with `tomllib.loads()` and confirms the structural `mcp_servers.imladris` mapping (and `tool_output_token_limit` when requested), calls `backup(path)` at most once (only when `config.toml` already exists, copying the pre-Apply `config.toml` into `config.toml.bak`), and writes the file once.
2. `codex_tool_output_token_limit(home)` reads raw UTF-8 bytes and parses top-level `tool_output_token_limit` via `tomllib.loads()`, returning the integer value (excluding `bool`), or `None` when absent, non-integer, or unparseable.
3. `set_codex_tool_output_token_limit(home, limit)` requires a positive `int` (`limit >= 1`, excluding `bool`), reads raw UTF-8 bytes and parses any existing file via `tomllib.loads()`, updates an existing top-level `tool_output_token_limit` statement (preserving any trailing inline comment) or inserts `tool_output_token_limit = <limit>` before the first real table header without being misled by `[` lines inside multiline arrays or strings, validates the output with `tomllib.loads()`, backs up an existing file once, and writes the file.

### TUI wiring flow (`HarnessScreen`)

1. On mount, `HarnessScreen` reads `self.app._detect_harnesses()` to pre-check wired harnesses and reads `codex_tool_output_token_limit(self.app.home)` into `#codex-output-limit`.
2. On `Apply`, validates `#codex-output-limit` (blank or positive integer), ensures `self.app.draft` is loaded, refuses wiring with an inline error when `draft.source_path_invalid` is `True`, preserves `draft.source_path` whenever `draft.source_explicit` or `draft.source_path.exists()` (never silently substituting a different file on disk), and invokes `wire_claude_code(self.app.home, "global", config_path=config_path)`, `wire_codex(self.app.home, config_path=config_path, tool_output_token_limit=codex_limit)` (backing up the exact pre-Apply `config.toml` into `config.toml.bak` once when `config.toml` already exists, and creating no `.bak` when creating `config.toml` fresh), and `wire_opencode(self.app.home, config_path=config_path)` for each checked box.
3. Refreshes dashboard state and pops the screen.

## Limits

- `HarnessScreen` is additive-only: unchecking a harness checkbox leaves existing harness configuration untouched, and it wires Claude Code in `"global"` scope only (`"workspace"` scope is available via `wire_claude_code(project_root, "workspace")`).
- `wire_codex()` and `set_codex_tool_output_token_limit()` require an existing `~/.codex/config.toml` to parse as valid UTF-8 TOML 1.0 (rejecting bare `\r` line endings and non-table `mcp_servers` containers such as `[[mcp_servers]]`) before modifying it, leaving invalid or incompatible files untouched.

## Decision

[Non-Destructive Harness Wiring with Backups](../../adr/0600-non-destructive-harness-wiring-with-backups.md)
