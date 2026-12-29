# Security Policy

How to report security vulnerabilities in Imladris and where the repository documents its security boundaries.

## Supported Versions

Security fixes target the `main` branch.

## Reporting a Vulnerability

[Report a vulnerability privately on GitHub](https://github.com/FeanorsCodeSL/imladris/security/advisories/new). Keep details out of public issues and pull requests. The following information helps maintainers reproduce and assess the problem.

- affected version or commit, operating system and component
- reproduction steps
- expected impact
- whether non-default configuration is required

Never include live secrets, private URLs, or third-party data in vulnerability reports.

## Security Architecture References

Detailed present-tense contracts for Imladris's security boundaries live in the system specification:

- Transport posture, stdio surface, and input bounds: [MCP surface and lifespan](docs/specification/deliberation/mcp-surface-and-lifespan.md)
- Untrusted provider output handling, recursion guard, and log redaction: [Analysis judge and degradation](docs/specification/deliberation/analysis-judge-and-degradation.md)
- Data egress classification and fail-closed `local-only` enforcement: [Presets and egress](docs/specification/configuration/presets-and-egress.md)
- Environment-only credentials, `.env` parsing, and safe status redaction: [Secrets and redaction](docs/specification/configuration/secrets-and-redaction.md)
- Local session file containment, `0600` permissions, and explicit clearing: [Storage and locking](docs/specification/sessions/storage-and-locking.md)
