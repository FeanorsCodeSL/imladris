# Contributing to Imladris

Use this guide to report a problem, set up a development checkout, or submit a pull request. Please follow the [code of conduct](CODE_OF_CONDUCT.md).

## Report a problem or suggest a feature

Search [existing issues](https://github.com/FeanorsCodeSL/imladris/issues) first. If you open a [new issue](https://github.com/FeanorsCodeSL/imladris/issues/new/choose), include a small example and explain what you expected. Replace real prompts, credentials, private URLs and session data with examples.

For suspected vulnerabilities, use the [private reporting process](SECURITY.md).

## Set up a development checkout

Fork the repository, clone your fork and create a branch from `main`. From the repository root, use [uv](https://docs.astral.sh/uv/) to prepare the Python 3.13 environment and run the offline suite. The tests use fake providers and need no API keys.

```sh
uv sync --locked --dev
uv run python -m pytest
```

To run a focused test while you work, pass a test path to pytest, for example `uv run python -m pytest orchestrator/tests/test_judge.py`.

## Submit a pull request

1. Keep the change focused. Use the [implementation map](docs/specification/implementation.md) to find the owning code and [engineering conventions](docs/specification/engineering/README.md#conventions) for style and testing.
2. Cover changed behavior with a regression test and update the [affected documentation](docs/DOCUMENTATION_GOVERNANCE.md#review-triggers). Keep [credentials](docs/specification/configuration/secrets-and-redaction.md) and local configuration out of the diff.
3. Run the [local checks](docs/agents/verify.md#gate-1-deterministic-checks-reference), including `python scripts/docs/check_knowledge_base.py`. GitHub also runs the [CI workflow](.github/workflows/ci.yml) on Ubuntu and Windows.
4. Open a pull request against `main`. Use the [pull request template](.github/PULL_REQUEST_TEMPLATE.md) to explain the impact, checks and any remaining uncertainty.
