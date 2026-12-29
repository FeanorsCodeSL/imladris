"""Config and secret file writers."""

from __future__ import annotations

import os
import stat

from orchestrator.cli.config_writer import write_config
from orchestrator.cli.secrets import write_env
from orchestrator.settings import (
    Defaults,
    ImladrisConfig,
    ProviderDescriptor,
    load_config,
    parse_env_file,
)


def _sample_config(monkeypatch) -> ImladrisConfig:
    monkeypatch.setenv("K_KEY", "secret")
    return ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="cloud",
                base_url="https://api.example.test/v1",
                model="m",
                roles=["panel", "judge"],
                api_key_env="K_KEY",
            ),
            ProviderDescriptor(
                id="local",
                base_url="http://localhost:8000/v1",
                model="small",
                roles=["panel"],
            ),
        ],
        defaults=Defaults(analysis_model="cloud", preset="council"),
        presets={"council": {"panel": ["cloud", "local"], "analysis": "cloud"}},
    )


def test_write_config_no_tokens_pretty_and_backs_up(tmp_path, monkeypatch):
    cfg = _sample_config(monkeypatch)
    path = tmp_path / "config.json"
    write_config(cfg, path)
    text = path.read_text(encoding="utf-8")
    assert "secret" not in text
    assert '"api_key_env": "K_KEY"' in text
    assert "\n  " in text
    write_config(cfg, path)
    assert (tmp_path / "config.json.bak").exists()


def test_config_round_trips_through_load(tmp_path, monkeypatch):
    cfg = _sample_config(monkeypatch)
    path = tmp_path / "config.json"
    write_config(cfg, path)
    reloaded = load_config(str(path))
    assert reloaded.defaults.analysis_model == "cloud"
    assert reloaded.presets["council"].analysis == "cloud"
    assert [p.id for p in reloaded.providers] == ["cloud", "local"]


def test_write_config_expands_tilde_via_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    cfg = _sample_config(monkeypatch)
    written = write_config(cfg, "~/.imladris/config.json")
    assert written == tmp_path / ".imladris/config.json"
    assert written.exists()


def test_write_env_sets_0600_and_merges(tmp_path):
    path = tmp_path / ".env"
    write_env({"A": "1"}, path)
    write_env({"B": "2"}, path)
    body = path.read_text(encoding="utf-8")
    assert "A=1" in body and "B=2" in body
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_write_env_quotes_values_with_spaces(tmp_path):
    path = tmp_path / ".env"
    write_env({"A": "has space"}, path)
    assert "A='has space'" in path.read_text(encoding="utf-8")
    assert parse_env_file(path) == {"A": "has space"}
