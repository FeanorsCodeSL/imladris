# Verification playbook

How to prove a change against the running system. `verify` reads this page for Gate 2.

## Prerequisites and environment setup/teardown

- Python `3.13` and `uv` on `PATH`.
- Sync the local virtual environment from the repository root:
  - `uv sync --locked --dev` (or after updating dependencies: `uv sync --dev`).
- Isolate user-level state during live checks so real `~/.imladris/` config, `.env`, sessions, model catalog cache, and harness configs are never touched:
  - Set `HOME` (and `USERPROFILE` on Windows, because `expand_user_path()` checks `HOME` before `Path.home()`) to a temporary run-owned directory, optionally pointing `IMLADRIS_CONFIG` to a temporary config file inside that directory, and remove the temporary directory when the check completes. Setting `IMLADRIS_CONFIG` alone does not isolate `~/.imladris/.env`, sessions, catalog cache, or harness files.
- Stdio MCP checks spawn `python -m orchestrator.mcp_server` as a child subprocess and exit cleanly when the client context closes; no background daemon or listening port is left running.

## Fast per-ticket / per-bug live checks

Run targeted live checks against the real CLI and stdio MCP subprocess (never against paid remote endpoints):

1. **Stdio MCP smoke check**:
   - Windows: `pwsh -NoProfile -File scripts/smoke.ps1` (with `$env:PYTHON = ".venv\Scripts\python.exe"` or `uv run`)
   - POSIX: `PYTHON=".venv/bin/python" sh scripts/smoke.sh`
   - Expected signal: prints `tools: ['imladris', 'imladris_clear_sessions', 'imladris_status']` and `stdio MCP surface OK` with exit code `0`.
2. **CLI entry points against an isolated config**:
   - `uv run imladris --help` — exits `0`, prints command usage.
   - `uv run imladris doctor` (with `IMLADRIS_CONFIG` pointing to a temp config and isolated `HOME`) — exits `0` for valid config (or `1` with actionable issues for broken config), leaks no secret values or `api_key_env` names.
   - `uv run imladris clear-sessions <bad_id>` — exits `1` with a clean error message (no Python traceback).
3. **Stdio end-to-end tool call against a local disposable config**:
   - Spawn `python -m orchestrator.mcp_server` via `fastmcp.Client` with a temp config pointing at an unreachable local port (`http://127.0.0.1:9/v1`) or an unknown preset; confirm `imladris_status` redacts secrets, `imladris` fails closed on unknown presets, and unreachable panels return a typed `all_panels_failed` envelope.

## Human-gated full sweeps

Never run without explicit user instruction:

- Live deliberation or probe calls against paid external LLM provider APIs (`openai`, `openrouter`, `deepseek`, `minimax`, `groq`, `together`, `fireworks`, `mistral`, `opencode`).
- Running `scripts/install.sh` or `scripts/install.ps1` (modifies the user's global `uv tool` environment and shell `PATH`).
- Live `imladris refresh-catalog` against `https://models.dev/api.json` writing into the user's real `~/.imladris/model-catalog-cache.json`.

## Gate 1 deterministic checks reference

Focused ticket checks cover affected modules, exact `pytest` filters proving new and changed behavior (confirming selected count > 0), and verifying affected docs/links. Workers never run the full test suite.

The coordinator runs complete Gate 1 once per integrated wave from the repository root before marking tickets done or starting dependent work:

- `uv run ruff check orchestrator`
- `uv run ruff format --check orchestrator`
- `uv run python -m compileall orchestrator -q`
- `uv run python -m pytest`
- `python scripts/docs/check_knowledge_base.py`

Resources and cleanup:

- `.venv/`, `.pytest_cache/`, and `.ruff_cache/` are shared repo-local caches; never purge shared `uv` caches.
- Each parallel ticket runs in its own isolated worktree under `.worktrees/<ticket-branch>` (ignored by Git) with separate temporary test directories (`tmp_path`); remove clean ticket worktrees after merging onto the integration branch.
- Revalidate failed, missing, and affected checks after any fix; run the full Gate 1 inventory fresh whenever impact or input identity is uncertain.
