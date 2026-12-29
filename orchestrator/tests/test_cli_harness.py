"""Harness wiring: idempotent, backup-first, never-clobber."""

from __future__ import annotations

import json
import tomllib

import pytest

from orchestrator.cli.harness import (
    codex_tool_output_token_limit,
    set_codex_tool_output_token_limit,
    wire_claude_code,
    wire_codex,
    wire_opencode,
)
from orchestrator.settings import load_config


def test_wire_claude_code_global(tmp_path):
    path = wire_claude_code(tmp_path, "global")
    assert path == tmp_path / ".claude.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["mcpServers"]["imladris"]["command"] == "imladris-mcp"
    assert data["mcpServers"]["imladris"]["env"]["IMLADRIS_CONFIG"] == "~/.imladris/config.json"


def test_wire_claude_code_preserves_other_servers_and_backs_up(tmp_path):
    path = tmp_path / ".claude.json"
    path.write_text(
        json.dumps({"mcpServers": {"other": {"command": "x"}}, "numWindows": 3}), encoding="utf-8"
    )
    wire_claude_code(tmp_path, "global")
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["mcpServers"]["other"]["command"] == "x"
    assert data["numWindows"] == 3
    assert "imladris" in data["mcpServers"]
    assert (tmp_path / ".claude.json.bak").exists()


def test_wire_claude_code_is_idempotent(tmp_path):
    wire_claude_code(tmp_path, "global")
    first = (tmp_path / ".claude.json").read_text(encoding="utf-8")
    wire_claude_code(tmp_path, "global")
    assert (tmp_path / ".claude.json").read_text(encoding="utf-8") == first


def test_wire_claude_code_workspace(tmp_path):
    path = wire_claude_code(tmp_path, "workspace")
    assert path == tmp_path / ".mcp.json"
    assert "imladris" in json.loads(path.read_text(encoding="utf-8"))["mcpServers"]


def test_wire_codex_creates_table(tmp_path):
    path = wire_codex(tmp_path)
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert data["mcp_servers"]["imladris"]["command"] == "imladris-mcp"
    assert data["mcp_servers"]["imladris"]["env"]["IMLADRIS_CONFIG"] == "~/.imladris/config.json"


