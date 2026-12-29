# CLI subcommands and installers
[Configurator](README.md) · [System specification](../README.md)

This topic owns `orchestrator/cli/app.py` command dispatch, the headless `imladris` subcommands, and the `scripts/install.sh` and `scripts/install.ps1` installers. Read it before changing CLI arguments, `doctor` output, exit codes, or installation steps.

## Console entry points

`pyproject.toml` exposes two `[project.scripts]` console commands:

- `imladris` -> `orchestrator.cli.app:main`
- `imladris-mcp` -> `orchestrator.mcp_server:main` (owned by [Deliberation](../deliberation/README.md))

## Subcommand dispatch (`main`)

`orchestrator/cli/app.py::main(argv=None)` inspects `args` without importing Textual unless `args` is empty:

1. Empty arguments (`[]`): imports `ImladrisApp` from `orchestrator.cli.tui`, executes `ImladrisApp().run()`, and returns `0` when the result is `None` or `int(result)` otherwise.
2. `-h` or `--help` (with no extra arguments), or `<known-subcommand> -h`/`--help`: prints `HELP` to stdout and returns `0`.
3. `doctor` (no extra arguments): runs `doctor()` and returns `0` or `1`.
4. `refresh-catalog` (no extra arguments): runs `refresh_catalog_command()` and returns `0` or `1`.
5. `clear-sessions` (optional single `thread_id`, or `-- <thread_id>` for thread identifiers starting with `-`): runs `clear_sessions_command(...)` and returns `0` or `1`.
6. Any unrecognized flag, unknown subcommand, or unexpected extra argument: prints a usage error pointing to `imladris --help` on stderr without importing Textual and returns `2`.

`main()` does not accept a `--config` flag; config path resolution follows `IMLADRIS_CONFIG` and the standard file search order defined in [Configuration](../configuration/README.md).

## `imladris doctor`

`doctor()` produces a secret-free diagnostic report of the active configuration and wired harnesses:

1. Calls `load_env_file()` to populate unset environment variables from `~/.imladris/.env`, then calls `detect_wired_harnesses(expand_user_path("~"))` ([Harness wiring](harness-wiring.md)).
2. Calls `load_config()`.
3. If `load_config()` raises any exception, `doctor()` prints `No usable Imladris config found: <safe_config_error(exc)>`, loads a partial `Draft` via `load_draft()`, prints each issue from `compute_issues(draft, wired, include_env_names=False)` as `- <label> -> <action>`, prints `Run \`imladris\` to create or repair one.`, and returns `1`.
4. If `load_config()` succeeds, `doctor()` loads a `Draft`, computes redacted issue labels with `include_env_names=False`, prints `doctor_report(config, wired, issues)`, and returns `0`.

`doctor_report()` formats:

- Enabled council members only, one line per provider: `  - <id>: roles=<csv> model=<model> ctx=<window|?> [local|off-prem]`. Locality comes from `is_local_base_url(p.base_url)` ([Configuration](../configuration/README.md)) and context window comes from `resolve_provider_context_window(p)` ([Catalog and budget](../catalog-and-budget/README.md)).
- `Default analysis (judge)`, `Default preset`, `Budget thresholds: <warn>%/<err>%`, and `Presets` when any exist.
- `Wired harnesses:` with `yes`/`no` for `claude-code`, `codex`, and `opencode`.
- `Configuration issues:` when non-empty.

Neither `doctor()` nor `doctor_report()` outputs secret values, header values, or `api_key_env` names.

## `imladris refresh-catalog`

`refresh_catalog_command()` calls `refresh_cache_if_stale(force=True)` ([Catalog and budget](../catalog-and-budget/README.md)):

1. When `result.refreshed` is true, prints `Refreshed model catalog: <N> models cached.` and returns `0`.
2. When `result.error` is set, prints `Model catalog refresh skipped: <error>; <N> cached/seed models available.` and returns `1`.
3. Otherwise prints `Model catalog already fresh: <N> cached/seed models available.` and returns `0`.

## `imladris clear-sessions [thread_id]`

`clear_sessions_command(thread_id=None)` calls `orchestrator.sessions.clear_sessions(thread_id=thread_id)` ([Sessions](../sessions/README.md)):

1. On success, prints `Cleared <count> session <thread_id>.` (when `thread_id` is supplied) or `Cleared <count> sessions.` (when omitted) to stdout and returns `0`.
2. On `ValueError` (invalid `thread_id`), prints `Invalid thread_id: <exc>` to stderr with nothing on stdout and returns `1`.

## Installers (`scripts/install.sh` and `scripts/install.ps1`)

Both installers provision `imladris` and `imladris-mcp` as a `uv` tool on Python 3.13:

1. Resolve the package source:
   - `scripts/install.sh` reads `IMLADRIS_SOURCE`, then `IMLADRIS_REPO`, defaulting to `https://github.com/FeanorsCodeSL/imladris`.
   - `scripts/install.ps1` reads `-Source`, then `$env:IMLADRIS_SOURCE`, then `$env:IMLADRIS_REPO`, defaulting to `https://github.com/FeanorsCodeSL/imladris`.
   - Values starting with `git+` or `file:` pass through unchanged; `http://`, `https://`, and `ssh://` URLs gain a `git+` prefix; existing local directories resolve to an absolute path.
2. When the resolved package spec starts with `git+`, verify `git` exists on `PATH` and fail fast if absent.
3. If `uv` is missing, download and run Astral's official installer (`https://astral.sh/uv/install.sh` on POSIX; `https://astral.sh/uv/install.ps1` via `$env:TEMP\uv-install.ps1` on Windows) and prepend `~/.local/bin` (or `$env:USERPROFILE\.local\bin`) and `uv tool dir --bin` to `PATH`.
4. Locate Python 3.13 via `uv python find 3.13`:
   - `scripts/install.sh` runs `uv python install 3.13` when `uv python find 3.13` returns empty output.
   - `scripts/install.ps1` uses `Invoke-UvCapture -AllowFailure` (temporarily relaxing `$ErrorActionPreference` and checking `$LASTEXITCODE` and null output before trimming) so missing Python 3.13 cleanly triggers `uv python install 3.13` under both PowerShell 7 and Windows PowerShell 5.1.
5. Remove stale tool state (`uv tool uninstall imladris`, `uv cache clean imladris`, ignoring absence), install with `uv tool install --force --reinstall --refresh --python <python_3.13> <package_spec>` (checking exit status), and run `uv tool update-shell`.
6. Verify the installed `imladris` (or `imladris.exe`) binary exists and `imladris --help` exits `0`; on launch failure, report the `<tool_dir>/imladris/pyvenv.cfg` path (when `uv tool dir` resolves) and exit non-zero.

### Installing from a local checkout

To install and test from a local repository checkout instead of GitHub, pass the checkout directory to the installer:

```bash
# macOS / Linux
IMLADRIS_SOURCE="$(pwd)" sh ./scripts/install.sh
```

```powershell
# Windows
.\scripts\install.ps1 -Source .
```

## Limits

- `main()` does not accept a `--config` flag; pass configuration paths via `IMLADRIS_CONFIG`.
- `doctor()` returns `0` when `load_config()` succeeds even if non-blocking `Configuration issues:` (such as `No harness wired` or `Judge: not assigned`) appear in the report.
- `git+` install sources require `git` on `PATH`.

## Decision

[Installer-Managed uv Tool Distribution](../../adr/0601-installer-managed-uv-tool-distribution.md), [Fail-Closed Presets and URL-Based Local-Only Enforcement](../../adr/0002-fail-closed-presets-and-local-only-enforcement.md)
