"""Configurator CLI entry points: doctor report, harness detection, subcommands."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from orchestrator import sessions
from orchestrator.cli.app import detect_wired_harnesses, doctor_report, main
from orchestrator.cli.harness import wire_claude_code, wire_codex, wire_opencode
from orchestrator.model_catalog import CacheStatus, CatalogRefreshResult, ModelMetadata
from orchestrator.settings import Defaults, ImladrisConfig, ProviderDescriptor


def _config(monkeypatch):
    monkeypatch.setenv("K_KEY", "topsecret")
    monkeypatch.setenv("LOCAL_KEY", "localsecret")
    return ImladrisConfig(
        providers=[
            ProviderDescriptor(
                id="cloud",
                base_url="https://api.example.com/v1",
                model="big",
                roles=["panel", "judge"],
                api_key_env="K_KEY",
            ),
            ProviderDescriptor(
                id="local",
                base_url="http://localhost:8000/v1",
                model="small",
                roles=["panel"],
                api_key_env="LOCAL_KEY",
            ),
        ],
        defaults=Defaults(analysis_model="cloud", preset="council"),
        presets={"council": {"panel": ["cloud", "local"], "analysis": "cloud"}},
    )


def test_doctor_report_has_roster_roles_url_egress_and_no_secrets(monkeypatch):
    cfg = _config(monkeypatch)
    report = doctor_report(cfg, {"claude-code": True, "codex": False, "opencode": False})
    assert "cloud" in report and "local" in report
    assert "panel,judge" in report
    assert "curator" not in report.lower()
    assert "cloud: roles=panel,judge model=big" in report
    assert "[off-prem]" in report
    assert "local: roles=panel model=small" in report
    assert "[local]" in report
    assert "Wired harnesses" in report
    assert "claude-code: yes" in report
    assert "topsecret" not in report
    assert "localsecret" not in report
    assert "K_KEY" not in report
    assert "LOCAL_KEY" not in report


def test_doctor_report_marks_keyless_remote_provider_off_prem():
    with pytest.warns(UserWarning, match="Bearer none"):
        cfg = ImladrisConfig(
            providers=[
                ProviderDescriptor(
                    id="remote-keyless",
                    base_url="https://api.vendor.example/v1",
                    model="m",
                    roles=["panel"],
                )
            ]
        )
    report = doctor_report(cfg, {"claude-code": False, "codex": False, "opencode": False})
    assert "remote-keyless: roles=panel model=m ctx=? [off-prem]" in report


def test_detect_wired_harnesses_all_three(tmp_path):
    wire_claude_code(tmp_path, "global")
    wire_codex(tmp_path)
    wire_opencode(tmp_path)
    wired = detect_wired_harnesses(tmp_path)
    assert wired == {"claude-code": True, "codex": True, "opencode": True}


def test_detect_wired_harnesses_ignores_project_paths_and_unrelated_text(tmp_path):
    (tmp_path / ".claude.json").write_text(
        json.dumps(
            {
                "projects": {"C:/git/FEANORS-CODE/imladris": {"hasTrustDialogAccepted": True}},
                "mcpServers": {"other": {"command": "other-mcp"}},
            }
        ),
        encoding="utf-8",
    )
    codex_cfg = tmp_path / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True)
    codex_cfg.write_text(
        '# imladris note\nmodel = "imladris-note"\n[mcp_servers.other]\ncommand = "other"\n',
        encoding="utf-8",
    )
    opencode_cfg = tmp_path / ".config" / "opencode" / "opencode.json"
    opencode_cfg.parent.mkdir(parents=True)
    opencode_cfg.write_text(
        json.dumps({"instructions": "use imladris later", "mcp": {"other": {"type": "local"}}}),
        encoding="utf-8",
    )

    assert detect_wired_harnesses(tmp_path) == {
        "claude-code": False,
        "codex": False,
        "opencode": False,
    }


@pytest.mark.parametrize(
    "claude_body,codex_body,opencode_body",
    [
        ("[]", 'mcp_servers = "imladris"\n', "[]"),
        (
            '{"mcpServers": ["imladris"]}',
            '[mcp_servers]\nimladris = "nope"\n',
            '{"mcp": "imladris"}',
        ),
        (
            '{"mcpServers": {"imladris": "nope"}}',
            "[mcp_servers\nbroken",
            '{"mcp": {"imladris": 1}}',
        ),
        ("{not-json", 'imladris = "top-level"\n', "{not-json"),
    ],
)
def test_detect_wired_harnesses_handles_malformed_and_wrong_typed_files(
    tmp_path, claude_body, codex_body, opencode_body
):
    (tmp_path / ".claude.json").write_text(claude_body, encoding="utf-8")
    codex_cfg = tmp_path / ".codex" / "config.toml"
    codex_cfg.parent.mkdir(parents=True)
    codex_cfg.write_text(codex_body, encoding="utf-8")
    opencode_cfg = tmp_path / ".config" / "opencode" / "opencode.json"
    opencode_cfg.parent.mkdir(parents=True)
    opencode_cfg.write_text(opencode_body, encoding="utf-8")

    assert detect_wired_harnesses(tmp_path) == {
        "claude-code": False,
        "codex": False,
        "opencode": False,
    }


def test_main_help_returns_zero(capsys):
    assert main(["--help"]) == 0
    assert "imladris" in capsys.readouterr().out


def test_clear_sessions_command_clears_local_session_files(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    sessions.write_session({"thread_id": "one", "turns": []})
    sessions.write_session({"thread_id": "two", "turns": []})

    assert main(["clear-sessions", "one"]) == 0
    assert "Cleared 1 session one." in capsys.readouterr().out
    assert not (tmp_path / "one.json").exists()
    assert (tmp_path / "two.json").exists()

    assert main(["clear-sessions"]) == 0
    assert "Cleared 1 sessions." in capsys.readouterr().out
    assert not (tmp_path / "two.json").exists()


def test_clear_sessions_command_rejects_invalid_thread_id_cleanly(capsys):
    assert main(["clear-sessions", "bad/id"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Invalid thread_id" in captured.err


def test_refresh_catalog_command_reports_result(monkeypatch, capsys):
    def fake_refresh(**kwargs):
        return CatalogRefreshResult(
            refreshed=True,
            models=[ModelMetadata("openai", "gpt-4o", context_window=128000)],
            status=CacheStatus(
                path="cache.json",
                exists=True,
                updated_at=1,
                age_seconds=0,
                stale=False,
            ),
        )

    monkeypatch.setattr("orchestrator.cli.app.refresh_cache_if_stale", fake_refresh)

    assert main(["refresh-catalog"]) == 0
    assert "Refreshed model catalog: 1 models cached." in capsys.readouterr().out


def test_doctor_sanitizes_validation_errors_and_never_leaks_headers_or_env_names(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("SECRET_ENV_NAME", raising=False)
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps(
            {
                "defaults": {"preset": "typo"},
                "providers": [
                    {
                        "id": "cloud",
                        "base_url": "https://api.vendor.example/v1",
                        "model": "m",
                        "roles": ["panel"],
                        "api_key_env": "SECRET_ENV_NAME",
                        "headers": {"Authorization": "Bearer SECRET_DEMO_HEADER"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("IMLADRIS_CONFIG", str(config_path))

    rc = main(["doctor"])
    captured = capsys.readouterr()
    combined = captured.out + captured.err

    assert rc == 1
    assert "SECRET_DEMO_HEADER" not in combined
    assert "SECRET_ENV_NAME" not in combined


def test_detect_wired_harnesses_handles_huge_json_integer(tmp_path):
    (tmp_path / ".claude.json").write_text('{"n": ' + ("9" * 5000) + "}", encoding="utf-8")

    assert detect_wired_harnesses(tmp_path) == {
        "claude-code": False,
        "codex": False,
        "opencode": False,
    }


@pytest.mark.parametrize(
    "argv",
    [
        ["--config", "path.json"],
        ["doctr"],
        ["--unknown"],
        ["doctor", "extra"],
        ["refresh-catalog", "extra"],
        ["clear-sessions", "one", "two"],
        ["clear-sessions", "--all"],
        ["clear-sessions", "--"],
        ["--help", "extra"],
    ],
)
def test_main_rejects_unknown_flags_typos_and_extra_args_without_loading_tui(
    tmp_path, monkeypatch, capsys, argv
):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setitem(sys.modules, "orchestrator.cli.tui", None)
    monkeypatch.setattr(
        "orchestrator.cli.app.refresh_cache_if_stale",
        lambda **_kwargs: pytest.fail("refresh_cache_if_stale must not run on invalid args"),
    )

    rc = main(argv)
    captured = capsys.readouterr()

    assert rc == 2
    assert captured.out == ""
    assert captured.err.strip()
    assert "--help" in captured.err


def test_clear_sessions_supports_end_of_options_for_leading_dash_thread_id(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    sessions.write_session({"thread_id": "-dash-thread", "turns": []})

    assert main(["clear-sessions", "--", "-dash-thread"]) == 0
    assert "Cleared 1 session -dash-thread." in capsys.readouterr().out
    assert not (tmp_path / "-dash-thread.json").exists()


@pytest.mark.parametrize(
    "argv",
    [
        ["doctor", "--help"],
        ["refresh-catalog", "-h"],
        ["clear-sessions", "--help"],
    ],
)
def test_main_subcommand_help_prints_usage_without_side_effects(
    tmp_path, monkeypatch, capsys, argv
):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setitem(sys.modules, "orchestrator.cli.tui", None)
    monkeypatch.setattr(
        "orchestrator.cli.app.refresh_cache_if_stale",
        lambda **_kwargs: pytest.fail("refresh_cache_if_stale must not run for --help"),
    )
    monkeypatch.setattr(sessions, "DEFAULT_SESSIONS_DIR", str(tmp_path))
    sessions.write_session({"thread_id": "keep-me", "turns": []})

    rc = main(argv)
    captured = capsys.readouterr()

    assert rc == 0
    assert "imladris" in captured.out
    assert captured.err == ""
    assert (tmp_path / "keep-me.json").exists()


@pytest.mark.skipif(
    os.name != "nt",
    reason="PowerShell installer regression test runs on Windows",
)
def test_install_ps1_provisions_missing_python_and_surfaces_failures(tmp_path):
    repo_root = Path(__file__).resolve().parents[2]
    install_ps1 = repo_root / "scripts" / "install.ps1"
    fake_bin = tmp_path / "fake-bin"
    tool_bin = tmp_path / "tool-bin"
    marker = tmp_path / "py313-installed.flag"
    fake_py = tmp_path / "py313" / "python.exe"
    profile = tmp_path / "profile"
    temp_dir = tmp_path / "temp"
    for directory in (fake_bin, tool_bin, fake_py.parent, profile, temp_dir):
        directory.mkdir(parents=True, exist_ok=True)
    fake_py.write_text("", encoding="utf-8")

    (fake_bin / "uv.cmd").write_text(
        "@echo off\r\n"
        'if "%~1"=="tool" if "%~2"=="dir" if "%~3"=="--bin" goto tool_dir_bin\r\n'
        'if "%~1"=="tool" if "%~2"=="dir" goto tool_dir\r\n'
        'if "%~1"=="python" if "%~2"=="find" goto py_find\r\n'
        'if "%~1"=="python" if "%~2"=="install" goto py_install\r\n'
        'if "%~1"=="tool" if "%~2"=="install" goto tool_install\r\n'
        "exit /b 0\r\n"
        ":tool_dir_bin\r\n"
        f"echo {tool_bin}\r\n"
        "exit /b 0\r\n"
        ":tool_dir\r\n"
        f"echo {tmp_path}\\tools\r\n"
        "exit /b 0\r\n"
        ":py_find\r\n"
        f'if exist "{marker}" (\r\n'
        f"  echo {fake_py}\r\n"
        "  exit /b 0\r\n"
        ")\r\n"
        "echo error: No interpreter found for Python 3.13 1>&2\r\n"
        "exit /b 1\r\n"
        ":py_install\r\n"
        'if "%FAKE_UV_MODE%"=="fail-py-install" exit /b 1\r\n'
        f'echo installed>"{marker}"\r\n'
        "exit /b 0\r\n"
        ":tool_install\r\n"
        'if "%FAKE_UV_MODE%"=="fail-tool-install" exit /b 1\r\n'
        'if "%FAKE_UV_MODE%"=="fail-help" goto write_broken_help\r\n'
        f'>"{tool_bin}\\imladris.cmd" echo @echo off\r\n'
        f'>>"{tool_bin}\\imladris.cmd" echo echo imladris usage\r\n'
        f'>>"{tool_bin}\\imladris.cmd" echo exit /b 0\r\n'
        "exit /b 0\r\n"
        ":write_broken_help\r\n"
        f'>"{tool_bin}\\imladris.cmd" echo @echo off\r\n'
        f'>>"{tool_bin}\\imladris.cmd" echo echo broken python home 1^>^&2\r\n'
        f'>>"{tool_bin}\\imladris.cmd" echo exit /b 1\r\n'
        "exit /b 0\r\n",
        encoding="ascii",
    )

    shells: list[list[str]] = []
    if shutil.which("powershell.exe"):
        shells.append(
            [
                "powershell.exe",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(install_ps1),
                "-Source",
                str(repo_root),
            ]
        )
    if shutil.which("pwsh"):
        shells.append(
            [
                "pwsh",
                "-NoProfile",
                "-File",
                str(install_ps1),
                "-Source",
                str(repo_root),
            ]
        )
    assert shells

    def run_installer(cmd: list[str], mode: str) -> subprocess.CompletedProcess[str]:
        if marker.exists():
            marker.unlink()
        imladris_cmd = tool_bin / "imladris.cmd"
        if imladris_cmd.exists():
            imladris_cmd.unlink()
        env = dict(os.environ)
        env["PATH"] = f"{fake_bin};{env.get('PATH', '')}"
        env["USERPROFILE"] = str(profile)
        env["HOME"] = str(profile)
        env["TEMP"] = str(temp_dir)
        env["TMP"] = str(temp_dir)
        env["TOOL_BIN_DIR"] = str(tool_bin)
        env["FAKE_UV_MODE"] = mode
        return subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=30)

    for cmd in shells:
        ok_proc = run_installer(cmd, "ok")
        assert ok_proc.returncode == 0, ok_proc.stderr + ok_proc.stdout
        assert marker.exists()

        fail_py = run_installer(cmd, "fail-py-install")
        assert fail_py.returncode != 0
        assert not marker.exists()

        fail_tool = run_installer(cmd, "fail-tool-install")
        assert fail_tool.returncode != 0

        fail_help = run_installer(cmd, "fail-help")
        assert fail_help.returncode != 0
        assert "pyvenv.cfg" in (fail_help.stderr + fail_help.stdout)
