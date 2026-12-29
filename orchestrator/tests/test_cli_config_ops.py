from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from orchestrator.cli.config_ops import (
    add_member,
    compute_issues,
    delete_member,
    load_draft,
    orphaned_env_keys,
    persist,
    plan_token_update,
    regenerate_presets,
    set_judge,
    set_panel,
    update_defaults,
    update_member,
)
from orchestrator.settings import Defaults, ImladrisConfig, ProviderDescriptor, load_config


def _member(
    id: str,
    roles: list[str] | None = None,
    *,
    api_key_env: str | None = None,
    enabled: bool = True,
) -> ProviderDescriptor:
    return ProviderDescriptor(
        id=id,
        base_url=f"http://{id}/v1",
        model="m",
        roles=["panel"] if roles is None else roles,
        api_key_env=api_key_env,
        enabled=enabled,
    )


def _write_json(path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _all_roles(id: str = "solo", *, api_key_env: str | None = None) -> ProviderDescriptor:
    return _member(id, ["panel", "judge"], api_key_env=api_key_env)


def test_load_draft_reads_valid_config_and_env_file(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("K_KEY", raising=False)
    env = tmp_path / ".imladris/.env"
    env.parent.mkdir(parents=True)
    env.write_text("K_KEY=secret\n", encoding="utf-8")
    config_path = tmp_path / "config.json"
    _write_json(
        config_path,
        {
            "defaults": {"analysis_model": "cloud", "curation_model": "cloud"},
            "providers": [
                {
                    "id": "cloud",
                    "base_url": "https://example.test/v1",
                    "model": "m",
                    "roles": ["panel", "judge", "curator"],
                    "api_key_env": "K_KEY",
                }
            ],
            "presets": {
                "council": {
                    "panel": ["cloud"],
                    "analysis": "cloud",
                    "curation": "cloud",
                }
            },
            "pricing": {"cloud": {"in": 1.0, "out": 2.0}},
        },
    )

    draft = load_draft(config_path)

    assert draft.source_path == config_path
    assert [provider.id for provider in draft.providers] == ["cloud"]
    assert draft.providers[0].roles == ["panel", "judge"]
    assert draft.token_present == {"K_KEY": True}
    assert draft.pricing["cloud"].input == 1.0
    assert draft.parse_errors == []
    assert draft.full_validation_error is None


def test_load_draft_preserves_config_with_missing_env_var(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("MISSING_KEY", raising=False)
    config_path = tmp_path / "config.json"
    _write_json(
        config_path,
        {
            "providers": [
                {
                    "id": "cloud",
                    "base_url": "https://example.test/v1",
                    "model": "m",
                    "roles": ["panel"],
                    "api_key_env": "MISSING_KEY",
                }
            ]
        },
    )

    draft = load_draft(config_path)
    issues = compute_issues(draft)

    assert draft.providers[0].id == "cloud"
    assert draft.token_present == {"MISSING_KEY": False}
    assert "MISSING_KEY" in (draft.full_validation_error or "")
    assert any(issue.label == "cloud: token not set (MISSING_KEY)" for issue in issues)


def test_load_draft_missing_file_uses_default_target(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("IMLADRIS_CONFIG", raising=False)

    draft = load_draft()
    issues = compute_issues(draft)

    assert draft.source_path == tmp_path / ".imladris/config.json"
    assert draft.providers == []
    assert draft.parse_errors == []
    assert {issue.label for issue in issues} >= {
        "No council members",
        "Judge: not assigned",
        "No enabled panel member",
    }


def test_load_draft_preserves_malformed_provider_rows(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    config_path = tmp_path / "config.json"
    _write_json(
        config_path,
        {
            "providers": [
                {"base_url": "https://bad.test/v1", "model": "m"},
                {"id": "ok", "base_url": "http://ok/v1", "model": "m", "roles": ["panel"]},
            ]
        },
    )

    draft = load_draft(config_path)
    issues = compute_issues(draft)

    assert [provider.id for provider in draft.providers] == ["ok"]
    assert len(draft.parse_errors) == 1
    assert draft.parse_errors[0].location == "providers[0]"
    assert any(issue.action == "Manual config repair" for issue in issues)


def test_load_draft_does_not_call_full_config_validator(tmp_path, monkeypatch):
    config_path = tmp_path / "config.json"
    _write_json(
        config_path,
        {
            "providers": [
                {"id": "ok", "base_url": "http://ok/v1", "model": "m", "roles": ["panel"]},
            ]
        },
    )

    def fail_model_validate(*_args, **_kwargs):
        raise AssertionError("load_draft must not call ImladrisConfig.model_validate")

    monkeypatch.setattr(ImladrisConfig, "model_validate", fail_model_validate)

    draft = load_draft(config_path)

    assert [provider.id for provider in draft.providers] == ["ok"]


def test_load_draft_respects_imladris_config_and_persist_writes_back(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    config_path = tmp_path / "chosen.json"
    monkeypatch.setenv("IMLADRIS_CONFIG", str(config_path))
    _write_json(
        config_path,
        {
            "providers": [
                {"id": "old", "base_url": "http://old/v1", "model": "m", "roles": ["panel"]}
            ]
        },
    )

    draft = load_draft()
    config = add_member(None, _all_roles("new"))
    written = persist(config, {}, draft.source_path)

    assert draft.source_path == config_path
    assert written == config_path
    assert load_config(str(config_path)).providers[0].id == "new"


def test_load_draft_keeps_explicit_missing_imladris_config_without_fallback(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("HOME", str(tmp_path))
    _write_json(
        work / "imladris.json",
        {
            "providers": [
                {
                    "id": "cwd-fallback",
                    "base_url": "http://cwd/v1",
                    "model": "m",
                    "roles": ["panel"],
                }
            ]
        },
    )
    _write_json(
        tmp_path / ".imladris/config.json",
        {
            "providers": [
                {
                    "id": "home-fallback",
                    "base_url": "http://home/v1",
                    "model": "m",
                    "roles": ["panel"],
                }
            ]
        },
    )

    missing_abs = tmp_path / "missing-target.json"
    monkeypatch.setenv("IMLADRIS_CONFIG", str(missing_abs))
    draft_abs = load_draft()
    assert draft_abs.source_path == missing_abs
    assert draft_abs.providers == []
    assert draft_abs.parse_errors == []

    monkeypatch.setenv("IMLADRIS_CONFIG", "~/missing-tilde.json")
    draft_tilde = load_draft()
    assert draft_tilde.source_path == tmp_path / "missing-tilde.json"
    assert draft_tilde.providers == []
    assert draft_tilde.parse_errors == []


def test_load_draft_blocks_writes_on_whitespace_imladris_config_without_fallback(
    tmp_path, monkeypatch
):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("HOME", str(tmp_path))
    home_yaml = tmp_path / ".imladris/config.yaml"
    home_yaml.parent.mkdir(parents=True, exist_ok=True)
    original_yaml = (
        "providers:\n"
        "  - id: home-yaml\n"
        "    base_url: http://127.0.0.1:8000/v1\n"
        "    model: m\n"
        "    roles: [panel]\n"
    )
    home_yaml.write_text(original_yaml, encoding="utf-8")

    monkeypatch.setenv("IMLADRIS_CONFIG", "   ")
    draft = load_draft()

    assert draft.providers == []
    assert draft.parse_errors
    with pytest.raises(ValueError, match="malformed"):
        update_defaults(draft, temperature=0.5)
    assert home_yaml.read_text(encoding="utf-8") == original_yaml

    blank_explicit = load_draft("   ")
    assert blank_explicit.providers == []
    assert blank_explicit.parse_errors


def test_load_draft_honors_imladris_config_from_env_file(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("IMLADRIS_CONFIG", raising=False)
    home_yaml = tmp_path / ".imladris/config.yaml"
    home_yaml.parent.mkdir(parents=True, exist_ok=True)
    home_yaml.write_text(
        "providers:\n"
        "  - id: default-yaml\n"
        "    base_url: http://127.0.0.1:8000/v1\n"
        "    model: m\n"
        "    roles: [panel]\n",
        encoding="utf-8",
    )
    env_file = tmp_path / ".imladris/.env"
    env_file.write_text("IMLADRIS_CONFIG=~/custom-from-dotenv.json\n", encoding="utf-8")

    missing_draft = load_draft()
    assert missing_draft.source_path == tmp_path / "custom-from-dotenv.json"
    assert missing_draft.providers == []

    custom_path = tmp_path / "custom-from-dotenv.json"
    _write_json(
        custom_path,
        {
            "providers": [
                {
                    "id": "from-dotenv",
                    "base_url": "http://127.0.0.1:8000/v1",
                    "model": "m",
                    "roles": ["panel"],
                }
            ]
        },
    )
    existing_draft = load_draft()
    assert existing_draft.source_path == custom_path
    assert [provider.id for provider in existing_draft.providers] == ["from-dotenv"]


@pytest.mark.skipif(os.name != "nt", reason="Windows process environment is case-insensitive")
def test_load_draft_handles_case_insensitive_dotenv_imladris_config_on_windows(
    tmp_path, monkeypatch
):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("IMLADRIS_CONFIG", raising=False)

    home_yaml = tmp_path / ".imladris/config.yaml"
    home_yaml.parent.mkdir(parents=True, exist_ok=True)
    home_yaml.write_text(
        "providers:\n"
        "  - id: default-yaml\n"
        "    base_url: http://127.0.0.1:8000/v1\n"
        "    model: m\n"
        "    roles: [panel]\n",
        encoding="utf-8",
    )
    env_file = tmp_path / ".imladris/.env"
    env_file.write_text("imladris_config=~/custom-lower.json\n", encoding="utf-8")

    draft = load_draft()
    assert draft.source_path == tmp_path / "custom-lower.json"
    assert draft.providers == []

    env_file.write_text(
        "IMLADRIS_CONFIG=~/custom-first.json\nimladris_config=~/.imladris/config.yaml\n",
        encoding="utf-8",
    )
    duplicate_draft = load_draft()
    assert duplicate_draft.source_path == tmp_path / "custom-first.json"
    assert duplicate_draft.providers == []


def test_delete_member_clears_roles_and_presets():
    config = ImladrisConfig(
        providers=[
            _member("panel", ["panel"]),
            _member("judge", ["judge"]),
        ],
        defaults=Defaults(analysis_model="judge", preset="council"),
        presets={
            "council": {"panel": ["panel"], "analysis": "judge"},
            "custom": {"panel": ["panel"], "analysis": "judge"},
        },
    )

    updated = delete_member(config, "judge")

    assert updated.defaults.analysis_model is None
    assert all(provider.id != "judge" for provider in updated.providers)
    assert all("judge" not in preset.panel for preset in updated.presets.values())
    assert all(preset.analysis != "judge" for preset in updated.presets.values())


def test_delete_member_rejects_last_enabled_panel_member():
    config = ImladrisConfig(
        providers=[_all_roles()],
        defaults=Defaults(analysis_model="solo"),
    )

    with pytest.raises(ValueError, match="last enabled panel"):
        delete_member(config, "solo")


def test_role_ops_move_singleton_roles_and_allow_judge_only():
    config = ImladrisConfig(
        providers=[
            _member("p1", ["panel"]),
            _member("p2", ["panel"]),
            _member("judge", ["judge"]),
        ],
        defaults=Defaults(analysis_model="judge"),
    )

    config = set_judge(config, "p1")
    config = set_panel(config, "p1", False)

    providers = {provider.id: provider for provider in config.providers}
    assert config.defaults.analysis_model == "p1"
    assert "judge" in providers["p1"].roles
    assert "panel" not in providers["p1"].roles
    assert "judge" not in providers["judge"].roles

    with pytest.raises(ValueError, match="enabled panel"):
        set_panel(config, "p2", False)


def test_regenerate_local_only_allows_keyless_judge_only():
    config = ImladrisConfig(
        providers=[
            _member("panel", ["panel"]),
            _member("judge", ["judge"]),
        ],
        defaults=Defaults(analysis_model="judge"),
    )

    updated = regenerate_presets(config)

    assert updated.presets["local-only"].panel == ["panel"]
    assert updated.presets["local-only"].analysis == "judge"


def test_regenerate_local_only_uses_url_locality_not_api_key_presence(monkeypatch):
    monkeypatch.setenv("LOCAL_KEY", "local-secret")
    with pytest.warns(UserWarning, match="Bearer none"):
        config = ImladrisConfig(
            providers=[
                ProviderDescriptor(
                    id="local-keyed",
                    base_url="http://localhost:8000/v1",
                    model="m",
                    roles=["panel", "judge"],
                    api_key_env="LOCAL_KEY",
                ),
                ProviderDescriptor(
                    id="remote-keyless",
                    base_url="https://api.vendor.example/v1",
                    model="m",
                    roles=["panel"],
                ),
            ],
            defaults=Defaults(analysis_model="local-keyed"),
        )
        updated = regenerate_presets(config)

    assert updated.presets["local-only"].panel == ["local-keyed"]
    assert updated.presets["local-only"].analysis == "local-keyed"


def test_regenerate_local_only_omits_preset_when_judge_is_remote():
    with pytest.warns(UserWarning, match="Bearer none"):
        config = ImladrisConfig(
            providers=[
                ProviderDescriptor(
                    id="local",
                    base_url="http://127.0.0.1:8000/v1",
                    model="m",
                    roles=["panel"],
                ),
                ProviderDescriptor(
                    id="remote-judge",
                    base_url="https://api.vendor.example/v1",
                    model="m",
                    roles=["judge"],
                ),
            ],
            defaults=Defaults(analysis_model="remote-judge"),
        )
        updated = regenerate_presets(config)

    assert "local-only" not in updated.presets


def test_persist_stages_new_token_before_validation(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("NEW_KEY", raising=False)
    config = add_member(
        None,
        _all_roles("cloud", api_key_env="NEW_KEY"),
        token_changes={"NEW_KEY": "secret"},
    )
    target = tmp_path / "config.json"

    persist(config, {"NEW_KEY": "secret"}, target)

    reloaded = load_config(str(target))
    assert reloaded.providers[0].api_key_env == "NEW_KEY"
    assert "secret" not in target.read_text(encoding="utf-8")
    assert "NEW_KEY=secret" in (tmp_path / ".imladris/.env").read_text(encoding="utf-8")


def test_persist_validation_failure_writes_nothing_and_rolls_back_env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("BAD_KEY", raising=False)
    target = tmp_path / "config.json"
    backup = tmp_path / "config.json.bak"
    env = tmp_path / ".imladris/.env"
    env.parent.mkdir(parents=True)
    target.write_text("original\n", encoding="utf-8")
    backup.write_text("backup\n", encoding="utf-8")
    env.write_text("OLD=1\n", encoding="utf-8")
    invalid = ImladrisConfig(
        providers=[_member("judge", ["judge"])],
        defaults=Defaults(analysis_model="judge"),
    )

    with pytest.raises(ValueError, match="enabled panel"):
        persist(invalid, {"BAD_KEY": "secret"}, target)

    assert target.read_text(encoding="utf-8") == "original\n"
    assert backup.read_text(encoding="utf-8") == "backup\n"
    assert env.read_text(encoding="utf-8") == "OLD=1\n"
    assert "BAD_KEY" not in os.environ


@pytest.mark.parametrize(
    "bad_tokens",
    [
        {"NEW_KEY": "line1\nINJECTED=1"},
        {"NEW_KEY": "line1\u2028line2"},
        {"BAD KEY": "secret"},
    ],
)
def test_persist_rejects_invalid_secret_without_writing_config_or_env(
    tmp_path, monkeypatch, bad_tokens
):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("NEW_KEY", raising=False)
    monkeypatch.setenv("EXISTING_KEY", "existing-secret")
    target = tmp_path / "config.json"
    backup = tmp_path / "config.json.bak"
    env = tmp_path / ".imladris/.env"
    env.parent.mkdir(parents=True)
    target.write_text("original\n", encoding="utf-8")
    backup.write_text("backup\n", encoding="utf-8")
    env.write_text("EXISTING_KEY=existing-secret\n", encoding="utf-8")
    config = ImladrisConfig(
        providers=[_all_roles("cloud", api_key_env="EXISTING_KEY")],
        defaults=Defaults(analysis_model="cloud"),
    )

    with pytest.raises(ValueError):
        persist(config, bad_tokens, target, env_path=env)

    assert target.read_text(encoding="utf-8") == "original\n"
    assert backup.read_text(encoding="utf-8") == "backup\n"
    assert env.read_text(encoding="utf-8") == "EXISTING_KEY=existing-secret\n"
    assert "NEW_KEY" not in os.environ


def test_edit_member_preserves_judge_free_local_only_default(monkeypatch):
    monkeypatch.setenv("CLOUD_KEY", "secret")
    config = ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="local",
                base_url="http://127.0.0.1:8000/v1",
                model="old-local",
                roles=["panel"],
            ),
            ProviderDescriptor(
                id="cloud",
                base_url="https://api.vendor.example/v1",
                model="cloud-m",
                roles=["panel"],
                api_key_env="CLOUD_KEY",
            ),
        ],
        defaults=Defaults(preset="local-only", analysis_model=None),
        presets={
            "council": {"panel": ["local", "cloud"], "analysis": None},
            "local-only": {"panel": ["local"], "analysis": None},
        },
    )

    updated = update_member(config, "local", model="new-local")

    assert updated.defaults.preset == "local-only"
    assert updated.presets["local-only"].panel == ["local"]
    assert updated.presets["local-only"].analysis is None


def test_local_only_default_blocks_mutations_that_invalidate_local_only(monkeypatch):
    monkeypatch.setenv("CLOUD_KEY", "secret")
    from orchestrator.cli.config_ops import update_defaults

    config = ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="local",
                base_url="http://127.0.0.1:8000/v1",
                model="local-m",
                roles=["panel", "judge"],
            ),
            ProviderDescriptor(
                id="cloud",
                base_url="https://api.vendor.example/v1",
                model="cloud-m",
                roles=["panel"],
                api_key_env="CLOUD_KEY",
            ),
        ],
        defaults=Defaults(preset="local-only", analysis_model="local"),
        presets={
            "council": {"panel": ["local", "cloud"], "analysis": "local"},
            "local-only": {"panel": ["local"], "analysis": "local"},
        },
    )

    with pytest.raises(ValueError, match="local-only"):
        delete_member(config, "local")
    with pytest.raises(ValueError, match="local-only"):
        update_member(config, "local", enabled=False)
    with pytest.raises(ValueError, match="local-only"):
        update_member(config, "local", base_url="https://api.other.example/v1")
    with pytest.raises(ValueError, match="local-only"):
        set_panel(config, "local", False)
    with pytest.raises(ValueError, match="local-only"):
        set_judge(config, "cloud")

    switched = update_defaults(config, preset="council")
    after_delete = delete_member(switched, "local")
    assert [provider.id for provider in after_delete.providers] == ["cloud"]
    assert after_delete.defaults.preset == "council"
    assert "local-only" not in after_delete.presets


def test_persist_rejects_nul_byte_without_partial_env_mutation(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("FIRST_STAGED", raising=False)
    monkeypatch.setenv("EXISTING_KEY", "existing-secret")
    target = tmp_path / "config.json"
    env = tmp_path / ".imladris/.env"
    env.parent.mkdir(parents=True)
    target.write_text("original\n", encoding="utf-8")
    env.write_text("EXISTING_KEY=existing-secret\n", encoding="utf-8")
    config = ImladrisConfig(
        providers=[_all_roles("cloud", api_key_env="EXISTING_KEY")],
        defaults=Defaults(analysis_model="cloud"),
    )

    with pytest.raises(ValueError):
        persist(
            config, {"FIRST_STAGED": "staged", "SECOND_BAD": "foo\x00bar"}, target, env_path=env
        )

    assert "FIRST_STAGED" not in os.environ
    assert target.read_text(encoding="utf-8") == "original\n"
    assert env.read_text(encoding="utf-8") == "EXISTING_KEY=existing-secret\n"


def test_load_draft_surfaces_invalid_default_preset_and_local_only_violation(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLOUD_KEY", "secret")
    config_path = tmp_path / "config.json"
    _write_json(
        config_path,
        {
            "defaults": {"preset": "typo"},
            "providers": [
                {
                    "id": "cloud",
                    "base_url": "https://api.vendor.example/v1",
                    "model": "m",
                    "roles": ["panel"],
                    "api_key_env": "CLOUD_KEY",
                }
            ],
            "presets": {"local-only": {"panel": ["cloud"]}},
        },
    )

    draft = load_draft(config_path)
    issues = compute_issues(draft)

    assert draft.full_validation_error is not None
    assert "typo" in draft.full_validation_error
    assert any("Invalid config:" in issue.label for issue in issues)


def test_env_var_rename_with_blank_token_copies_old_value_and_prunes(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OLD_KEY", "old-secret")
    env = tmp_path / ".imladris/.env"
    env.parent.mkdir(parents=True)
    env.write_text("OLD_KEY=old-secret\n", encoding="utf-8")
    config = ImladrisConfig(
        providers=[_all_roles("cloud", api_key_env="OLD_KEY")],
        defaults=Defaults(analysis_model="cloud"),
    )

    token_plan = plan_token_update(
        config,
        "cloud",
        api_key_env="NEW_KEY",
        token="",
        loaded_env={"OLD_KEY": "old-secret"},
    )
    updated = update_member(
        config, "cloud", api_key_env="NEW_KEY", token_changes=token_plan.changes
    )
    persist(updated, token_plan.changes, tmp_path / "config.json", token_plan.prune_env_keys)
    env_text = env.read_text(encoding="utf-8")

    assert token_plan.changes == {"NEW_KEY": "old-secret"}
    assert "NEW_KEY=old-secret" in env_text
    assert "OLD_KEY" not in env_text


def test_env_var_rename_with_new_token_prunes_old_key(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OLD_KEY", "old-secret")
    env = tmp_path / ".imladris/.env"
    env.parent.mkdir(parents=True)
    env.write_text("OLD_KEY=old-secret\n", encoding="utf-8")
    config = ImladrisConfig(
        providers=[_all_roles("cloud", api_key_env="OLD_KEY")],
        defaults=Defaults(analysis_model="cloud"),
    )

    token_plan = plan_token_update(config, "cloud", api_key_env="NEW_KEY", token="new-secret")
    updated = update_member(
        config, "cloud", api_key_env="NEW_KEY", token_changes=token_plan.changes
    )
    persist(updated, token_plan.changes, tmp_path / "config.json", token_plan.prune_env_keys)
    env_text = env.read_text(encoding="utf-8")

    assert token_plan.changes == {"NEW_KEY": "new-secret"}
    assert token_plan.prune_env_keys == ("OLD_KEY",)
    assert "NEW_KEY=new-secret" in env_text
    assert "OLD_KEY" not in env_text


def test_env_var_rename_missing_old_value_errors_without_writing(tmp_path, monkeypatch):
    monkeypatch.setenv("OLD_KEY", "old-secret")
    config = ImladrisConfig(
        providers=[_all_roles("cloud", api_key_env="OLD_KEY")],
        defaults=Defaults(analysis_model="cloud"),
    )
    target = tmp_path / "config.json"
    target.write_text("unchanged\n", encoding="utf-8")

    with pytest.raises(ValueError, match="token required"):
        plan_token_update(config, "cloud", api_key_env="NEW_KEY", token="", loaded_env={})

    assert target.read_text(encoding="utf-8") == "unchanged\n"


def test_orphan_key_pruning_removes_unreferenced_deleted_member_key(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("FOO_API_KEY", "secret")
    env = tmp_path / ".imladris/.env"
    env.parent.mkdir(parents=True)
    env.write_text("FOO_API_KEY=secret\n", encoding="utf-8")
    config = ImladrisConfig(
        providers=[
            _member("cloud", ["panel"], api_key_env="FOO_API_KEY"),
            _all_roles("local"),
        ],
        defaults=Defaults(analysis_model="local"),
    )

    updated = delete_member(config, "cloud")
    persist(updated, {}, tmp_path / "config.json", orphaned_env_keys(config, updated))

    assert "FOO_API_KEY" not in env.read_text(encoding="utf-8")


def test_orphan_key_pruning_keeps_key_referenced_by_another_member(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("FOO_API_KEY", "secret")
    env = tmp_path / ".imladris/.env"
    env.parent.mkdir(parents=True)
    env.write_text("FOO_API_KEY=secret\n", encoding="utf-8")
    config = ImladrisConfig(
        providers=[
            _member("cloud1", ["panel"], api_key_env="FOO_API_KEY"),
            _member("cloud2", ["panel"], api_key_env="FOO_API_KEY"),
            _member("judge", ["judge"]),
        ],
        defaults=Defaults(analysis_model="judge"),
    )

    updated = delete_member(config, "cloud1")
    persist(updated, {}, tmp_path / "config.json", orphaned_env_keys(config, updated))

    assert "FOO_API_KEY=secret" in env.read_text(encoding="utf-8")


def test_persist_rejects_unquotable_legacy_env_without_writing_config_or_leaking_env(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("STAGED_NEW_KEY", raising=False)
    target = tmp_path / "config.json"
    backup = tmp_path / "config.json.bak"
    env = tmp_path / ".imladris/.env"
    env.parent.mkdir(parents=True)
    target.write_text('{"original": true}\n', encoding="utf-8")
    backup.write_text('{"backup": true}\n', encoding="utf-8")
    original_env = "EXISTING_KEY=ok-secret\nLEGACY='unclosed \"quote\n"
    env.write_text(original_env, encoding="utf-8")

    config = ImladrisConfig(
        providers=[_all_roles("local")],
        defaults=Defaults(analysis_model="local"),
    )

    with pytest.raises(ValueError, match="single and double quotes"):
        persist(config, {"STAGED_NEW_KEY": "temp-secret"}, target, env_path=env)

    assert target.read_text(encoding="utf-8") == '{"original": true}\n'
    assert backup.read_text(encoding="utf-8") == '{"backup": true}\n'
    assert env.read_text(encoding="utf-8") == original_env
    assert "STAGED_NEW_KEY" not in os.environ


def test_persist_rolls_back_config_and_backup_when_env_write_fails(tmp_path, monkeypatch):
    import builtins
    import io
    import stat
    import tempfile

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("STAGED_ROLLBACK_KEY", raising=False)
    target = tmp_path / "config.json"
    backup = tmp_path / "config.json.bak"
    env = tmp_path / ".imladris/.env"
    env.parent.mkdir(parents=True)
    target.write_text('{"original": true}\n', encoding="utf-8")
    backup.write_text('{"backup": true}\n', encoding="utf-8")
    env.write_text("KEEP_KEY=untouched\n", encoding="utf-8")

    config = ImladrisConfig(
        providers=[_all_roles("local")],
        defaults=Defaults(analysis_model="local"),
    )

    real_open = builtins.open
    real_mkstemp = tempfile.mkstemp
    env_fds: set[int] = set()

    class FailingAfterPrefixWriter(io.TextIOWrapper):
        def write(self, text: str) -> int:
            super().write(text[:5])
            super().flush()
            raise OSError("disk full")

    def tracking_mkstemp(*args, **kwargs):
        fd, name = real_mkstemp(*args, **kwargs)
        if Path(name).parent == env.parent:
            env_fds.add(fd)
        return fd, name

    def failing_env_open(file, mode="r", *args, **kwargs):
        if "w" in mode and (
            (isinstance(file, int) and file in env_fds)
            or (not isinstance(file, int) and Path(file).parent == env.parent)
        ):
            if isinstance(file, int):
                env_fds.discard(file)
            raw = real_open(file, "wb")
            return FailingAfterPrefixWriter(raw, encoding=kwargs.get("encoding", "utf-8"))
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(tempfile, "mkstemp", tracking_mkstemp)
    monkeypatch.setattr(builtins, "open", failing_env_open)

    with pytest.raises(OSError, match="disk full"):
        persist(config, {"STAGED_ROLLBACK_KEY": "secret"}, target, env_path=env)

    assert target.read_text(encoding="utf-8") == '{"original": true}\n'
    assert backup.read_text(encoding="utf-8") == '{"backup": true}\n'
    assert env.read_text(encoding="utf-8") == "KEEP_KEY=untouched\n"
    assert list(env.parent.iterdir()) == [env]
    assert "STAGED_ROLLBACK_KEY" not in os.environ

    fresh_target = tmp_path / "fresh.json"
    with pytest.raises(OSError, match="disk full"):
        persist(config, {"STAGED_ROLLBACK_KEY": "secret"}, fresh_target, env_path=env)

    assert not fresh_target.exists()
    assert not (tmp_path / "fresh.json.bak").exists()
    assert env.read_text(encoding="utf-8") == "KEEP_KEY=untouched\n"
    assert "STAGED_ROLLBACK_KEY" not in os.environ

    monkeypatch.setattr(builtins, "open", real_open)
    monkeypatch.setattr(tempfile, "mkstemp", real_mkstemp)
    locked_target = tmp_path / "locked.json"
    locked_backup = tmp_path / "locked.json.bak"
    locked_target.write_text('{"locked_original": true}\n', encoding="utf-8")
    locked_backup.write_text('{"prior_backup": true}\n', encoding="utf-8")

    def fail_config_replace(src, dst):
        raise PermissionError("locked target")

    monkeypatch.setattr("orchestrator.cli.config_writer.os.replace", fail_config_replace)
    with pytest.raises(PermissionError, match="locked target"):
        persist(config, {"STAGED_ROLLBACK_KEY": "secret"}, locked_target, env_path=env)

    assert locked_target.read_text(encoding="utf-8") == '{"locked_original": true}\n'
    assert locked_backup.read_text(encoding="utf-8") == '{"prior_backup": true}\n'
    assert not list(tmp_path.glob(".config.*.tmp"))
    assert env.read_text(encoding="utf-8") == "KEEP_KEY=untouched\n"
    assert "STAGED_ROLLBACK_KEY" not in os.environ

    locked_no_bak = tmp_path / "locked-no-bak.json"
    locked_no_bak.write_text('{"no_bak_original": true}\n', encoding="utf-8")
    with pytest.raises(PermissionError, match="locked target"):
        persist(config, {"STAGED_ROLLBACK_KEY": "secret"}, locked_no_bak, env_path=env)

    assert locked_no_bak.read_text(encoding="utf-8") == '{"no_bak_original": true}\n'
    assert not (tmp_path / "locked-no-bak.json.bak").exists()
    assert not list(tmp_path.glob(".config.*.tmp"))
    assert "STAGED_ROLLBACK_KEY" not in os.environ

    monkeypatch.undo()
    if os.name == "nt":
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("STAGED_ROLLBACK_KEY", raising=False)
        os.chmod(locked_target, stat.S_IREAD)
        try:
            with pytest.raises(PermissionError):
                persist(config, {"STAGED_ROLLBACK_KEY": "secret"}, locked_target, env_path=env)
        finally:
            os.chmod(locked_target, stat.S_IREAD | stat.S_IWRITE)

        assert locked_target.read_text(encoding="utf-8") == '{"locked_original": true}\n'
        assert locked_backup.read_text(encoding="utf-8") == '{"prior_backup": true}\n'
        assert env.read_text(encoding="utf-8") == "KEEP_KEY=untouched\n"
        assert "STAGED_ROLLBACK_KEY" not in os.environ


def test_mutations_validate_against_draft_env_path_not_default_home(tmp_path, monkeypatch):
    default_home = tmp_path / "default-home"
    custom_home = tmp_path / "custom-home"
    default_home.mkdir()
    (custom_home / ".imladris").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(default_home))
    monkeypatch.setenv("USERPROFILE", str(default_home))
    monkeypatch.delenv("CUSTOM_CLOUD_KEY", raising=False)

    env_path = custom_home / ".imladris/.env"
    env_path.write_text("CUSTOM_CLOUD_KEY=secret-val\n", encoding="utf-8")
    config_path = custom_home / "config.json"
    _write_json(
        config_path,
        {
            "defaults": {"analysis_model": "cloud"},
            "providers": [
                {
                    "id": "cloud",
                    "base_url": "https://api.vendor.example/v1",
                    "model": "m1",
                    "roles": ["panel", "judge"],
                    "api_key_env": "CUSTOM_CLOUD_KEY",
                },
                {
                    "id": "local",
                    "base_url": "http://127.0.0.1:8000/v1",
                    "model": "m2",
                    "roles": ["panel"],
                },
            ],
        },
    )

    draft = load_draft(config_path, env_path=env_path)

    added = add_member(draft, _member("extra", ["panel"]))
    assert [p.id for p in added.providers] == ["cloud", "local", "extra"]

    updated = update_member(draft, "local", model="m2-new")
    assert next(p.model for p in updated.providers if p.id == "local") == "m2-new"

    deleted = delete_member(draft, "local")
    assert [p.id for p in deleted.providers] == ["cloud"]

    judged = set_judge(draft, "local")
    assert judged.defaults.analysis_model == "local"

    paneled = set_panel(draft, "local", False)
    assert "panel" not in next(p.roles for p in paneled.providers if p.id == "local")

    regenerated = regenerate_presets(draft)
    assert regenerated.presets["council"].panel == ["cloud", "local"]

    token_plan = plan_token_update(draft, "cloud", api_key_env="RENAMED_KEY", token="")
    assert token_plan.changes == {"RENAMED_KEY": "secret-val"}
    assert token_plan.prune_env_keys == ("CUSTOM_CLOUD_KEY",)

    override_env = tmp_path / "override.env"
    override_env.write_text("CUSTOM_CLOUD_KEY=override-val\n", encoding="utf-8")
    override_plan = plan_token_update(
        draft,
        "cloud",
        api_key_env="RENAMED_KEY",
        token="",
        env_path=override_env,
    )
    assert override_plan.changes == {"RENAMED_KEY": "override-val"}


def test_set_roles_atomically_swaps_sole_panel_and_local_only_member(tmp_path, monkeypatch):
    from orchestrator.cli.config_ops import set_roles

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))

    config = ImladrisConfig(
        providers=[
            _member("first", ["panel"]),
            _member("second", []),
        ],
        defaults=Defaults(analysis_model=None),
    )
    assert {p.id: p.roles for p in config.providers} == {"first": ["panel"], "second": []}

    swapped = set_roles(config, judge_id="first", panel_ids=["second"])
    by_id = {p.id: p.roles for p in swapped.providers}
    assert swapped.defaults.analysis_model == "first"
    assert by_id["first"] == ["judge"]
    assert by_id["second"] == ["panel"]
    assert swapped.presets["council"].panel == ["second"]
    assert swapped.presets["council"].analysis == "first"

    with pytest.raises(ValueError, match="enabled panel"):
        set_roles(config, judge_id=None, panel_ids=[])

    with pytest.raises(ValueError, match="unknown provider"):
        set_roles(config, judge_id=None, panel_ids=["missing"])

    monkeypatch.setenv("CLOUD_KEY", "secret")
    local_only_cfg = ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="local1",
                base_url="http://127.0.0.1:8001/v1",
                model="m1",
                roles=["panel", "judge"],
            ),
            ProviderDescriptor(
                id="local2",
                base_url="http://127.0.0.1:8002/v1",
                model="m2",
                roles=[],
            ),
            ProviderDescriptor(
                id="cloud",
                base_url="https://api.vendor.example/v1",
                model="m3",
                roles=["panel"],
                api_key_env="CLOUD_KEY",
            ),
        ],
        defaults=Defaults(preset="local-only", analysis_model="local1"),
        presets={
            "council": {"panel": ["local1", "cloud"], "analysis": "local1"},
            "local-only": {"panel": ["local1"], "analysis": "local1"},
        },
    )

    swapped_local = set_roles(local_only_cfg, judge_id="local2", panel_ids=["local2", "cloud"])
    assert swapped_local.defaults.preset == "local-only"
    assert swapped_local.presets["local-only"].panel == ["local2"]
    assert swapped_local.presets["local-only"].analysis == "local2"

    with pytest.raises(ValueError, match="local-only"):
        set_roles(local_only_cfg, judge_id="cloud", panel_ids=["local2", "cloud"])
    with pytest.raises(ValueError, match="local-only"):
        set_roles(local_only_cfg, judge_id=None, panel_ids=["cloud"])


@pytest.mark.skipif(os.name != "nt", reason="Windows process environment is case-insensitive")
def test_windows_case_variant_env_keys_not_pruned_and_failed_persist_cleans_env(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("GATE_CASE_SHARED_KEY", raising=False)
    monkeypatch.delenv("GATE_CASE_LEAK_KEY", raising=False)

    env_path = tmp_path / ".imladris/.env"
    env_path.parent.mkdir(parents=True)
    env_path.write_text("GATE_CASE_SHARED_KEY=shared-secret\n", encoding="utf-8")
    cfg_path = tmp_path / "config.json"
    _write_json(
        cfg_path,
        {
            "defaults": {"analysis_model": None},
            "providers": [
                {
                    "id": "first",
                    "base_url": "https://api.first.example/v1",
                    "model": "m1",
                    "roles": ["panel"],
                    "api_key_env": "GATE_CASE_SHARED_KEY",
                },
                {
                    "id": "second",
                    "base_url": "https://api.second.example/v1",
                    "model": "m2",
                    "roles": ["panel"],
                    "api_key_env": "gate_case_shared_key",
                },
            ],
        },
    )

    draft = load_draft(cfg_path, env_path=env_path)
    after = delete_member(draft, "first")
    prune = orphaned_env_keys(draft, after)
    assert prune == ()
    persist(after, {}, cfg_path, prune_env_keys=("GATE_CASE_SHARED_KEY",), env_path=env_path)

    assert "GATE_CASE_SHARED_KEY=shared-secret" in env_path.read_text(encoding="utf-8")
    assert [p.id for p in load_config(str(cfg_path)).providers] == ["second"]

    broken_env = tmp_path / "broken.env"
    broken_env.write_text(
        "gate_case_leak_key=file-only\nLEGACY='unclosed \"quote\n",
        encoding="utf-8",
    )
    local_cfg = ImladrisConfig(
        providers=[_all_roles("local")],
        defaults=Defaults(analysis_model="local"),
    )
    with pytest.raises(ValueError, match="single and double quotes"):
        persist(
            local_cfg,
            {"GATE_CASE_LEAK_KEY": "new-val"},
            tmp_path / "unused.json",
            env_path=broken_env,
        )

    assert os.environ.get("GATE_CASE_LEAK_KEY") is None


def test_persist_pruning_preserves_preexisting_exported_process_env_var(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GATE_EXPORTED_PRUNE_KEY", "already-exported")
    monkeypatch.delenv("GATE_FILE_ONLY_PRUNE_KEY", raising=False)
    env_path = tmp_path / ".imladris/.env"
    env_path.parent.mkdir(parents=True)
    env_path.write_text(
        "GATE_EXPORTED_PRUNE_KEY=already-exported\nGATE_FILE_ONLY_PRUNE_KEY=from-file\n",
        encoding="utf-8",
    )
    config = ImladrisConfig(
        providers=[_all_roles("local")],
        defaults=Defaults(analysis_model="local"),
    )

    persist(
        config,
        {},
        tmp_path / "config.json",
        prune_env_keys=("GATE_EXPORTED_PRUNE_KEY", "GATE_FILE_ONLY_PRUNE_KEY"),
        env_path=env_path,
    )

    env_text = env_path.read_text(encoding="utf-8")
    assert "GATE_EXPORTED_PRUNE_KEY" not in env_text
    assert "GATE_FILE_ONLY_PRUNE_KEY" not in env_text
    assert os.environ.get("GATE_EXPORTED_PRUNE_KEY") == "already-exported"
    assert os.environ.get("GATE_FILE_ONLY_PRUNE_KEY") is None


def test_persist_preserves_symlinked_config_and_env_targets(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("SYM_API_KEY", raising=False)
    shared = tmp_path / "shared"
    shared.mkdir()
    real_cfg = shared / "council.json"
    real_env = shared / "secrets.env"
    real_cfg.write_text('{"prior": true}\n', encoding="utf-8")
    real_env.write_text("KEEP=1\n", encoding="utf-8")

    home_dir = tmp_path / ".imladris"
    home_dir.mkdir()
    link_cfg = home_dir / "config.json"
    link_env = home_dir / ".env"
    try:
        link_cfg.symlink_to(real_cfg)
        link_env.symlink_to(real_env)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable on this host: {exc}")

    config = add_member(
        None,
        _all_roles("cloud", api_key_env="SYM_API_KEY"),
        token_changes={"SYM_API_KEY": "sym-secret"},
    )
    persist(config, {"SYM_API_KEY": "sym-secret"}, link_cfg, env_path=link_env)

    assert link_cfg.is_symlink()
    assert link_env.is_symlink()
    assert link_cfg.resolve() == real_cfg.resolve()
    assert link_env.resolve() == real_env.resolve()
    assert '"id": "cloud"' in real_cfg.read_text(encoding="utf-8")
    assert (home_dir / "config.json.bak").read_text(encoding="utf-8") == '{"prior": true}\n'
    env_text = real_env.read_text(encoding="utf-8")
    assert "KEEP=1" in env_text
    assert "SYM_API_KEY=sym-secret" in env_text


@pytest.mark.skipif(os.name != "nt", reason="Windows process environment is case-insensitive")
def test_windows_process_env_precedence_and_unicode_dotless_i_key_identity(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("GATE_PREC_KEY", "current-export")
    monkeypatch.delenv("GATE_UNI_TEST_I", raising=False)

    env_path = tmp_path / ".imladris/.env"
    env_path.parent.mkdir(parents=True)
    env_path.write_text("gate_prec_key=stale-disk\n", encoding="utf-8")
    cfg_path = tmp_path / "config.json"
    _write_json(
        cfg_path,
        {
            "defaults": {"analysis_model": None},
            "providers": [
                {
                    "id": "cloud",
                    "base_url": "https://api.vendor.example/v1",
                    "model": "m",
                    "roles": ["panel"],
                    "api_key_env": "GATE_PREC_KEY",
                }
            ],
        },
    )

    draft = load_draft(cfg_path, env_path=env_path)
    plan = plan_token_update(draft, "cloud", api_key_env="GATE_PREC_RENAMED", token="")
    assert plan.changes == {"GATE_PREC_RENAMED": "current-export"}

    env_path.write_text("gate_prec_key=\n", encoding="utf-8")
    draft_empty_file = load_draft(cfg_path, env_path=env_path)
    assert draft_empty_file.token_present == {"GATE_PREC_KEY": True}
    assert draft_empty_file.full_validation_error is None

    uni_env = tmp_path / "uni.env"
    uni_env.write_text("GATE_UNI_TEST_I=shared-uni-secret\n", encoding="utf-8")
    uni_cfg = tmp_path / "uni.json"
    _write_json(
        uni_cfg,
        {
            "defaults": {"analysis_model": None},
            "providers": [
                {
                    "id": "first",
                    "base_url": "https://api.first.example/v1",
                    "model": "m1",
                    "roles": ["panel"],
                    "api_key_env": "GATE_UNI_TEST_I",
                },
                {
                    "id": "second",
                    "base_url": "https://api.second.example/v1",
                    "model": "m2",
                    "roles": ["panel"],
                    "api_key_env": "GATE_UNI_TEST_\u0131",
                },
            ],
        },
    )

    uni_draft = load_draft(uni_cfg, env_path=uni_env)
    after = delete_member(uni_draft, "first")
    assert orphaned_env_keys(uni_draft, after) == ()
    persist(after, {}, uni_cfg, prune_env_keys=("GATE_UNI_TEST_I",), env_path=uni_env)
    assert "GATE_UNI_TEST_I=shared-uni-secret" in uni_env.read_text(encoding="utf-8")
    assert [p.id for p in load_config(str(uni_cfg)).providers] == ["second"]
