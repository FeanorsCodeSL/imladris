#!/usr/bin/env bash
set -euo pipefail

uv sync --locked --dev --python 3.13
uv run python -m compileall orchestrator -q
