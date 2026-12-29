# Council configuration
[Configurator](../README.md) · [User stories](../../stories.md)

Managing council members, provider presets, live probes, API key storage, role assignments, and execution defaults through the `imladris` terminal configurator.

## User Stories

### Dashboard inspection and recovery

#### CFG-01 — Inspect council roster, budgets, and configuration issues

**Story.** As a developer setting up a council, I want the `imladris` dashboard to display my council members, judge role, context-budget health, and any missing settings or tokens, so that I can see at a glance whether my council is ready to run.

- **AC1:** Given a valid configuration with members and saved secrets, when I open the dashboard, then I see each member's identifier, model, roles, configured API key variable name, judge assignment, active config path, and green/amber/red context-budget health.
- **AC2:** Given a missing or empty configuration, when I open the dashboard, then I see issues listing the missing council members and unassigned judge, focus starts on the action menu, and I can move through actions with arrow keys to add a member or quit cleanly.
- **AC3:** Given an enabled member whose required API key is missing, when I open the dashboard, then the issues panel identifies that member and its missing API key variable name.
- **AC4:** Given a configuration file with broken syntax or a malformed member entry, or a blank/whitespace explicit config path selection, when I open the dashboard, then the configurator stays open in read-only repair mode without silently editing a fallback file, shows any valid entries alongside a manual-repair warning, and restricts actions to harness wiring and quitting.

### Managing council members

#### CFG-02 — Add a council member using presets, live probes, and secret-safe storage

**Story.** As a developer adding an LLM provider, I want to search provider presets, discover models and test the connection live, and store my API key outside the main config file, so that I catch credential or model mistakes early without exposing secrets.

- **AC1:** Given the add-member form, when I search provider presets and choose one, then the endpoint URL, provider type, and conventional API key variable name prefill automatically while keeping a custom entry available.
- **AC2:** Given an endpoint and API key, when I fetch models, test the connection, and save the member, then discovered models appear in a selector, the connection test reports status without displaying my key, the member and discovered context window save to the config file, and the key saves only to the restricted secret file.
- **AC3:** Given an endpoint whose model-list lookup fails, when I fetch models, then the form reports that the model list is unavailable and lets me type the model identifier directly.
- **AC4:** Given a member with no discovered context window and a manual context window entered on the form, when I save the member, then that value saves with the `override` source tag (and manual context windows always take precedence at runtime).

#### CFG-03 — Edit and delete council members safely without losing secrets or breaking the panel

**Story.** As a developer maintaining my council, I want to edit members, keep or rename API keys cleanly, cancel edits safely, and delete unused members without breaking the council, so that routine edits never corrupt my setup or leave stale secrets behind.

- **AC1:** Given an existing keyed member, when I edit it with a blank token, then its saved secret stays intact; when I rename its API key variable name with a blank token, the existing secret copies to the new variable name and the old key is removed from the secret file when no other member references it.
- **AC2:** Given invalid form input such as a duplicate member name or empty model (or invalid incoming or unquotable existing secret-file entries, or a secret-file write error during persistence), when I try to save, then an inline error is shown and both the configuration file (with its backup) and the secret file remain unchanged.
- **AC3:** Given unsaved edits in the member form, when I press Escape, then the form closes and both the config file and secret file remain unchanged.
- **AC4:** Given a council with multiple panel members, when I confirm deleting a member, then it is removed from the roster and presets, any judge assignment on it is cleared, and its API key is removed from the secret file only when no other member still references that key.
- **AC5:** Given only one enabled panel member left in the council, when I try to delete it, then deletion is blocked with an error and the member remains in the configuration.

### Assigning roles and execution defaults

#### CFG-04 — Assign the analysis judge and panel membership independently

**Story.** As a developer tuning my council, I want to choose one analysis judge independently from panel membership, including members whose names contain spaces, so that I can use a dedicated judge without losing panel coverage.

- **AC1:** Given multiple council members, when I assign a member as the judge and uncheck it from the panel, then it becomes the sole judge without joining the panel and the prior judge loses the judge role.
- **AC2:** Given member names containing spaces, secrets stored only in the active home's secret file, or swapping the only panel member for another member in one apply, when I reassign roles and apply, then the updated roles and council preset save cleanly.
- **AC3:** Given only one enabled panel member, when I uncheck it from the panel and apply, then the change is rejected with an error and the configuration stays unchanged.

