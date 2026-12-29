# Third-Party Notices

This file records the third-party components intentionally referenced by the
Imladris source distribution. It is engineering inventory, not legal advice. The
repository does not vendor Python wheels or model weights; distributors should
attach their own generated SBOM for the exact artifacts they ship.

## Python Packages

| Package | Purpose | License |
|---|---|---|
| fastmcp | MCP server SDK (stdio, v4 / MCP SDK v2) | Apache-2.0 |
| openai | OpenAI-compatible async chat client (v3, panel providers + analysis judge) | Apache-2.0 |
| httpx2 | async/sync HTTP client underlying OpenAI SDK v3, FastMCP v4, catalog, and probes | BSD-3-Clause |
| pydantic | typed models + config validation | MIT |
| PyYAML | YAML provider-list parsing | MIT |
| structlog | structured logging | Apache-2.0 / MIT |
| textual | full-screen configurator TUI | MIT |
| pytest / pytest-asyncio / anyio / coverage / ruff | tests + lint (dev) | MIT / Apache-2.0 |

## Provider Endpoints

Imladris calls operator-configured HTTP endpoints (local vLLM, OpenRouter,
MiniMax, DeepSeek, …) over the OpenAI-compatible `/v1/chat/completions` API. It
does not vendor or redistribute those services or their models; operators are
responsible for honouring each provider's terms and each model's license.
