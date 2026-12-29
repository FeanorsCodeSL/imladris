# Deliberation
[Deliberation](../README.md) · [User stories](../../stories.md)

What a person can do when convening a one-shot council deliberation, recovering from partial provider or judge failures, enforcing local-only privacy, and checking council readiness without exposing secrets.

## User Stories

### One-shot deliberation

#### DEL-01 — Run a one-shot deliberation and receive structured analysis plus raw answers

**Story.** As a developer using an AI coding assistant, I want to ask a council of independent models a hard question and receive both a structured breakdown and every model's raw answer, so that my assistant can write a balanced final answer without smoothing away disagreements.

- **AC1:** Given a configured panel and analysis judge, when the assistant lists available prompts and invokes the deliberation tool, then the `/council` prompt is exposed and the tool returns a structured analysis, every successful model's raw answer, and a readable Markdown summary containing both sections.
- **AC2:** Given the deliberation tool schema and request model, when bounds are inspected or out-of-range inputs are submitted (out-of-range temperature at the MCP boundary, or out-of-range panel size, context, or prior answer on the request model), then the tool advertises its input limits and rejects invalid inputs.
- **AC3:** Given a completed deliberation, when the response returns, then it includes an advisory cost estimate with priced, unpriced, and estimated call coverage alongside per-model context budget status.

### Graceful degradation

#### DEL-02 — Keep working when some panel models or the judge fail

**Story.** As a developer deliberating across multiple model providers, I want partial outages or invalid judge output to return the usable answers with clear status metadata rather than crashing the request, so that I still get value from the models that answered.

- **AC1:** Given a panel where one model succeeds and another fails, when the deliberation runs, then `ok` and `failed` counts plus per-provider `ok`/`error` statuses are recorded and the successful answers are still analyzed.
- **AC2:** Given a panel where every model fails, when the deliberation finishes, then the judge is skipped, failed panel calls are excluded from advisory cost counts, and the response returns a deterministic failure category (`insufficient_credits`, `rate_limited`, or `all_panels_failed`) with a readable summary instead of crashing.
- **AC3:** Given successful panel answers and a judge that fails, exceeds the deadline, lacks the judge role, or returns malformed or schema-invalid output, when the deliberation finishes, then the judge error is recorded, failed judge calls are excluded from advisory cost estimates, and every successful raw panel answer still returns.

### Privacy and status visibility

#### DEL-03 — Keep sensitive prompts on-prem with the local-only preset

**Story.** As a developer working with confidential material, I want to select the `local-only` preset and be sure that undefined presets, cloud overrides, and machine proxy settings cannot send my prompt off the local network, so that sensitive questions stay on-prem.

- **AC1:** Given a preset name not defined in configuration (including an undefined empty string `""`), when a deliberation is requested, then it fails closed before contacting any model or changing saved session history.
- **AC2:** Given the `local-only` preset and a request override, default judge, malformed URL, or remote hostname (including Unicode domain separators or trailing-dot absolute domains) pointing off-prem, or an explicit config path pointing to a missing file, when configuration loads or a deliberation is requested, then it fails closed before contacting any model or changing saved session history.
- **AC3:** Given the `local-only` preset with local models on a machine that defines proxy environment variables, when the deliberation runs, then it connects directly without honoring environment proxies and completes using only local models.

#### DEL-04 — Inspect council readiness and egress without exposing secrets

**Story.** As a developer checking my council before sending a prompt, I want to inspect the active models, whether each endpoint is on-prem or off-prem, and whether secrets are required without ever revealing credentials or secret variable names, so that I can verify privacy safely inside my chat session.

- **AC1:** Given a valid configuration with local and remote providers that use API keys, when I check council status, then each provider shows its on-prem or off-prem egress label and whether a secret is required, while secret values and secret variable names never appear.
- **AC2:** Given a broken configuration (missing credentials, custom authorization headers, malformed YAML, or an unreadable config path), when I check council status or call the deliberation tool, then a redacted error returns instead of crashing and neither the status/config-error response nor server logs expose secret values, secret variable names, config file contents, host paths, or raw upstream error bodies.

## Test contract

