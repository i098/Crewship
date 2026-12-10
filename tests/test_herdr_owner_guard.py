"""herdr.service refuses a server it does not own."""

import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUARD = ROOT / "blueprint/maintenance/herdr-owner-guard"
UNIT = (ROOT / "blueprint/ansible/templates/herdr.service.j2").read_text()


def fake_herdr(tmp_path, sessions):
    path = tmp_path / "herdr"
    path.write_text(
        f"#!{sys.executable}\nprint({json.dumps(json.dumps({'sessions': sessions}))})\n"
    )
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def guard(tmp_path, sessions, **env):
    return subprocess.run(
        [str(GUARD)],
        env={**os.environ, "HERDR_BIN": str(fake_herdr(tmp_path, sessions)), **env},
        capture_output=True, text=True, timeout=30,
    )


def test_server_running_outside_the_unit_is_refused_with_75(tmp_path):
    result = guard(tmp_path, [{"name": "default", "default": True, "running": True, "socket_path": "/s"}])
    assert result.returncode == 75
    assert "could not take over the Herdr server" in result.stderr


def test_no_running_server_lets_the_unit_start(tmp_path):
    result = guard(tmp_path, [{"name": "default", "default": True, "running": False}])
    assert result.returncode == 0


def test_a_named_session_does_not_block_the_default_start(tmp_path):
    sessions = [
        {"name": "default", "default": True, "running": False},
        {"name": "fm-lab-x", "default": False, "running": True},
    ]
    assert guard(tmp_path, sessions).returncode == 0


def test_refusal_sends_one_inbox_note_and_a_free_server_sends_none(tmp_path):
    inbox = tmp_path / "bin/fm-inbox.sh"
    inbox.parent.mkdir()
    inbox.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> {tmp_path}/notes\n')
    inbox.chmod(0o755)
    free = [{"name": "default", "default": True, "running": False}]
    assert guard(tmp_path, free, FM_HOME=str(tmp_path)).returncode == 0
    assert not (tmp_path / "notes").exists()
    taken = [{"name": "default", "default": True, "running": True}]
    assert guard(tmp_path, taken, FM_HOME=str(tmp_path)).returncode == 75
    assert len((tmp_path / "notes").read_text().splitlines()) == 1


def test_unit_skips_a_foreign_server_and_bounds_restarts():
    assert re.search(r"^StartLimitBurst=3$", UNIT, re.M)
    assert re.search(r"^StartLimitIntervalSec=300$", UNIT, re.M)
    assert re.search(r"^ExecCondition=.*herdr-owner-guard$", UNIT, re.M)
    assert "OnFailure" not in UNIT
