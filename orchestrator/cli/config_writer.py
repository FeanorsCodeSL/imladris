"""Persist validated Imladris configuration files as formatted JSON.

Secrets never appear here — providers carry only an ``api_key_env`` name.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import tempfile
from pathlib import Path

from orchestrator.settings import ImladrisConfig, expand_user_path

DEFAULT_CONFIG_PATH = "~/.imladris/config.json"


def _restore_backup(bak_path: Path, prior_bytes: bytes | None, prior_mode: int | None) -> None:
    try:
        if bak_path.exists():
            os.chmod(bak_path, stat.S_IREAD | stat.S_IWRITE)
        if prior_bytes is None:
            bak_path.unlink(missing_ok=True)
            return
        bak_path.write_bytes(prior_bytes)
        if prior_mode is not None:
            os.chmod(bak_path, stat.S_IMODE(prior_mode))
    except OSError:
        pass


def write_config(config: ImladrisConfig, path: str | Path = DEFAULT_CONFIG_PATH) -> Path:
    """Write pretty JSON atomically, creating the directory and backing up any existing file."""
    target = expand_user_path(path)
    destination = target.resolve(strict=False) if target.is_symlink() else target
    target.parent.mkdir(parents=True, exist_ok=True)
    destination.parent.mkdir(parents=True, exist_ok=True)
    payload = config.model_dump(by_alias=True, exclude_none=True)
    content = json.dumps(payload, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".config.", suffix=".tmp", dir=destination.parent)
    tmp_path = Path(tmp_name)
    bak_path = target.with_suffix(target.suffix + ".bak")
    backup_written = False
    prior_bak: bytes | None = None
    prior_bak_mode: int | None = None
    try:
        try:
            handle = open(fd, "w", encoding="utf-8", newline="\n")
        except BaseException:
            os.close(fd)
            raise
        with handle:
            handle.write(content)
        if target.exists():
            if bak_path.exists():
                prior_bak = bak_path.read_bytes()
                prior_bak_mode = bak_path.stat().st_mode
            shutil.copy2(target, bak_path)
            backup_written = True
        os.replace(tmp_path, destination)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        if backup_written:
            _restore_backup(bak_path, prior_bak, prior_bak_mode)
        raise
    return target
