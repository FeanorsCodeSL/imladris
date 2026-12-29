# Packaging and verification
[Engineering](README.md) · [System specification](../README.md)

Package metadata, dependency constraints, build package-data, CI matrix, smoke and cloud setup scripts, static analysis configuration, and the vendored knowledge-base checker. Read this page before changing `pyproject.toml`, `uv.lock`, `.python-version`, `.github/workflows/ci.yml`, `scripts/smoke.{sh,ps1}`, `scripts/codex-cloud-setup.sh`, `sonar-project.properties`, or `docs/knowledge-base.json`.

## Package metadata and dependencies

`pyproject.toml` defines the `imladris` distribution (`version = "0.1.0"`, `license = "MIT"`, `requires-python = ">=3.13"`) built with `setuptools>=68` (`setuptools.build_meta`). `orchestrator/__init__.py` resolves `__version__` through `importlib.metadata.version("imladris")` with `"0.1.0"` as its package-not-found fallback, verified by `orchestrator/tests/test_smoke.py::test_package_imports`.

- `.python-version` pins `3.13` (the minor series rather than a single patch release so local Python 3.13.x installs and Codex cloud environments share one target).
- `uv.lock` (`version = 1`, `requires-python = ">=3.13"`) locks the full dependency graph across Windows and POSIX platforms for reproducible `uv sync --locked --dev` installs.
- `[tool.setuptools.packages.find]` includes `orchestrator*` and excludes `orchestrator.tests*`.
- `[tool.setuptools.package-data]` ships two non-Python assets inside wheels and source distributions:
  - `"orchestrator.cli.tui" = ["*.tcss"]` (`orchestrator/cli/tui/app.tcss`)
  - `"orchestrator.data" = ["*.json"]` (`orchestrator/data/model_catalog_seed.json`)
- `[project.scripts]` exposes two console entry points:
  - `imladris` → `orchestrator.cli.app:main`
  - `imladris-mcp` → `orchestrator.mcp_server:main`

### Runtime dependencies (`[project].dependencies`)

| Package | Constraint | Role |
|---|---|---|
| `fastmcp` | `>=4.0,<5.0` | MCP stdio server, tools, and prompts (`orchestrator/mcp_server.py`) |
| `openai` | `>=3.0,<4.0` | Async OpenAI-compatible chat client for panel and judge calls (`orchestrator/providers/openai_compatible.py`) |
| `httpx2` | `>=2.12,<3.0` | Shared async and sync HTTP transport for lifespan clients, catalog refreshes, and CLI probes |
| `pydantic` | `>=2.10,<3.0` | Typed request/response models and configuration validation |
| `PyYAML` | `>=6.0,<7.0` | YAML configuration loading (`orchestrator/settings.py`) |
| `structlog` | `>=24.1` | Structured stderr logging with secret redaction (`orchestrator/observability.py`) |
| `textual` | `>=8.2,<9.0` | Full-screen configurator TUI (`orchestrator/cli/tui/`) |

### Development dependencies (`[dependency-groups].dev`)

| Package | Constraint | Role |
|---|---|---|
| `pytest` | `>=9.0,<10.0` | Offline test runner (`testpaths = ["orchestrator/tests"]`, `addopts = "-v"`) |
| `pytest-asyncio` | `>=1.0,<2.0` | Async test execution (`asyncio_mode = "auto"`, `function`-scoped fixture and test loops) |
| `coverage` | `>=7.5,<8.0` | Coverage collection (`coverage.xml`) |
| `ruff` | `>=0.15,<1.0` | Linter (`E`, `F`, `I`, `UP`, `B`, `ASYNC`; `target-version = "py313"`; `line-length = 100`) and formatter |
| `anyio` | `>=4.0,<5.0` | Async runtime helper for stdio smoke checks and async tests |

Packaging and HTTP transport consolidation are governed by [Migrate to httpx2 and Unified uv Packaging](../../adr/0001-httpx2-and-unified-uv-packaging.md).

## Continuous integration workflow

`.github/workflows/ci.yml` triggers on `push` and `pull_request` events targeting `main`. Its `build-test` job runs across a two-OS matrix (`ubuntu-latest`, `windows-latest`) with `fail-fast: false` in the following sequence:

1. Check out the repository (`actions/checkout@v7`), configure Python `3.13` (`actions/setup-python@v7`), and configure `uv` with caching (`astral-sh/setup-uv@v7`).
2. `Sync dependencies`: `uv sync --locked --dev`.
3. `Ruff lint`: `uv run ruff check orchestrator`.
4. `Ruff format check`: `uv run ruff format --check orchestrator`.
5. `Compile sources`: `uv run python -m compileall orchestrator -q`.
6. `Check knowledge base`: `python scripts/docs/check_knowledge_base.py`.
7. `Test`: `uv run python -m pytest`.
8. Run the platform smoke check: `sh scripts/smoke.sh` when `runner.os != 'Windows'`, or `pwsh -NoProfile -File scripts/smoke.ps1` when `runner.os == 'Windows'`.

