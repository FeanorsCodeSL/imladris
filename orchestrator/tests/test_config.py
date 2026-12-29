"""Config & roles: validation, JSON/YAML parity, and the .env loader."""

from __future__ import annotations

import json
import os

import httpx2
import pytest
from pydantic import ValidationError

from orchestrator.cli.secrets import (
    expand_user_path as secrets_expand_user_path,
)
from orchestrator.cli.secrets import (
    validate_env_entries,
    write_env,
)
from orchestrator.settings import (
    Defaults,
    ImladrisConfig,
    Price,
    ProviderDescriptor,
    expand_user_path,
    is_local_base_url,
    load_config,
    load_env_file,
    parse_env_file,
)


def _desc(id, roles, **kw):
    return ProviderDescriptor(id=id, base_url=f"http://{id}/v1", model="m", roles=roles, **kw)


def test_analysis_model_must_be_judge_capable():
    with pytest.raises(ValueError, match="analysis_model"):
        ImladrisConfig(
            providers=[_desc("p", ["panel"])],
            defaults=Defaults(analysis_model="p"),
        )


def test_roles_capable_provider_accepted():
    cfg = ImladrisConfig(
        providers=[_desc("p", ["panel", "judge"])],
        defaults=Defaults(analysis_model="p"),
    )
    assert "judge" in cfg.provider_map()["p"].roles


def test_duplicate_ids_rejected():
    with pytest.raises(ValueError, match="unique"):
        ImladrisConfig(providers=[_desc("p", ["panel"]), _desc("p", ["panel"])])


def test_oversized_preset_panel_rejected():
    with pytest.raises(ValueError, match="exceeds 8"):
        ImladrisConfig(
            providers=[_desc(f"p{i}", ["panel"]) for i in range(9)],
            presets={"big": {"panel": [f"p{i}" for i in range(9)]}},
        )


def test_duplicate_preset_panel_members_rejected():
    with pytest.raises(ValueError, match="duplicate"):
        ImladrisConfig(
            providers=[_desc("p", ["panel"])],
            presets={"dup": {"panel": ["p", "p"]}},
        )


def test_preset_non_panel_member_rejected():
    with pytest.raises(ValueError, match="non-panel"):
        ImladrisConfig(
            providers=[_desc("p", ["panel"]), _desc("j", ["judge"])],
            presets={"x": {"panel": ["p", "j"]}},
        )


def test_missing_env_var_fails_fast(monkeypatch):
    monkeypatch.delenv("SOME_KEY", raising=False)
    with pytest.raises(ValueError, match="SOME_KEY"):
        ImladrisConfig(providers=[_desc("p", ["panel"], api_key_env="SOME_KEY")])


def test_json_and_yaml_load_identically(tmp_path):
    content = {
        "providers": [
            {"id": "a", "base_url": "http://a/v1", "model": "m", "roles": ["panel"]},
        ],
        "presets": {"only": {"panel": ["a"]}},
    }
    json_path = tmp_path / "imladris.json"
    yaml_path = tmp_path / "imladris.yaml"
    json_path.write_text(json.dumps(content), encoding="utf-8")
    yaml_path.write_text(json.dumps(content), encoding="utf-8")
    assert load_config(str(json_path)).model_dump() == load_config(str(yaml_path)).model_dump()


def test_legacy_curator_config_loads_with_removed_fields_stripped(tmp_path):
    content = {
        "defaults": {
            "analysis_model": "a",
            "curation_model": "a",
            "anonymize": True,
            "include_raw": False,
        },
        "providers": [
            {
                "id": "a",
                "base_url": "http://a/v1",
                "model": "m",
                "roles": ["panel", "judge", "curator"],
            },
        ],
        "presets": {"only": {"panel": ["a"], "analysis": "a", "curation": "a"}},
    }
    path = tmp_path / "imladris.json"
    path.write_text(json.dumps(content), encoding="utf-8")

    with pytest.warns(UserWarning, match="Ignoring removed Imladris config fields"):
        cfg = load_config(str(path))

    assert cfg.defaults.analysis_model == "a"
    assert cfg.provider_map()["a"].roles == ["panel", "judge"]
    assert cfg.presets["only"].analysis == "a"


