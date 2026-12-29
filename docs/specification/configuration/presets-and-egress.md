# Presets and egress
[Configuration](README.md) · [System specification](../README.md)

Named preset load-time validation, URL-based egress classification (`is_local_base_url`), and the data egress boundary owned by `orchestrator/settings.py`. Runtime pre-flight execution, effective `panel` and `analysis_model` resolution, and `local-only` HTTP client enforcement live in [Panel fan-out and providers](../deliberation/panel-fanout-and-providers.md#pre-flight-and-plan-resolution).

## Egress classification

`is_local_base_url(base_url: str) -> bool` in `orchestrator/settings.py` classifies whether an endpoint is `on-prem` (local/LAN) or `off-prem` (remote) from the canonical HTTP client URL alone, failing closed (`False`) on any malformed or non-HTTP(S) input:

1. Parse `base_url` with `_parse_http_base_url(base_url)`: reject non-strings, empty strings, backslashes (`\`), whitespace or ASCII control characters (`< 32` or `127`), malformed `urlsplit` authority or non-ASCII-digit/out-of-range ports (outside `1..65535`), `httpx2.URL` parsing errors (`httpx2.InvalidURL`, `UnicodeDecodeError`, `ValueError`), schemes other than `http`/`https`, invalid IPv4/IPv6 literals, and non-IP hostnames that fail RFC 1123 label validation or end in an all-numeric or `0x`-hex label by returning `False`. Using `httpx2.URL.raw_host` normalizes Unicode domain separators (such as U+3002 `。`) and IDNA labels identically to the outbound HTTP client while preserving a trailing dot so absolute DNS names stay distinct from unqualified single-label names.
2. Return `True` when the canonical hostname (with an optional trailing dot removed) equals `"localhost"`.
3. Parse the canonical hostname via `ipaddress.ip_address()`: if it is a valid IPv4 or IPv6 literal, return `ip.is_loopback or ip.is_private`.
4. Return `True` when the raw canonical host has no trailing dot and `"." not in host` (an unqualified single-label intranet hostname such as `dgx-spark-01`; absolute trailing-dot names like `example.` stay `off-prem`).
5. Return `True` when the canonical hostname ends with `".local"` or `".internal"`; otherwise return `False` (`off-prem`).

Locality never depends on `api_key_env`: an authenticated loopback or LAN provider still classifies as `on-prem`, and a keyless cloud provider still classifies as `off-prem`. The same function drives `local-only` load validation, `safe_status()` (`"on-prem"` / `"off-prem"`), runtime pre-flight checks in [Deliberation](../deliberation/panel-fanout-and-providers.md#pre-flight-and-plan-resolution), `imladris doctor` (`[local]` / `[off-prem]`), and configurator `local-only` preset generation ([Configurator](../configurator/README.md)).

## Load-time preset validation

`_validate_preset(name, preset, enabled)` validates every preset in `ImladrisConfig.presets` against enabled providers:

1. Reject an empty `panel`, a `panel` with more than 8 members, or a `panel` containing duplicate provider IDs.
2. Reject any `panel` member missing from enabled providers or lacking `"panel"` in `roles`.
3. When `preset.analysis` is not `None`, require it to reference an enabled provider with `"judge"` in `roles`.
4. When `name == "local-only"`:
   - Reject any `panel` provider for which `is_local_base_url(base_url)` is `False`.
   - When `preset.analysis` is not `None`, reject it if `is_local_base_url(base_url)` is `False`.

`ImladrisConfig.validate_config()` also rejects any non-`None` `defaults.preset` (including `""`) that is absent from `presets`.

## Data egress boundary

- Every selected off-prem panel provider receives the full prompt, optional `CONTEXT:` block, and in session mode the reconstructed prior user/assistant turns from `~/.imladris/sessions/<thread_id>.json` ([Sessions](../sessions/README.md)).
- Any selected off-prem analysis judge receives the question plus every successful raw panel answer ([Deliberation](../deliberation/README.md)).
- Keeping prompts, replayed session history, and panel answers off cloud endpoints requires an all-local effective panel and a local (or unset) analysis judge. In addition, ordinary presets and unpreset calls use `trust_env=True` (honoring `HTTP_PROXY` / `HTTPS_PROXY`), whereas only the `local-only` preset enforces fail-closed locality checks across panel and judge and disables proxy environment inheritance (`trust_env=False`, rejecting proxy-capable injected HTTP clients in [Panel fan-out and providers](../deliberation/panel-fanout-and-providers.md#pre-flight-and-plan-resolution)).
- Operators confirm active provider egress before sensitive prompts via `imladris_status` or `imladris doctor`.

## Limits

- `is_local_base_url()` evaluates URL syntax only: it fails closed (`False`) on empty, malformed, schemeless, or non-HTTP(S) URLs, and it does not resolve DNS records (single-label, `.local`, and `.internal` hostnames are trusted as local).
- Imladris performs no host firewalling or OS network sandboxing; restricting outbound host connectivity remains an operator responsibility.
- Configurator edits that would invalidate `"local-only"` while `defaults.preset == "local-only"` are blocked in `orchestrator/cli/config_ops.py` ([Configuration operations and probes](../configurator/config-ops-and-probes.md)).

## Decision

[Fail-Closed Presets and URL-Based Local-Only Enforcement](../../adr/0002-fail-closed-presets-and-local-only-enforcement.md)