def test_wire_codex_preserves_existing_and_is_idempotent(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(
        'model = "gpt-5"\n\n[mcp_servers.other]\ncommand = "other-mcp"\n', encoding="utf-8"
    )
    wire_codex(tmp_path)
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert data["model"] == "gpt-5"
    assert data["mcp_servers"]["other"]["command"] == "other-mcp"
    assert data["mcp_servers"]["imladris"]["command"] == "imladris-mcp"
    after_first = path.read_text(encoding="utf-8")
    wire_codex(tmp_path)
    assert path.read_text(encoding="utf-8") == after_first


def test_set_codex_tool_output_token_limit_preserves_existing_tables(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(
        'model = "gpt-5"\n\n[mcp_servers.other]\ncommand = "other-mcp"\n',
        encoding="utf-8",
    )

    set_codex_tool_output_token_limit(tmp_path, 128000)

    text = path.read_text(encoding="utf-8")
    data = tomllib.loads(text)
    assert data["tool_output_token_limit"] == 128000
    assert data["model"] == "gpt-5"
    assert data["mcp_servers"]["other"]["command"] == "other-mcp"
    assert text.index("tool_output_token_limit") < text.index("[mcp_servers.other]")
    assert codex_tool_output_token_limit(tmp_path) == 128000


def test_set_codex_tool_output_token_limit_updates_existing_value(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text("tool_output_token_limit = 1600\n", encoding="utf-8")

    set_codex_tool_output_token_limit(tmp_path, 32000)

    assert tomllib.loads(path.read_text(encoding="utf-8"))["tool_output_token_limit"] == 32000


def test_wire_opencode(tmp_path):
    path = wire_opencode(tmp_path)
    assert path == tmp_path / ".config" / "opencode" / "opencode.json"
    entry = json.loads(path.read_text(encoding="utf-8"))["mcp"]["imladris"]
    assert entry["type"] == "local"
    assert entry["command"] == ["imladris-mcp"]
    assert entry["environment"]["IMLADRIS_CONFIG"] == "~/.imladris/config.json"


def test_harness_wiring_targets_existing_yaml_config_and_rewires_stale_entries(
    tmp_path, monkeypatch
):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("HOME", str(tmp_path))

    yaml_cfg = tmp_path / ".imladris" / "config.yaml"
    yaml_cfg.parent.mkdir(parents=True)
    yaml_cfg.write_text(
        "providers:\n"
        "  - id: yaml-local\n"
        "    base_url: http://127.0.0.1:8000/v1\n"
        "    model: m\n"
        "    roles: [panel]\n",
        encoding="utf-8",
    )

    claude_path = tmp_path / ".claude.json"
    claude_path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "other": {"command": "other"},
                    "imladris": {
                        "command": "imladris-mcp",
                        "env": {"IMLADRIS_CONFIG": "~/.imladris/config.json"},
                    },
                }
            }
        ),
        encoding="utf-8",
    )
    codex_file = tmp_path / ".codex" / "config.toml"
    codex_file.parent.mkdir(parents=True)
    codex_file.write_text(
        "[mcp_servers.imladris]\n"
        'command = "imladris-mcp"\n'
        'env = { IMLADRIS_CONFIG = "~/.imladris/config.json" }\n',
        encoding="utf-8",
    )
    opencode_file = tmp_path / ".config" / "opencode" / "opencode.json"
    opencode_file.parent.mkdir(parents=True)
    opencode_file.write_text(
        json.dumps(
            {
                "mcp": {
                    "imladris": {
                        "type": "local",
                        "command": ["imladris-mcp"],
                        "environment": {"IMLADRIS_CONFIG": "~/.imladris/config.json"},
                    }
                }
            }
        ),
        encoding="utf-8",
    )

    wire_claude_code(tmp_path, "global")
    wire_codex(tmp_path)
    wire_opencode(tmp_path)

    claude_env = json.loads(claude_path.read_text(encoding="utf-8"))["mcpServers"]["imladris"][
        "env"
    ]["IMLADRIS_CONFIG"]
    codex_env = tomllib.loads(codex_file.read_text(encoding="utf-8"))["mcp_servers"]["imladris"][
        "env"
    ]["IMLADRIS_CONFIG"]
    opencode_env = json.loads(opencode_file.read_text(encoding="utf-8"))["mcp"]["imladris"][
        "environment"
    ]["IMLADRIS_CONFIG"]

    assert claude_env == "~/.imladris/config.yaml"
    assert codex_env == "~/.imladris/config.yaml"
    assert opencode_env == "~/.imladris/config.yaml"
    assert (tmp_path / ".claude.json.bak").exists()
    assert (tmp_path / ".codex" / "config.toml.bak").exists()
    assert (tmp_path / ".config" / "opencode" / "opencode.json.bak").exists()

    monkeypatch.setenv("IMLADRIS_CONFIG", codex_env)
    loaded = load_config()
    assert list(loaded.provider_map()) == ["yaml-local"]