#### CFG-05 — Configure execution defaults and protect local-only councils

**Story.** As a developer controlling latency, cost, and data locality, I want to edit default execution settings and prevent changes that would invalidate a `local-only` default preset, so that deliberations follow my defaults safely.

- **AC1:** Given a configured council, when I update the default preset, max output tokens, timeout, temperature, and max recursion depth with valid values and apply, then the updated defaults are saved.
- **AC2:** Given an out-of-range value such as a temperature outside `0` to `2`, when I apply defaults, then an inline error appears and the saved defaults remain unchanged.
- **AC3:** Given a configuration whose default preset names a missing preset, when I open defaults and choose a valid preset, then applying repairs the configuration.
- **AC4:** Given a configuration whose default preset is `local-only`, when I attempt to delete, disable, point off-prem, or remove from the panel the last local member, or assign an off-prem judge, then the change is blocked until I switch the default preset away from `local-only`.

## Test contract

| Story | Criterion | Test |
|---|---|---|
| CFG-01 | AC1 | `orchestrator/tests/test_tui_dashboard.py::test_dashboard_renders_roster_roles_and_config_path`, `orchestrator/tests/test_tui_dashboard.py::test_dashboard_budget_gauge_renders_green_amber_and_red` |
| CFG-01 | AC2 | `orchestrator/tests/test_tui_dashboard.py::test_dashboard_empty_config_renders_issues_and_add_affordance`, `orchestrator/tests/test_tui_dashboard.py::test_empty_dashboard_arrow_menu_opens_add_member`, `orchestrator/tests/test_tui_dashboard.py::test_dashboard_quit_action_exits_cleanly` |
| CFG-01 | AC3 | `orchestrator/tests/test_tui_dashboard.py::test_dashboard_missing_token_issue` |
| CFG-01 | AC4 | `orchestrator/tests/test_tui_dashboard.py::test_dashboard_malformed_provider_row_keeps_running_and_disables_writes`, `orchestrator/tests/test_tui_dashboard.py::test_dashboard_malformed_json_surfaces_manual_repair_issue`, `orchestrator/tests/test_cli_config_ops.py::test_load_draft_blocks_writes_on_whitespace_imladris_config_without_fallback`, `orchestrator/tests/test_cli_config_ops.py::test_load_draft_honors_imladris_config_from_env_file`, `orchestrator/tests/test_cli_config_ops.py::test_load_draft_handles_case_insensitive_dotenv_imladris_config_on_windows` |
| CFG-02 | AC1 | `orchestrator/tests/test_tui_member_form.py::test_catalog_options_are_featured_first_and_searchable`, `orchestrator/tests/test_tui_member_form.py::test_add_member_form_search_filters_all_provider_presets`, `orchestrator/tests/test_tui_member_form.py::test_add_catalog_prefill_updates_kind_for_openrouter` |
| CFG-02 | AC2 | `orchestrator/tests/test_tui_member_form.py::test_add_keyed_member_fetches_models_tests_connection_and_persists_token`, `orchestrator/tests/test_cli_probe.py::test_token_never_appears_in_results`, `orchestrator/tests/test_cli_config.py::test_write_env_sets_0600_and_merges` |
| CFG-02 | AC3 | `orchestrator/tests/test_tui_member_form.py::test_probe_failure_falls_back_to_free_text_model_entry` |
| CFG-02 | AC4 | `orchestrator/tests/test_tui_member_form.py::test_manual_context_window_is_persisted_as_user_override`, `orchestrator/tests/test_budget.py::test_resolve_provider_context_window_precedence_and_refreshed_seed` |
| CFG-03 | AC1 | `orchestrator/tests/test_tui_member_form.py::test_edit_model_and_token_then_blank_token_preserves_existing_value`, `orchestrator/tests/test_tui_member_form.py::test_edit_api_key_env_blank_token_copies_old_value_and_prunes_old_key`, `orchestrator/tests/test_cli_config_ops.py::test_orphan_key_pruning_keeps_key_referenced_by_another_member`, `orchestrator/tests/test_cli_config_ops.py::test_persist_pruning_preserves_preexisting_exported_process_env_var`, `orchestrator/tests/test_cli_config_ops.py::test_persist_preserves_symlinked_config_and_env_targets`, `orchestrator/tests/test_cli_config_ops.py::test_windows_process_env_precedence_and_unicode_dotless_i_key_identity` |
| CFG-03 | AC2 | `orchestrator/tests/test_tui_member_form.py::test_duplicate_id_and_empty_model_show_inline_errors_without_writing`, `orchestrator/tests/test_cli_config_ops.py::test_persist_rejects_invalid_secret_without_writing_config_or_env`, `orchestrator/tests/test_cli_config_ops.py::test_persist_rejects_unquotable_legacy_env_without_writing_config_or_leaking_env`, `orchestrator/tests/test_cli_config_ops.py::test_persist_rolls_back_config_and_backup_when_env_write_fails`, `orchestrator/tests/test_cli_config_ops.py::test_windows_case_variant_env_keys_not_pruned_and_failed_persist_cleans_env` |
| CFG-03 | AC3 | `orchestrator/tests/test_tui_member_form.py::test_escape_mid_edit_discards_changes` |
| CFG-03 | AC4 | `orchestrator/tests/test_tui_delete_roles.py::test_delete_plain_panel_member_removes_roster_preset_and_env_key`, `orchestrator/tests/test_tui_delete_roles.py::test_delete_judge_clears_assignment_and_last_panel_delete_is_blocked`, `orchestrator/tests/test_cli_config_ops.py::test_orphan_key_pruning_keeps_key_referenced_by_another_member`, `orchestrator/tests/test_cli_config_ops.py::test_mutations_validate_against_draft_env_path_not_default_home`, `orchestrator/tests/test_cli_config_ops.py::test_windows_case_variant_env_keys_not_pruned_and_failed_persist_cleans_env` |
| CFG-03 | AC5 | `orchestrator/tests/test_tui_delete_roles.py::test_delete_judge_clears_assignment_and_last_panel_delete_is_blocked`, `orchestrator/tests/test_cli_config_ops.py::test_delete_member_rejects_last_enabled_panel_member` |
| CFG-04 | AC1 | `orchestrator/tests/test_tui_delete_roles.py::test_reassign_judge_to_non_panel_member`, `orchestrator/tests/test_cli_config_ops.py::test_role_ops_move_singleton_roles_and_allow_judge_only` |
| CFG-04 | AC2 | `orchestrator/tests/test_tui_delete_roles.py::test_reassign_roles_supports_member_ids_with_spaces`, `orchestrator/tests/test_tui_delete_roles.py::test_roles_apply_uses_env_file_secrets_without_process_env`, `orchestrator/tests/test_tui_delete_roles.py::test_roles_screen_swaps_sole_panel_member_atomically`, `orchestrator/tests/test_tui_delete_roles.py::test_roles_screen_uses_custom_home_env_path_when_home_env_differs`, `orchestrator/tests/test_tui_delete_roles.py::test_roles_screen_rejects_broken_custom_preset_instead_of_widening_default_panel`, `orchestrator/tests/test_cli_config_ops.py::test_set_roles_atomically_swaps_sole_panel_and_local_only_member` |
| CFG-04 | AC3 | `orchestrator/tests/test_tui_delete_roles.py::test_unchecking_last_panel_member_is_rejected` |
| CFG-05 | AC1 | `orchestrator/tests/test_tui_defaults.py::test_run_defaults_screen_persists_execution_defaults` |
| CFG-05 | AC2 | `orchestrator/tests/test_tui_defaults.py::test_run_defaults_screen_rejects_invalid_values` |
| CFG-05 | AC3 | `orchestrator/tests/test_tui_defaults.py::test_run_defaults_screen_can_repair_invalid_default_preset` |
| CFG-05 | AC4 | `orchestrator/tests/test_cli_config_ops.py::test_local_only_default_blocks_mutations_that_invalidate_local_only` |