| Story | Criterion | Test |
|---|---|---|
| DEL-01 | AC1 | `orchestrator/tests/test_mcp.py::test_tool_surface_and_council_prompt`, `orchestrator/tests/test_panel.py::test_all_ok_returns_analysis_and_raw`, `orchestrator/tests/test_panel.py::test_markdown_carries_analysis_and_raw_answers` |
| DEL-01 | AC2 | `orchestrator/tests/test_mcp.py::test_input_schema_advertises_bounds_enums_descriptions`, `orchestrator/tests/test_mcp.py::test_out_of_range_arg_rejected_at_protocol_boundary`, `orchestrator/tests/test_models.py::test_panel_is_bounded_one_to_eight`, `orchestrator/tests/test_models.py::test_context_and_prior_answer_are_bounded` |
| DEL-01 | AC3 | `orchestrator/tests/test_panel.py::test_cost_basis_is_advisory_with_coverage`, `orchestrator/tests/test_panel.py::test_budget_meta_uses_context_window`, `orchestrator/tests/test_costing.py::test_missing_usage_falls_back_to_char_estimate` |
| DEL-02 | AC1 | `orchestrator/tests/test_panel.py::test_partial_results_one_provider_fails` |
| DEL-02 | AC2 | `orchestrator/tests/test_panel.py::test_all_panels_failed_short_circuits`, `orchestrator/tests/test_panel.py::test_all_panels_failed_excludes_failed_calls_from_cost_basis`, `orchestrator/tests/test_panel.py::test_failure_taxonomy_classification`, `orchestrator/tests/test_panel.py::test_classification_is_deterministic_and_credentials_safe`, `orchestrator/tests/test_mcp.py::test_imladris_returns_clean_short_circuit_when_unreachable` |
| DEL-02 | AC3 | `orchestrator/tests/test_panel.py::test_degradation_analysis_failure_keeps_raw`, `orchestrator/tests/test_panel.py::test_failed_judge_call_is_excluded_from_cost_basis`, `orchestrator/tests/test_panel.py::test_request_analysis_model_must_be_judge_role`, `orchestrator/tests/test_judge.py::test_malformed_analysis_json_degrades`, `orchestrator/tests/test_judge.py::test_failed_judge_status_records_no_usage`, `orchestrator/tests/test_judge.py::test_slow_judge_exceeding_deadline_degrades_to_analysis_error`, `orchestrator/tests/test_panel.py::test_judge_huge_int_and_deeply_nested_json_degrade_cleanly` |
| DEL-03 | AC1 | `orchestrator/tests/test_panel.py::test_unknown_preset_fails_closed_with_zero_outbound_hits_and_no_session_mutation`, `orchestrator/tests/test_panel.py::test_empty_preset_fails_closed_without_calling_providers_or_mutating_session` |
| DEL-03 | AC2 | `orchestrator/tests/test_panel.py::test_local_only_rejects_remote_panel_override_before_session_mutation`, `orchestrator/tests/test_panel.py::test_local_only_rejects_remote_analysis_override_before_session_mutation`, `orchestrator/tests/test_panel.py::test_local_only_rejects_inherited_remote_default_judge_before_session_mutation`, `orchestrator/tests/test_panel.py::test_local_only_rejects_unicode_separator_remote_url_with_zero_transport_calls`, `orchestrator/tests/test_panel.py::test_local_only_rejects_trailing_dot_remote_url_with_zero_transport_calls`, `orchestrator/tests/test_config.py::test_is_local_base_url_fails_closed_on_invalid_urls_and_provider_rejects_bad_base_url`, `orchestrator/tests/test_config.py::test_trailing_dot_absolute_hostname_classifies_off_prem_and_rejected_by_local_only`, `orchestrator/tests/test_config.py::test_load_config_fails_closed_when_explicit_path_or_env_is_missing` |
| DEL-03 | AC3 | `orchestrator/tests/test_mcp.py::test_lifespan_local_only_uses_direct_no_proxy_client`, `orchestrator/tests/test_panel.py::test_local_only_bypasses_environment_http_proxy`, `orchestrator/tests/test_panel.py::test_local_only_allows_all_local_panel_and_judge` |
| DEL-04 | AC1 | `orchestrator/tests/test_mcp.py::test_status_leaks_no_secrets`, `orchestrator/tests/test_mcp.py::test_status_discloses_egress_without_leaking_secrets` |
| DEL-04 | AC2 | `orchestrator/tests/test_mcp.py::test_status_config_load_error_does_not_leak_secrets`, `orchestrator/tests/test_mcp.py::test_config_load_error_does_not_leak_secrets`, `orchestrator/tests/test_mcp.py::test_malformed_yaml_and_oserror_return_redacted_envelopes`, `orchestrator/tests/test_config.py::test_config_models_enforce_numeric_bounds`, `orchestrator/tests/test_config.py::test_provider_rejects_blank_or_invalid_api_key_env`, `orchestrator/tests/test_panel.py::test_provider_error_log_redacts_error_body`, `orchestrator/tests/test_panel.py::test_judge_error_log_redacts_upstream_secret` |