Local Gate 1 commands and live verification rules live in [Verification playbook](../../agents/verify.md).

## Smoke, cloud setup, and static analysis scripts

- **Stdio MCP smoke scripts (`scripts/smoke.sh`, `scripts/smoke.ps1`):**
  1. Resolve the interpreter from `$PYTHON` (POSIX) or `$env:PYTHON` (PowerShell), defaulting to `.venv/bin/python` or `.venv\Scripts\python.exe` inside the repository root with cross-platform fallback.
  2. Spawn `python -m orchestrator.mcp_server` over stdio via `fastmcp.Client` under `anyio.run`.
  3. Call `client.list_tools()`, assert `{"imladris", "imladris_status", "imladris_clear_sessions"} <= set(names)`, print the sorted tool list and `stdio MCP surface OK`, and exit non-zero on failure.
- **In-process smoke tests (`orchestrator/tests/test_smoke.py`):** Verify `orchestrator.__version__ == "0.1.0"`, the in-memory MCP tool surface via `fastmcp.Client(mcp)`, and byte-for-byte parity between `.agents/skills/imladris-deliberate/SKILL.md` and `.claude/skills/imladris-deliberate/SKILL.md`.
- **Codex cloud setup (`scripts/codex-cloud-setup.sh`):** Runs `bash` with `set -euo pipefail` to bootstrap cloud task environments via `uv sync --locked --dev --python 3.13` and `uv run python -m compileall orchestrator -q`.
- **Local SonarQube configuration (`sonar-project.properties`):** Configures `sonar.projectKey=imladris_local`, `sonar.sourceEncoding=UTF-8`, `sonar.python.version=3.13`, `sonar.sources=orchestrator`, `sonar.tests=orchestrator/tests`, `sonar.test.inclusions=orchestrator/tests/**/*.py`, `sonar.coverage.exclusions=orchestrator/tests/**,scripts/**`, `sonar.exclusions=orchestrator/tests/**,**/__pycache__/**,**/.venv/**,**/.pytest_cache/**,**/.ruff_cache/**,**/.scannerwork/**,**/pytest-of-*/**,models/**`, and `sonar.python.coverage.reportPaths=coverage.xml`.

Offline testing seams and transport mocking are governed by [Protocol Seams and Deterministic Offline Test Doubles](../../adr/0700-protocol-seams-and-deterministic-offline-tests.md).

## Knowledge-base checker and configuration

`scripts/docs/check_knowledge_base.py` is the vendored Python standard-library documentation checker (`CHECKER_VERSION = "1.0.0"`, requires Python 3.11+). Run `python scripts/docs/check_knowledge_base.py [--config docs/knowledge-base.json] [--format text|json] [--version]` from the repository root; it exits `0` when clean, `1` on findings (`<path>:<line>: <RULE-ID> <message>`), and `2` on unreadable config or invalid patterns.

`docs/knowledge-base.json` sets Imladris's checker configuration:

| Key | Value / behavior |
|---|---|
| `checker_version` | `"1.0.0"` matching `CHECKER_VERSION` in `scripts/docs/check_knowledge_base.py` |
| `user_facing` | `true` (enforces `docs/specification/stories.md`, `KB-CONTRACT`, and `KB-STORY`) |
| `source_areas` | `["orchestrator/*", "config", "scripts/*", ".agents/skills/*"]`, mapped in [Implementation map](../implementation.md) |
| `test_roots` | Scopes `KB-STORY` citation scanning when `story_citation_patterns` is populated |
| `story_citation_patterns` | `[]` (tests under `orchestrator/tests/` do not annotate story IDs) |
| `external_state` | `[]` |
| `history_homes` | `["docs/adr/**", "CHANGELOG.md", "plans/**"]` (exempt from `KB-HISTORY`) |
| `excluded` | Markdown path globs omitted from checker rules |
| `generated` | `[".claude/skills/imladris-deliberate/SKILL.md"]` (derived mirror consumed by Claude Code discovery and verified by `test_skill_mirrors_are_byte_identical`; `KB-GENERATED` rejects links targeting it) |
| `ticket_key_pattern` | `null` (local plan tracking under `plans/` without external tracker keys) |

Review triggers and ownership rules enforced by the checker live in [Documentation governance](../../DOCUMENTATION_GOVERNANCE.md).
