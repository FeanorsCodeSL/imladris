# Glossary

The language of Imladris: the words its users, its documentation and its code share. A term another repository owns is linked to that repository's glossary, not defined here. Type names are not terms; the [system specification](docs/specification/README.md) names them.

## Language

### Deliberation

**Deliberation**:
One end-to-end invocation of the `imladris` tool spanning pre-flight validation, concurrent panel fan-out, optional API-side analysis, advisory budget and cost reporting, and Markdown rendering.
_Avoid_: completion [a single model call], session [a multi-turn thread stored on disk].

**Panel**:
The 1 to 8 independent model providers queried concurrently during one deliberation to produce candidate answers.
_Avoid_: committee [informal], ensemble [model weight averaging], council [the full workflow including the analysis judge and native author].

**Analysis judge**:
The API-side model assigned the judge role that compares successful panel answers at temperature 0 and returns structured findings (consensus, contradictions, partial coverage, unique insights, blind spots, and confidence notes) attributed to real provider identifiers.
_Avoid_: curator [filtering or rewriting panel evidence], synthesizer [authoring final prose], summarizer [condensing answers into a reply].

**Native author**:
The harness's own active model that invokes `imladris` and writes the final response to the user from the structured analysis and all raw panel answers.
_Avoid_: host judge [confuses final authoring with API-side analysis], sampling callback [server-initiated MCP sampling].

**Raw answers**:
The unmodified text responses from every panel provider that succeeded in a deliberation, returned unconditionally alongside the analysis so the native author can inspect all evidence directly.
_Avoid_: curated evidence [a second filtering pass], anonymized responses [masked provider identities].

**Overall deadline**:
The single wall-clock time budget shared across all panel provider attempts, retry backoffs, and the analysis judge call within one deliberation.
_Avoid_: per-provider timeout [caps a single provider attempt inside the remaining overall deadline].

**Advisory cost estimate**:
A best-effort USD estimate over panel and judge calls derived from user-configured per-million-token pricing and reported or character-estimated token counts, accompanied by priced, unpriced, and estimated call coverage counts.
_Avoid_: billing total [exact provider invoice reconciliation], authoritative cost [guaranteed spend].

**Contract-stable failure envelope**:
A structured deliberation response returned when pre-flight validation, configuration loading, recursion depth limits, or all panel providers fail, preserving the standard metadata fields alongside a typed failure category and rendered Markdown summary.
_Avoid_: unhandled tool exception [aborts the MCP call without deliberation metadata].

### Council sessions

**Council session**:
A multi-turn deliberation thread stored locally on the host so follow-up turns replay earlier questions and answers to the panel.
_Avoid_: chat session [an interactive harness conversation without a saved council thread], server session [an MCP transport connection].

**Thread identifier**:
The stable, path-safe name that identifies one saved council session file and links follow-up turns to it.
_Avoid_: session token [an authentication credential], conversation key [a harness-internal UI identifier].

**Prior answer**:
The final answer authored by the harness native model for the latest saved turn, supplied on the next turn so the session records what the user received.
_Avoid_: raw answer [an unedited panel member response], judge summary [the structured analysis produced by the analysis judge].

**History compaction**:
The automatic omission of the oldest stored turns from a panel member's replayed history to reduce the request toward the configured turn limit and that member's context target, while keeping the system prompt and current turn intact.
_Avoid_: session pruning [deleting session files from disk], truncation [cutting the current prompt or system instructions].

### Configuration

**Off-prem egress**:
Outbound traffic to a configured provider endpoint whose URL resolves syntactically to a remote host outside this machine and local network, receiving prompts, context, or panel answers.
_Avoid_: remote secret provider [implies credentials decide locality instead of the endpoint URL], cloud-only [misses third-party hosted endpoints].

**On-prem egress**:
Outbound traffic to a provider endpoint classified as local from its URL: loopback, localhost, private IP address, single-label intranet hostname, or `.local`/`.internal` domain.
_Avoid_: keyless provider [local endpoints may require API keys and remain on-prem].

**Preset**:
A named configuration entry pairing a 1 to 8 member panel roster with an optional analysis judge for reuse across deliberations.
_Avoid_: profile [absent from Imladris config and tools], route [Imladris is not a gateway].

**Local-only preset**:
The reserved `local-only` preset whose panel members and analysis judge must all have on-prem endpoints and whose runtime execution bypasses proxy environment variables and fails closed on any off-prem override.
_Avoid_: offline mode [local-only still calls local or LAN HTTP endpoints].

**Environment-only secret**:
A provider credential stored in the process environment or `~/.imladris/.env` and referenced from configuration files solely by environment variable name, never by literal value.
_Avoid_: inline key [credentials stored in config files], API token field [conflates env-var reference with secret value].

**Safe status**:
The redacted, zero-network configuration snapshot exposing defaults, provider roles, boolean secret requirement flags, sorted header names, egress classification, presets, pricing, and advisory budgets without secret values, environment variable names, or header values.
_Avoid_: health probe [performs outbound liveness requests].

### Catalog and budget

**Model catalog**:
The offline-first registry of provider model metadata (display names and context-window sizes) built by layering the bundled seed, the local `models.dev` cache, and optional per-call live endpoint metadata.
_Avoid_: provider plugin registry [implies loading executable catalog packages], endpoint preset list [the configurator's base-URL preset catalog].

**Bundled seed**:
The static JSON model-metadata file shipped inside the installed package so context-window lookups succeed without network access or a local cache file.
_Avoid_: hardcoded defaults [Python constants rather than packaged data], live catalog [network fetches].

**Context window**:
The maximum input-plus-output token capacity of a provider's model, resolved from a manual override first, then discovered endpoint or catalog metadata, then the model catalog.
_Avoid_: max tokens [the per-call output-token limit], context length [alternate phrase for context window].

**Advisory context budget**:
A non-blocking estimate of how much of a provider's context window a request or default output allowance consumes, classified as green, amber, red, or unknown against configured warning and error ratios.
_Avoid_: quota [billing or rate limits], hard limit [blocking enforcement].

### Configurator

**Configurator**:
The `imladris` terminal application and CLI toolset that manages council members, roles, execution defaults, restricted `.env` secrets, live endpoint probes, and harness wiring.
_Avoid_: wizard [a one-time setup flow rather than an inspect-and-edit tool], dashboard [only the landing screen].

**Harness wiring**:
Registering the `imladris-mcp` stdio server entry in a host harness configuration file after backing up the existing file and preserving unrelated settings.
_Avoid_: plugin installation [installing a binary plugin into the harness], global sync [updating unselected harnesses].

**Provider preset**:
A data-only endpoint template in the configurator catalog supplying a conventional API base URL, provider kind, and environment variable name when adding a council member.
_Avoid_: council preset [a saved panel and judge grouping in configuration], default council [a pre-selected council shipped by default].

**Connection probe**:
A minimal live chat completion ping and optional model-list request run from the configurator to verify endpoint reachability, authentication, and model availability without exposing secret values.
_Avoid_: health check [overlaps with offline `imladris doctor`], deliberation [panel fan-out plus analysis judge].

**Manual config repair**:
The read-only dashboard state entered when the configuration file has syntax errors or malformed records, disabling mutating actions until the file is fixed on disk.
_Avoid_: crash recovery [exiting on error], reset mode [automatically overwriting malformed files].