def test_wire_codex_serializes_non_bmp_unicode_config_path_as_valid_toml(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    unicode_cfg = tmp_path / "\U0001f9ea" / "imladris.yaml"
    unicode_cfg.parent.mkdir(parents=True)
    unicode_cfg.write_text(
        "providers:\n"
        "  - id: emoji-local\n"
        "    base_url: http://127.0.0.1:8000/v1\n"
        "    model: m\n"
        "    roles: [panel]\n",
        encoding="utf-8",
    )

    codex_file = wire_codex(tmp_path, config_path=unicode_cfg)
    parsed = tomllib.loads(codex_file.read_text(encoding="utf-8"))
    wired_value = parsed["mcp_servers"]["imladris"]["env"]["IMLADRIS_CONFIG"]
    assert wired_value == "~/\U0001f9ea/imladris.yaml"

    monkeypatch.setenv("IMLADRIS_CONFIG", wired_value)
    assert list(load_config().provider_map()) == ["emoji-local"]


@pytest.mark.parametrize("special", ["\u0085", "\u2028", "\u2029", "\U0001f9ea"])
def test_wire_codex_and_token_limit_preserve_unicode_and_line_separator_paths(tmp_path, special):
    cfg_path = tmp_path / f"dir{special}sub" / "imladris.yaml"
    codex_file = wire_codex(tmp_path, config_path=cfg_path)
    set_codex_tool_output_token_limit(tmp_path, 128000)

    parsed = tomllib.loads(codex_file.read_text(encoding="utf-8"))
    assert parsed["tool_output_token_limit"] == 128000
    assert parsed["mcp_servers"]["imladris"]["env"]["IMLADRIS_CONFIG"] == (
        f"~/dir{special}sub/imladris.yaml"
    )


def test_wire_claude_code_workspace_targets_home_yaml_when_workspace_has_no_config(
    tmp_path, monkeypatch
):
    home = tmp_path / "home"
    workspace = tmp_path / "project"
    workspace.mkdir()
    monkeypatch.setenv("HOME", str(home))

    yaml_cfg = home / ".imladris" / "config.yaml"
    yaml_cfg.parent.mkdir(parents=True)
    yaml_cfg.write_text(
        "providers:\n"
        "  - id: home-yaml\n"
        "    base_url: http://127.0.0.1:8000/v1\n"
        "    model: m\n"
        "    roles: [panel]\n",
        encoding="utf-8",
    )

    mcp_json = wire_claude_code(workspace, "workspace")
    wired = json.loads(mcp_json.read_text(encoding="utf-8"))["mcpServers"]["imladris"]["env"][
        "IMLADRIS_CONFIG"
    ]
    assert wired == "~/.imladris/config.yaml"

    monkeypatch.chdir(workspace)
    monkeypatch.setenv("IMLADRIS_CONFIG", wired)
    assert list(load_config().provider_map()) == ["home-yaml"]


def test_wire_codex_replaces_nested_imladris_env_subtable_and_preserves_comments(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(
        "# top user comment\n"
        'model = "gpt-5"\n\n'
        "[mcp_servers.imladris] # inline comment\n"
        'command = "imladris-mcp"\n\n'
        "[mcp_servers.imladris.env]\n"
        'IMLADRIS_CONFIG = "~/.imladris/old.json"\n'
        'EXTRA = "old"\n\n'
        "# keep other comment\n"
        "[mcp_servers.other]\n"
        'command = "other-mcp"\n',
        encoding="utf-8",
    )

    wire_codex(tmp_path)
    first_text = path.read_text(encoding="utf-8")
    parsed = tomllib.loads(first_text)

    assert parsed["model"] == "gpt-5"
    assert parsed["mcp_servers"]["imladris"] == {
        "command": "imladris-mcp",
        "env": {"IMLADRIS_CONFIG": "~/.imladris/config.json"},
    }
    assert parsed["mcp_servers"]["other"]["command"] == "other-mcp"
    assert "# top user comment" in first_text
    assert "# keep other comment" in first_text

    wire_codex(tmp_path)
    assert path.read_text(encoding="utf-8") == first_text


def test_set_codex_tool_output_token_limit_ignores_multiline_arrays_and_strings(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(
        'model = "gpt-5"\n'
        "features = [\n"
        '  ["a", "b"],\n'
        '  "c",\n'
        "]\n"
        'instructions = """\n'
        "[not_a_table]\n"
        "tool_output_token_limit = 999\n"
        '"""\n'
        "literal_note = '''\n"
        "[mcp_servers.imladris]\n"
        "tool_output_token_limit = 888\n"
        "'''\n\n"
        "[mcp_servers.other]\n"
        'command = "other-mcp"\n',
        encoding="utf-8",
    )

    set_codex_tool_output_token_limit(tmp_path, 128000)
    parsed = tomllib.loads(path.read_text(encoding="utf-8"))

    assert parsed["tool_output_token_limit"] == 128000
    assert parsed["features"] == [["a", "b"], "c"]
    assert "[not_a_table]" in parsed["instructions"]
    assert "tool_output_token_limit = 999" in parsed["instructions"]
    assert "[mcp_servers.imladris]" in parsed["literal_note"]
    assert parsed["mcp_servers"]["other"]["command"] == "other-mcp"

    set_codex_tool_output_token_limit(tmp_path, 64000)
    updated = tomllib.loads(path.read_text(encoding="utf-8"))
    assert updated["tool_output_token_limit"] == 64000
    assert "tool_output_token_limit = 999" in updated["instructions"]


def test_wire_codex_with_tool_output_token_limit_preserves_original_backup(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    bak = tmp_path / ".codex" / "config.toml.bak"

    wire_codex(tmp_path, tool_output_token_limit=64000)
    fresh_data = tomllib.loads(path.read_text(encoding="utf-8"))
    assert fresh_data["tool_output_token_limit"] == 64000
    assert fresh_data["mcp_servers"]["imladris"]["command"] == "imladris-mcp"
    assert not bak.exists()

    original = '# original user settings\nmodel = "gpt-5"\n'
    path.write_text(original, encoding="utf-8")

    wire_codex(tmp_path, tool_output_token_limit=128000)
    first_wired = path.read_text(encoding="utf-8")
    wired_data = tomllib.loads(first_wired)
    assert wired_data["model"] == "gpt-5"
    assert wired_data["tool_output_token_limit"] == 128000
    assert wired_data["mcp_servers"]["imladris"]["command"] == "imladris-mcp"
    assert bak.read_text(encoding="utf-8") == original

    wire_codex(tmp_path, tool_output_token_limit=128000)
    assert path.read_text(encoding="utf-8") == first_wired

    for bad_limit in (0, -1, True):
        with pytest.raises(ValueError, match="positive integer"):
            wire_codex(tmp_path, tool_output_token_limit=bad_limit)


@pytest.mark.parametrize(
    "initial_toml,expected_other",
    [
        ("mcp_servers = {}\n", False),
        ('mcp_servers = { other = { command = "other" } }\n', True),
        ('mcp_servers = { other = { command = "other" }, imladris = { command = "old" } }\n', True),
    ],
)
def test_wire_codex_handles_inline_mcp_servers_maps_and_preserves_siblings(
    tmp_path, initial_toml, expected_other
):
    from orchestrator.cli.app import detect_wired_harnesses

    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(initial_toml, encoding="utf-8")

    wire_codex(tmp_path)
    first_text = path.read_text(encoding="utf-8")
    parsed = tomllib.loads(first_text)

    assert parsed["mcp_servers"]["imladris"] == {
        "command": "imladris-mcp",
        "env": {"IMLADRIS_CONFIG": "~/.imladris/config.json"},
    }
    if expected_other:
        assert parsed["mcp_servers"]["other"] == {"command": "other"}
    assert detect_wired_harnesses(tmp_path)["codex"] is True

    wire_codex(tmp_path)
    assert path.read_text(encoding="utf-8") == first_text


def test_codex_tool_output_token_limit_preserves_trailing_inline_comment(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(
        "tool_output_token_limit = 123 # keep limit explanation\n",
        encoding="utf-8",
    )

    wire_codex(tmp_path, tool_output_token_limit=4000)
    text = path.read_text(encoding="utf-8")
    parsed = tomllib.loads(text)

    assert parsed["tool_output_token_limit"] == 4000
    assert "tool_output_token_limit = 4000 # keep limit explanation" in text


def test_wire_codex_rejects_array_of_tables_mcp_servers_without_modifying_file(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    original = '[[mcp_servers]]\nimladris = "first"\n\n[[mcp_servers]]\nname = "second"\n'
    path.write_text(original, encoding="utf-8")

    with pytest.raises(ValueError, match="mcp_servers"):
        wire_codex(tmp_path)

    assert path.read_text(encoding="utf-8") == original
    assert not (tmp_path / ".codex" / "config.toml.bak").exists()


def test_wire_codex_rejects_malformed_bare_cr_toml_without_modifying_file(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    raw = b'model = "one"\rsecond = 2\n'
    path.write_bytes(raw)

    with pytest.raises(ValueError, match="not valid TOML"):
        wire_codex(tmp_path)
    with pytest.raises(ValueError, match="not valid TOML"):
        set_codex_tool_output_token_limit(tmp_path, 4000)

    assert path.read_bytes() == raw
    assert not (tmp_path / ".codex" / "config.toml.bak").exists()


def test_wire_codex_preserves_dotted_mcp_servers_assignments_and_unrelated_env(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(
        'mcp_servers.other.env = { imladris = "unrelated" }\n\n'
        "[mcp_servers.imladris]\n"
        'command = "imladris-mcp"\n'
        'env = { IMLADRIS_CONFIG = "~/.imladris/config.json" }\n',
        encoding="utf-8",
    )

    wire_codex(tmp_path)
    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parsed["mcp_servers"]["other"]["env"]["imladris"] == "unrelated"
    assert parsed["mcp_servers"]["imladris"] == {
        "command": "imladris-mcp",
        "env": {"IMLADRIS_CONFIG": "~/.imladris/config.json"},
    }

    path.write_text('mcp_servers.other = { command = "cmd" }\n', encoding="utf-8")
    wire_codex(tmp_path)
    parsed_other = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parsed_other["mcp_servers"]["other"] == {"command": "cmd"}
    assert parsed_other["mcp_servers"]["imladris"]["command"] == "imladris-mcp"

    path.write_text('mcp_servers.imladris = { command = "old" }\n', encoding="utf-8")
    wire_codex(tmp_path)
    parsed_imladris = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parsed_imladris["mcp_servers"]["imladris"] == {
        "command": "imladris-mcp",
        "env": {"IMLADRIS_CONFIG": "~/.imladris/config.json"},
    }


def test_wire_codex_handles_inline_mcp_servers_with_commented_multiline_array(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(
        'mcp_servers = { other = { command = "cmd", args = [\n'
        '  "--foo", # option\n'
        '  "bar"\n'
        "] } }\n",
        encoding="utf-8",
    )

    wire_codex(tmp_path)
    first_text = path.read_text(encoding="utf-8")
    parsed = tomllib.loads(first_text)
    assert parsed["mcp_servers"]["other"] == {"command": "cmd", "args": ["--foo", "bar"]}
    assert parsed["mcp_servers"]["imladris"] == {
        "command": "imladris-mcp",
        "env": {"IMLADRIS_CONFIG": "~/.imladris/config.json"},
    }
    assert "# option" in first_text

    wire_codex(tmp_path)
    assert path.read_text(encoding="utf-8") == first_text


def test_wire_codex_replaces_nested_array_of_tables_under_imladris(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    path.parent.mkdir(parents=True)
    path.write_text(
        "[mcp_servers.imladris]\n"
        'command = "old"\n\n'
        "[[mcp_servers.imladris.foo]]\n"
        'arg = "x"\n\n'
        "[plugins]\n"
        "enabled = true\n",
        encoding="utf-8",
    )

    wire_codex(tmp_path)
    first_text = path.read_text(encoding="utf-8")
    parsed = tomllib.loads(first_text)
    assert parsed["mcp_servers"]["imladris"] == {
        "command": "imladris-mcp",
        "env": {"IMLADRIS_CONFIG": "~/.imladris/config.json"},
    }
    assert parsed["plugins"] == {"enabled": True}

    wire_codex(tmp_path)
    assert path.read_text(encoding="utf-8") == first_text
