# Contributing

How to contribute changes to Imladris. Read [Engineering](docs/specification/engineering/README.md) for coding conventions, scope, pull request formatting, and packaging rules, and [System specification](docs/specification/README.md) for capability behavior.

## Workflow and Checks

1. Follow the repository setup, packaging, and CI expectations in [Packaging and verification](docs/specification/engineering/packaging-and-verification.md).
2. Follow the coding, testing, scope, and pull request conventions in [Engineering conventions](docs/specification/engineering/README.md#conventions), and keep live secrets and `.env` files out of commits ([Secrets and redaction](docs/specification/configuration/secrets-and-redaction.md)).
3. Update every document listed under [Review triggers](docs/DOCUMENTATION_GOVERNANCE.md#review-triggers) in the same change as the code.
4. Run the deterministic Gate 1 checks listed in [Verification playbook](docs/agents/verify.md#gate-1-deterministic-checks-reference), including `python scripts/docs/check_knowledge_base.py`, before opening a pull request.