def test_config_dtos_forbid_unknown_keys():
    from pydantic import ValidationError as _VE

    with pytest.raises(_VE):
        ProviderDescriptor(id="p", base_url="http://x/v1", model="m", typo_field=1)
    with pytest.raises(_VE):
        Defaults(maxx_tokens=5)


def test_unknown_top_level_config_key_errors_after_strip(tmp_path):
    content = {
        "providers": [{"id": "a", "base_url": "http://a/v1", "model": "m", "roles": ["panel"]}],
        "totally_unknown": 1,
    }
    path = tmp_path / "imladris.json"
    path.write_text(json.dumps(content), encoding="utf-8")
    with pytest.raises(ValueError):
        load_config(str(path))


def test_keyless_remote_provider_warns(monkeypatch):
    with pytest.warns(UserWarning, match="Bearer none"):
        ImladrisConfig(
            providers=[
                ProviderDescriptor(id="cloud", base_url="https://api.vendor.com/v1", model="m")
            ]
        )


def test_keyless_local_provider_does_not_warn(recwarn):
    ImladrisConfig(
        providers=[ProviderDescriptor(id="local", base_url="http://127.0.0.1/v1", model="m")]
    )
    assert not [w for w in recwarn.list if "Bearer none" in str(w.message)]


def test_safe_status_hides_secret_names(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_TOKEN", "shhh")
    cfg = ImladrisConfig(providers=[_desc("a", ["panel"], api_key_env="MY_TOKEN")])
    status = cfg.safe_status()
    blob = json.dumps(status)
    assert "MY_TOKEN" not in blob
    assert "shhh" not in blob
    assert status["providers"][0]["requires_secret"] is True


def test_unknown_pricing_key_warns():
    with pytest.warns(UserWarning, match="pricing references unknown"):
        ImladrisConfig(providers=[_desc("a", ["panel"])], pricing={"ghost": {"in": 1, "out": 2}})


def test_status_makes_no_network_calls(monkeypatch):
    def forbid(*args, **kwargs):
        raise AssertionError("safe_status must not make network calls")

    monkeypatch.setattr(httpx2, "Client", forbid)
    monkeypatch.setattr(httpx2, "AsyncClient", forbid)
    cfg = ImladrisConfig(providers=[_desc("a", ["panel"])])
    status = cfg.safe_status()
    assert status["budget"]["providers"][0]["provider_id"] == "a"


def test_status_budget_only_for_enabled_providers():
    cfg = ImladrisConfig(providers=[_desc("on", ["panel"]), _desc("off", ["panel"], enabled=False)])
    status = cfg.safe_status()
    assert {b["provider_id"] for b in status["budget"]["providers"]} == {"on"}
    assert {p["id"] for p in status["providers"]} == {"on", "off"}


def test_context_window_and_budget_fields_are_status_visible():
    cfg = ImladrisConfig(
        providers=[
            _desc(
                "a",
                ["panel"],
                context_window=4096,
                resolved_context_window=8192,
                context_window_source="endpoint",
            )
        ]
    )
    status = cfg.safe_status()
    assert status["providers"][0]["context_window"] == 4096
    assert status["providers"][0]["resolved_context_window"] == 8192
    assert status["providers"][0]["context_window_source"] == "endpoint"
    assert status["budget"]["warning_ratio"] == 0.75
    assert status["budget"]["error_ratio"] == 0.9
    assert status["budget"]["providers"][0]["provider_id"] == "a"
    assert status["budget"]["providers"][0]["context_window"] == 4096
    assert status["budget"]["providers"][0]["state"] == "green"


def test_safe_status_budget_estimate_surfaces_warning_and_over_budget_states():
    cfg = ImladrisConfig(
        defaults=Defaults(max_tokens=80),
        providers=[
            _desc("green", ["panel"], context_window=200),
            _desc("amber", ["panel"], context_window=100),
            _desc("red", ["panel"], context_window=80),
        ],
    )

    states = {
        item["provider_id"]: item["state"] for item in cfg.safe_status()["budget"]["providers"]
    }

    assert states == {"green": "green", "amber": "amber", "red": "red"}


def test_env_loader_sets_unset_without_overriding(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text(
        '# a comment\nFOO=bar\nBAZ="quoted value"\nexport QUX=fromfile\nINLINE=val  # trailing\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("FOO", raising=False)
    monkeypatch.setenv("QUX", "preset")
    monkeypatch.delenv("BAZ", raising=False)
    monkeypatch.delenv("INLINE", raising=False)
    load_env_file(env)
    import os

    assert os.environ["FOO"] == "bar"
    assert os.environ["BAZ"] == "quoted value"
    assert os.environ["QUX"] == "preset"
    assert os.environ["INLINE"] == "val"


def test_env_loader_tolerates_missing_file(tmp_path):
    load_env_file(tmp_path / "does-not-exist.env")


def test_env_permission_mode_classification():
    from orchestrator.settings import _mode_is_group_or_other_readable

    assert _mode_is_group_or_other_readable(0o600) is False
    assert _mode_is_group_or_other_readable(0o700) is False
    assert _mode_is_group_or_other_readable(0o640) is True
    assert _mode_is_group_or_other_readable(0o604) is True


def test_safe_status_redacts_header_values():
    cfg = ImladrisConfig(
        providers=[_desc("a", ["panel"], headers={"X-Title": "secretish", "Referer": "http://x"})]
    )
    status = cfg.safe_status()
    assert status["providers"][0]["headers"] == ["Referer", "X-Title"]
    assert "secretish" not in json.dumps(status)


LINE_SEPARATORS = (
    "\r",
    "\n",
    "\x0b",
    "\x0c",
    "\x1c",
    "\x1d",
    "\x1e",
    "\x85",
    "\u2028",
    "\u2029",
)


def _minimal_config_payload(provider_id: str = "a") -> dict:
    return {
        "providers": [
            {
                "id": provider_id,
                "base_url": f"http://{provider_id}/v1",
                "model": "m",
                "roles": ["panel"],
            }
        ]
    }


def test_load_config_expands_tilde_in_imladris_config_env(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("HOME", str(tmp_path))
    config_path = tmp_path / "custom" / "imladris.json"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(json.dumps(_minimal_config_payload("from-env")), encoding="utf-8")
    monkeypatch.setenv("IMLADRIS_CONFIG", "~/custom/imladris.json")

    cfg = load_config()

    assert list(cfg.provider_map()) == ["from-env"]


def test_load_config_expands_tilde_in_explicit_path_and_default_home(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("IMLADRIS_CONFIG", raising=False)

    explicit = tmp_path / "explicit.json"
    explicit.write_text(json.dumps(_minimal_config_payload("explicit")), encoding="utf-8")
    assert list(load_config("~/explicit.json").provider_map()) == ["explicit"]

    default_cfg = tmp_path / ".imladris" / "config.json"
    default_cfg.parent.mkdir(parents=True)
    default_cfg.write_text(json.dumps(_minimal_config_payload("default-home")), encoding="utf-8")
    assert list(load_config().provider_map()) == ["default-home"]


def test_load_env_file_expands_tilde_path_and_default_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("TILDE_CUSTOM_KEY", raising=False)
    monkeypatch.delenv("TILDE_DEFAULT_KEY", raising=False)

    custom_env = tmp_path / "custom.env"
    custom_env.write_text("TILDE_CUSTOM_KEY=custom-val\n", encoding="utf-8")
    default_env = tmp_path / ".imladris" / ".env"
    default_env.parent.mkdir(parents=True)
    default_env.write_text("TILDE_DEFAULT_KEY=default-val\n", encoding="utf-8")

    load_env_file("~/custom.env")
    load_env_file()

    assert os.environ["TILDE_CUSTOM_KEY"] == "custom-val"
    assert os.environ["TILDE_DEFAULT_KEY"] == "default-val"


@pytest.mark.parametrize(
    ("warning_ratio", "error_ratio"),
    [(0.9, 0.9), (0.95, 0.9), (0.5, 0.5), (0.8, 0.7)],
)
def test_defaults_rejects_budget_warning_ratio_at_or_above_error_ratio(warning_ratio, error_ratio):
    with pytest.raises(ValueError, match="budget_warning_ratio"):
        Defaults(budget_warning_ratio=warning_ratio, budget_error_ratio=error_ratio)


def test_defaults_accepts_budget_warning_ratio_below_error_ratio():
    defaults = Defaults(budget_warning_ratio=0.5, budget_error_ratio=1.0)
    assert defaults.budget_warning_ratio == 0.5
    assert defaults.budget_error_ratio == 1.0


@pytest.mark.parametrize(
    "presets",
    [
        {},
        {"council": {"panel": ["a"]}},
    ],
)
def test_unknown_defaults_preset_rejected(presets):
    with pytest.raises(ValueError, match="defaults.preset"):
        ImladrisConfig(
            providers=[_desc("a", ["panel"])],
            defaults=Defaults(preset="local_only"),
            presets=presets,
        )


def test_local_only_preset_rejects_remote_panel_provider(monkeypatch):
    monkeypatch.setenv("CLOUD_KEY", "secret")
    with pytest.raises(ValueError, match="local-only"):
        ImladrisConfig(
            providers=[
                ProviderDescriptor(id="local", base_url="http://127.0.0.1:8000/v1", model="m"),
                ProviderDescriptor(
                    id="cloud",
                    base_url="https://api.openai.com/v1",
                    model="m",
                    api_key_env="CLOUD_KEY",
                ),
            ],
            presets={"local-only": {"panel": ["local", "cloud"]}},
        )


def test_local_only_preset_rejects_keyless_remote_panel_provider():
    with pytest.warns(UserWarning, match="Bearer none"):
        with pytest.raises(ValueError, match="local-only"):
            ImladrisConfig(
                providers=[
                    ProviderDescriptor(id="cloud", base_url="https://api.vendor.com/v1", model="m")
                ],
                presets={"local-only": {"panel": ["cloud"]}},
            )


def test_local_only_preset_rejects_remote_analysis_judge(monkeypatch):
    monkeypatch.setenv("JUDGE_KEY", "secret")
    with pytest.raises(ValueError, match="local-only"):
        ImladrisConfig(
            providers=[
                ProviderDescriptor(id="local", base_url="http://localhost:11434/v1", model="m"),
                ProviderDescriptor(
                    id="cloud-judge",
                    base_url="https://api.anthropic.com/v1",
                    model="m",
                    roles=["judge"],
                    api_key_env="JUDGE_KEY",
                ),
            ],
            presets={"local-only": {"panel": ["local"], "analysis": "cloud-judge"}},
        )


def test_local_only_preset_accepts_local_panel_and_judge_even_with_api_key(monkeypatch):
    monkeypatch.setenv("LOCAL_TOKEN", "local-secret")
    cfg = ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="local",
                base_url="http://127.0.0.1:8000/v1",
                model="m",
                roles=["panel"],
                api_key_env="LOCAL_TOKEN",
            ),
            ProviderDescriptor(
                id="lan-judge",
                base_url="http://vllm.local:8000/v1",
                model="m",
                roles=["judge"],
            ),
        ],
        defaults=Defaults(preset="local-only", analysis_model="lan-judge"),
        presets={"local-only": {"panel": ["local"], "analysis": "lan-judge"}},
    )
    assert cfg.presets["local-only"].panel == ["local"]
    assert cfg.presets["local-only"].analysis == "lan-judge"

    cfg_no_judge = ImladrisConfig(
        providers=[
            ProviderDescriptor(id="local", base_url="http://192.168.1.5:8000/v1", model="m")
        ],
        presets={"local-only": {"panel": ["local"]}},
    )
    assert cfg_no_judge.presets["local-only"].analysis is None


def test_expand_user_path_reexported_and_honors_home_override(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert secrets_expand_user_path is expand_user_path
    assert expand_user_path("~") == tmp_path
    assert expand_user_path("~/.imladris/.env") == tmp_path / ".imladris/.env"
    assert expand_user_path("~\\.imladris\\.env") == tmp_path / ".imladris\\.env"


def test_parse_env_file_handles_legacy_backslashes_and_quotes(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join(
            [
                "# comment line",
                r"RAW_BACKSLASH=a\b\n\t\\c",
                r"INLINE_COMMENT=tok\val  # trailing comment",
                "SINGLE_LITERAL='C:\\Users\\new \"quoted\" #1 \\\\end'",
                r'DOUBLE_LITERAL="part\\part #1 C:\Users\new\tab"',
                "LEGACY_DOLLAR_QUOTE=$'demo'",
                'DOUBLE_COMMENT="val # keep" # trailing',
                "SINGLE_COMMENT='val # keep' # trailing",
                "export EXPORTED=exp\\value",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    parsed = parse_env_file(env_path)

    assert parsed == {
        "RAW_BACKSLASH": r"a\b\n\t\\c",
        "INLINE_COMMENT": r"tok\val",
        "SINGLE_LITERAL": 'C:\\Users\\new "quoted" #1 \\\\end',
        "DOUBLE_LITERAL": r"part\\part #1 C:\Users\new\tab",
        "LEGACY_DOLLAR_QUOTE": "$'demo'",
        "DOUBLE_COMMENT": "val # keep",
        "SINGLE_COMMENT": "val # keep",
        "EXPORTED": r"exp\value",
    }
    assert parse_env_file(tmp_path / "missing.env") == {}


def test_write_env_round_trips_special_characters_and_prefers_single_quotes(tmp_path, monkeypatch):
    env_path = tmp_path / ".env"
    entries = {
        "PLAIN": "sk-plain_123",
        "WITH_SPACE": "has space",
        "WITH_HASH": "tok#not-a-comment",
        "WITH_DQUOTE_AND_BS": 'say "hi" \\n \\\\end',
        "WITH_SQUOTE": "it's",
        "LEGACY_DOLLAR_QUOTE": "$'demo'",
        "TRAILING_BS_WITH_SQUOTE": "it's \\",
        "UNQUOTED_BS": r"tok\en\n\\raw",
    }
    for key in entries:
        monkeypatch.delenv(key, raising=False)

    write_env(entries, env_path)
    raw_text = env_path.read_text(encoding="utf-8")

    assert "PLAIN=sk-plain_123\n" in raw_text
    assert "WITH_SPACE='has space'\n" in raw_text
    assert "WITH_HASH='tok#not-a-comment'\n" in raw_text
    assert "WITH_DQUOTE_AND_BS='say \"hi\" \\n \\\\end'\n" in raw_text
    assert 'WITH_SQUOTE="it\'s"\n' in raw_text
    assert "LEGACY_DOLLAR_QUOTE=\"$'demo'\"\n" in raw_text
    assert "UNQUOTED_BS=tok\\en\\n\\\\raw\n" in raw_text
    assert parse_env_file(env_path) == entries

    load_env_file(env_path)
    for key, expected in entries.items():
        assert os.environ[key] == expected


def test_write_env_preserves_legacy_backslashes_through_merge_prune_and_reload(
    tmp_path, monkeypatch
):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join(
            [
                r"LEGACY_UNQUOTED=tok\en\n\\value",
                "LEGACY_SINGLE='C:\\Users\\new \"x\" \\\\y'",
                r'LEGACY_DOUBLE="C:\Program Files\new\tab"',
                "LEGACY_DOLLAR=$'demo'",
                r"export EXPORTED_KEY=exp\val",
                "PRUNE_ME=old",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    write_env({"NEW_KEY": "val #1"}, env_path, prune_keys=("PRUNE_ME",))
    expected_after_first = {
        "LEGACY_UNQUOTED": r"tok\en\n\\value",
        "LEGACY_SINGLE": 'C:\\Users\\new "x" \\\\y',
        "LEGACY_DOUBLE": r"C:\Program Files\new\tab",
        "LEGACY_DOLLAR": "$'demo'",
        "EXPORTED_KEY": r"exp\val",
        "NEW_KEY": "val #1",
    }
    assert parse_env_file(env_path) == expected_after_first

    write_env({"SECOND_KEY": 'say "quoted" \\end'}, env_path, prune_keys=("EXPORTED_KEY",))
    expected_after_second = {
        "LEGACY_UNQUOTED": r"tok\en\n\\value",
        "LEGACY_SINGLE": 'C:\\Users\\new "x" \\\\y',
        "LEGACY_DOUBLE": r"C:\Program Files\new\tab",
        "LEGACY_DOLLAR": "$'demo'",
        "NEW_KEY": "val #1",
        "SECOND_KEY": 'say "quoted" \\end',
    }
    assert parse_env_file(env_path) == expected_after_second

    for key in expected_after_second:
        monkeypatch.delenv(key, raising=False)
    load_env_file(env_path)
    for key, expected in expected_after_second.items():
        assert os.environ[key] == expected


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "A=B",
        "A B",
        "A\tB",
        "#COMMENT",
        *(f"BAD{sep}KEY" for sep in LINE_SEPARATORS),
    ],
)
def test_validate_env_entries_and_write_env_reject_invalid_keys(tmp_path, bad_key):
    env_path = tmp_path / ".env"
    env_path.write_text("KEEP=original\n", encoding="utf-8")

    with pytest.raises(ValueError):
        validate_env_entries({bad_key: "secret"})
    with pytest.raises(ValueError):
        write_env({bad_key: "secret"}, env_path)

    assert env_path.read_text(encoding="utf-8") == "KEEP=original\n"


@pytest.mark.parametrize(
    "bad_value",
    [
        *(f"secret-prefix{sep}INJECTED=1" for sep in LINE_SEPARATORS),
        "secret-trailing\n",
        "secret-crlf\r\n",
    ],
)
def test_validate_env_entries_and_write_env_reject_line_separators_in_values(tmp_path, bad_value):
    env_path = tmp_path / ".env"
    env_path.write_text("KEEP=original\n", encoding="utf-8")

    with pytest.raises(ValueError) as exc_info:
        validate_env_entries({"API_KEY": bad_value})
    assert "secret-" not in str(exc_info.value)

    with pytest.raises(ValueError):
        write_env({"API_KEY": bad_value}, env_path)

    assert env_path.read_text(encoding="utf-8") == "KEEP=original\n"


def test_legacy_double_quoted_env_backslashes_preserved_through_merge_and_reload(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text('KEY="part\\\\part #1"\nLEGACY=$' + "'demo'\n", encoding="utf-8")

    assert parse_env_file(env_path) == {"KEY": "part\\\\part #1", "LEGACY": "$'demo'"}

    write_env({"OTHER": "1"}, env_path)
    assert parse_env_file(env_path) == {
        "KEY": "part\\\\part #1",
        "LEGACY": "$'demo'",
        "OTHER": "1",
    }


def test_validate_env_entries_and_write_env_reject_mixed_single_and_double_quotes(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("KEEP=original\n", encoding="utf-8")
    secret = 'secret-a\'b "c"'

    with pytest.raises(ValueError) as exc_info:
        validate_env_entries({"API_KEY": secret})
    assert "secret-" not in str(exc_info.value)

    with pytest.raises(ValueError):
        write_env({"API_KEY": secret}, env_path)

    assert env_path.read_text(encoding="utf-8") == "KEEP=original\n"


def test_write_env_rejects_embedded_nul_byte(tmp_path):
    env_path = tmp_path / ".env"
    env_path.write_text("KEEP=1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        validate_env_entries({"API_KEY": "foo\x00bar"})
    with pytest.raises(ValueError):
        write_env({"API_KEY": "foo\x00bar"}, env_path)
    assert env_path.read_text(encoding="utf-8") == "KEEP=1\n"


def test_empty_default_preset_is_rejected():
    with pytest.raises(ValueError, match="defaults.preset"):
        ImladrisConfig(
            providers=[_desc("a", ["panel"])],
            defaults=Defaults(preset=""),
            presets={"council": {"panel": ["a"]}},
        )


def test_config_models_enforce_numeric_bounds():
    for bad_defaults in (
        {"timeout_s": 0},
        {"timeout_s": -1},
        {"timeout_s": float("inf")},
        {"timeout_s": float("nan")},
        {"max_depth": 0},
        {"max_depth": -2},
        {"max_tokens": 0},
        {"max_tokens": -1},
        {"temperature": -0.1},
        {"temperature": 2.1},
        {"temperature": float("nan")},
        {"temperature": float("inf")},
    ):
        with pytest.raises(ValidationError):
            Defaults(**bad_defaults)

    for bad_provider in (
        {"timeout_s": 0},
        {"timeout_s": -5},
        {"timeout_s": float("inf")},
        {"timeout_s": float("nan")},
        {"max_retries": -1},
    ):
        with pytest.raises(ValidationError):
            ProviderDescriptor(id="p", base_url="http://127.0.0.1/v1", model="m", **bad_provider)

    for bad_price in (
        {"in": -0.01},
        {"out": -1},
        {"in": float("nan")},
        {"out": float("inf")},
    ):
        with pytest.raises(ValidationError):
            Price.model_validate(bad_price)

    low_defaults = Defaults(timeout_s=0.1, max_depth=1, max_tokens=1, temperature=0.0)
    high_defaults = Defaults(max_tokens=None, temperature=2.0)
    provider = ProviderDescriptor(
        id="p",
        base_url="http://127.0.0.1/v1",
        model="m",
        timeout_s=0.5,
        max_retries=0,
    )
    zero_price = Price.model_validate({"in": 0, "out": 0})
    assert low_defaults.max_depth == 1
    assert high_defaults.temperature == 2.0
    assert provider.max_retries == 0
    assert zero_price.input == 0 and zero_price.output == 0


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "http://",
        "https://",
        "http:///v1",
        "api.openai.com/v1",
        "localhost:8000/v1",
        "//api.openai.com/v1",
        "ftp://localhost/v1",
        "file:///etc/passwd",
        "http://[::1/v1",
        "http://localhost:notaport/v1",
        "http://localhost:0/v1",
        "http://localhost:8_000/v1",
        "http://localhost:+8000/v1",
        "http://[::1]8000/v1",
        "http://localhost:\u0668000/v1",
        "http://localhost:99999/v1",
        "http://local host/v1",
        r"http://api.openai.com\@localhost/v1",
        "http://./v1",
        "http://../v1",
        "http://.local/v1",
        "http://a..b/v1",
        "http://local%ZZ/v1",
        "http://bad!host/v1",
        "http://256.256.256.256/v1",
        "http://0177.0.0.1/v1",
        "http://2130706433/v1",
        "http://0x08080808/v1",
        "http://8.8.2056/v1",
        "http://localhost/v1\n",
    ],
)
def test_is_local_base_url_fails_closed_on_invalid_urls_and_provider_rejects_bad_base_url(bad_url):
    assert is_local_base_url(bad_url) is False
    with pytest.raises(ValidationError):
        ProviderDescriptor(id="p", base_url=bad_url, model="m")


@pytest.mark.parametrize(
    "unicode_remote_url",
    [
        "https://api\u3002example\u3002test/v1",
        "https://api\uff0eexample\uff0etest/v1",
        "https://api\uff61example\uff61test/v1",
    ],
)
def test_unicode_separator_hostname_classifies_off_prem_and_rejected_by_local_only(
    unicode_remote_url, monkeypatch
):
    monkeypatch.setenv("REMOTE_KEY", "secret")
    assert is_local_base_url(unicode_remote_url) is False
    with pytest.raises(ValueError, match="local-only"):
        ImladrisConfig(
            providers=[
                ProviderDescriptor(
                    id="p",
                    base_url=unicode_remote_url,
                    model="m",
                    api_key_env="REMOTE_KEY",
                )
            ],
            presets={"local-only": {"panel": ["p"]}},
        )


@pytest.mark.parametrize(
    "absolute_remote_url",
    [
        "https://example./v1",
        "https://example\u3002/v1",
        "https://api.openai.com./v1",
    ],
)
def test_trailing_dot_absolute_hostname_classifies_off_prem_and_rejected_by_local_only(
    absolute_remote_url, monkeypatch
):
    monkeypatch.setenv("ABS_REMOTE_KEY", "secret")
    assert is_local_base_url(absolute_remote_url) is False
    with pytest.raises(ValueError, match="local-only"):
        ImladrisConfig(
            providers=[
                ProviderDescriptor(
                    id="p",
                    base_url=absolute_remote_url,
                    model="m",
                    api_key_env="ABS_REMOTE_KEY",
                )
            ],
            presets={"local-only": {"panel": ["p"]}},
        )


@pytest.mark.parametrize(
    "trailing_dot_local_url",
    [
        "http://localhost./v1",
        "http://vllm.local./v1",
        "http://llm.internal./v1",
    ],
)
def test_trailing_dot_reserved_local_hostnames_remain_on_prem(trailing_dot_local_url):
    provider = ProviderDescriptor(id="local", base_url=trailing_dot_local_url, model="m")
    assert provider.base_url == trailing_dot_local_url
    assert is_local_base_url(trailing_dot_local_url) is True


@pytest.mark.parametrize(
    ("url", "expected_local"),
    [
        ("http://localhost:8000/v1", True),
        ("HTTP://LOCALHOST:8000/v1", True),
        ("http://127.0.0.1:11434/v1", True),
        ("http://[::1]:8000/v1", True),
        ("http://192.168.1.5:8000/v1", True),
        ("http://dgx-spark-01:8000/v1", True),
        ("http://vllm.local:8000/v1", True),
        ("http://llm.internal/v1", True),
        ("https://api.openai.com/v1", False),
        ("https://openrouter.ai/api/v1", False),
    ],
)
def test_is_local_base_url_and_provider_accept_valid_http_urls(url, expected_local):
    provider = ProviderDescriptor(id="p", base_url=url, model="m")
    assert provider.base_url == url
    assert is_local_base_url(url) is expected_local


def test_load_config_fails_closed_when_explicit_path_or_env_is_missing(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("IMLADRIS_CONFIG", raising=False)

    (work / "imladris.json").write_text(
        json.dumps(_minimal_config_payload("cwd-fallback")),
        encoding="utf-8",
    )
    home_cfg = tmp_path / ".imladris" / "config.json"
    home_cfg.parent.mkdir(parents=True)
    home_cfg.write_text(json.dumps(_minimal_config_payload("home-fallback")), encoding="utf-8")

    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "missing.json")
    with pytest.raises(FileNotFoundError):
        load_config("~/missing.json")
    with pytest.raises(FileNotFoundError):
        load_config("")
    with pytest.raises(FileNotFoundError):
        load_config("   ")

    for bad_env in (str(tmp_path / "missing-env.json"), "~/missing-env.json", "   "):
        monkeypatch.setenv("IMLADRIS_CONFIG", bad_env)
        with pytest.raises(FileNotFoundError):
            load_config()

    monkeypatch.setenv("IMLADRIS_CONFIG", "")
    assert list(load_config().provider_map()) == ["cwd-fallback"]

    monkeypatch.delenv("IMLADRIS_CONFIG", raising=False)
    assert list(load_config().provider_map()) == ["cwd-fallback"]


@pytest.mark.parametrize(
    "bad_env",
    [
        "",
        "   ",
        "BAD KEY",
        "A=B",
        "#COMMENT",
        "BAD\nKEY",
        "BAD\x00KEY",
    ],
)
def test_provider_rejects_blank_or_invalid_api_key_env(bad_env):
    with pytest.raises(ValidationError):
        ProviderDescriptor(
            id="cloud",
            base_url="https://api.vendor.example/v1",
            model="m",
            api_key_env=bad_env,
        )


def test_api_key_env_status_and_keyless_warning_stay_consistent(monkeypatch):
    with pytest.warns(UserWarning, match="Bearer none"):
        keyless = ImladrisConfig(
            providers=[
                ProviderDescriptor(
                    id="cloud-keyless",
                    base_url="https://api.vendor.example/v1",
                    model="m",
                    api_key_env=None,
                )
            ]
        )
    assert keyless.safe_status()["providers"][0]["requires_secret"] is False

    monkeypatch.setenv("VALID_REMOTE_KEY", "secret")
    keyed = ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="cloud-keyed",
                base_url="https://api.vendor.example/v1",
                model="m",
                api_key_env="VALID_REMOTE_KEY",
            )
        ]
    )
    assert keyed.safe_status()["providers"][0]["requires_secret"] is True
