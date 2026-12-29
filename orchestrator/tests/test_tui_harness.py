from __future__ import annotations

import json
import tomllib

import pytest
from textual.widgets import Checkbox, Input, Static

from orchestrator.cli.tui import ImladrisApp
from orchestrator.cli.tui.screens.harness import HarnessScreen
from orchestrator.settings import load_config


def _dashboard_text(app: ImladrisApp, selector: str) -> str:
    return str(app.screen.query_one(selector, Static).content)


async def _open_harness(app: ImladrisApp, pilot) -> HarnessScreen:
    await pilot.press("down", "enter")
    await pilot.pause()
    assert isinstance(app.screen, HarnessScreen)
    return app.screen


@pytest.mark.asyncio
async def test_wire_claude_code_from_tui_refreshes_dashboard(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("IMLADRIS_CONFIG", raising=False)
    app = ImladrisApp(home=tmp_path)

    async with app.run_test(size=(120, 40)) as pilot:
        await _open_harness(app, pilot)
        claude = app.screen.query_one("#harness-claude-code", Checkbox)
        codex = app.screen.query_one("#harness-codex", Checkbox)
        assert claude.has_focus

        await pilot.press("down")
        assert codex.has_focus

        await pilot.press("up")
        assert claude.has_focus
        assert claude.value is False
        claude.value = True
        await pilot.click("#apply-harnesses")
        await pilot.pause()

        claude = tmp_path / ".claude.json"
        data = json.loads(claude.read_text(encoding="utf-8"))
        assert data["mcpServers"]["imladris"]["command"] == "imladris-mcp"
        assert data["mcpServers"]["imladris"]["env"]["IMLADRIS_CONFIG"] == "~/.imladris/config.json"
        assert "claude-code yes" in _dashboard_text(app, "#harness")


@pytest.mark.asyncio
async def test_wire_codex_from_tui_sets_tool_output_limit(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    app = ImladrisApp(config_path=tmp_path / "missing.json", home=tmp_path)

    async with app.run_test(size=(120, 40)) as pilot:
        await _open_harness(app, pilot)
        app.screen.query_one("#harness-codex", Checkbox).value = True
        app.screen.query_one("#codex-output-limit", Input).value = "128000"
        await pilot.click("#apply-harnesses")
        await pilot.pause()

    codex = tmp_path / ".codex" / "config.toml"
    data = tomllib.loads(codex.read_text(encoding="utf-8"))
    assert data["tool_output_token_limit"] == 128000
    assert data["mcp_servers"]["imladris"]["command"] == "imladris-mcp"


@pytest.mark.asyncio
async def test_wire_harnesses_from_tui_targets_existing_yaml_config(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("IMLADRIS_CONFIG", raising=False)

    yaml_cfg = tmp_path / ".imladris" / "config.yaml"
    yaml_cfg.parent.mkdir(parents=True)
    yaml_cfg.write_text(
        "providers:\n"
        "  - id: yaml-local\n"
        "    base_url: http://127.0.0.1:8000/v1\n"
        "    model: m\n"
        "    roles: [panel, judge]\n"
        "defaults:\n"
        "  analysis_model: yaml-local\n",
        encoding="utf-8",
    )

    app = ImladrisApp(home=tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.press("left", "down", "down", "down", "down", "enter")
        await pilot.pause()
        if not isinstance(app.screen, HarnessScreen):
            app.push_screen(HarnessScreen())
            await pilot.pause()
        app.screen.query_one("#harness-claude-code", Checkbox).value = True
        app.screen.query_one("#harness-codex", Checkbox).value = True
        app.screen.query_one("#harness-opencode", Checkbox).value = True
        await pilot.click("#apply-harnesses")
        await pilot.pause()

    claude_data = json.loads((tmp_path / ".claude.json").read_text(encoding="utf-8"))
    codex_data = tomllib.loads((tmp_path / ".codex" / "config.toml").read_text(encoding="utf-8"))
    opencode_data = json.loads(
        (tmp_path / ".config" / "opencode" / "opencode.json").read_text(encoding="utf-8")
    )
    assert (
        claude_data["mcpServers"]["imladris"]["env"]["IMLADRIS_CONFIG"] == "~/.imladris/config.yaml"
    )
    assert (
        codex_data["mcp_servers"]["imladris"]["env"]["IMLADRIS_CONFIG"] == "~/.imladris/config.yaml"
    )
    assert (
        opencode_data["mcp"]["imladris"]["environment"]["IMLADRIS_CONFIG"]
        == "~/.imladris/config.yaml"
    )


@pytest.mark.asyncio
async def test_harness_screen_preserves_explicit_missing_config_and_blocks_whitespace_selection(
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
        "  - id: other\n"
        "    base_url: http://127.0.0.1:8000/v1\n"
        "    model: m\n"
        "    roles: [panel]\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("IMLADRIS_CONFIG", "~/missing.json")
    app_missing = ImladrisApp(home=tmp_path)
    async with app_missing.run_test(size=(120, 40)) as pilot:
        await _open_harness(app_missing, pilot)
        app_missing.screen.query_one("#harness-codex", Checkbox).value = True
        await pilot.click("#apply-harnesses")
        await pilot.pause()

    codex_file = tmp_path / ".codex" / "config.toml"
    wired_missing = tomllib.loads(codex_file.read_text(encoding="utf-8"))["mcp_servers"][
        "imladris"
    ]["env"]["IMLADRIS_CONFIG"]
    assert wired_missing == "~/missing.json"
    monkeypatch.setenv("IMLADRIS_CONFIG", wired_missing)
    with pytest.raises(FileNotFoundError):
        load_config()

    codex_file.unlink()
    monkeypatch.setenv("IMLADRIS_CONFIG", "   ")
    app_blank = ImladrisApp(home=tmp_path)
    async with app_blank.run_test(size=(120, 40)) as pilot:
        await pilot.press("enter")
        await pilot.pause()
        assert isinstance(app_blank.screen, HarnessScreen)
        app_blank.screen.query_one("#harness-codex", Checkbox).value = True
        await pilot.click("#apply-harnesses")
        await pilot.pause()
        status_text = str(app_blank.screen.query_one("#harness-status", Static).content)
        assert "invalid" in status_text.lower()
        assert isinstance(app_blank.screen, HarnessScreen)

    assert not codex_file.exists()


@pytest.mark.asyncio
async def test_wire_codex_from_tui_with_limit_preserves_pre_wiring_backup(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    codex_file = tmp_path / ".codex" / "config.toml"
    codex_bak = tmp_path / ".codex" / "config.toml.bak"

    app_fresh = ImladrisApp(config_path=tmp_path / "missing.json", home=tmp_path)
    async with app_fresh.run_test(size=(120, 40)) as pilot:
        await _open_harness(app_fresh, pilot)
        app_fresh.screen.query_one("#harness-codex", Checkbox).value = True
        app_fresh.screen.query_one("#codex-output-limit", Input).value = "64000"
        await pilot.click("#apply-harnesses")
        await pilot.pause()

    assert not codex_bak.exists()
    fresh_data = tomllib.loads(codex_file.read_text(encoding="utf-8"))
    assert fresh_data["tool_output_token_limit"] == 64000
    assert fresh_data["mcp_servers"]["imladris"]["command"] == "imladris-mcp"

    original = '# original user settings\nmodel = "gpt-5"\n'
    codex_file.write_text(original, encoding="utf-8")

    app_existing = ImladrisApp(config_path=tmp_path / "missing.json", home=tmp_path)
    async with app_existing.run_test(size=(120, 40)) as pilot:
        await _open_harness(app_existing, pilot)
        app_existing.screen.query_one("#harness-codex", Checkbox).value = True
        app_existing.screen.query_one("#codex-output-limit", Input).value = "128000"
        await pilot.click("#apply-harnesses")
        await pilot.pause()
        assert "codex yes" in _dashboard_text(app_existing, "#harness")

    assert codex_bak.read_text(encoding="utf-8") == original
    wired = tomllib.loads(codex_file.read_text(encoding="utf-8"))
    assert wired["model"] == "gpt-5"
    assert wired["tool_output_token_limit"] == 128000
    assert wired["mcp_servers"]["imladris"]["command"] == "imladris-mcp"
