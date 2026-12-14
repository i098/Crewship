"""Upgrade fixtures never operate on the developer's live terminal server."""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location("ship", ROOT / "scripts/ship.py")
ship = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ship)
MIGRATE = ROOT / "blueprint/maintenance/retire-herdr.py"


def test_upgrade_backs_up_legacy_recipe_and_maps_backend(tmp_path):
    host = tmp_path / "host.yml"
    old = yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())
    old["crewship"]["firstmate"]["backend"] = "herdr"
    old["crewship"]["herdr"] = {"theme": "rose-pine"}
    host.write_text(yaml.safe_dump(old))
    new = ship.load_config(host)
    assert new["crewship"]["firstmate"]["backend"] == "rex"
    assert "herdr" not in new["crewship"]
    assert yaml.safe_load((tmp_path / "host.yml.before-rex").read_text()) == old
    assert ship.load_config(host) == new


def run_upgrade(tmp_path, live=False):
    stub = tmp_path / "bin"
    stub.mkdir(exist_ok=True)
    for name, status in (("pgrep", 0 if live else 1), ("systemctl", 0)):
        cmd = stub / name
        cmd.write_text(f"#!/bin/sh\nexit {status}\n")
        cmd.chmod(0o755)
    return subprocess.run(
        [sys.executable, MIGRATE, str(tmp_path / "Dev/firstmate")],
        env={**os.environ, "HOME": str(tmp_path), "PATH": str(stub)},
        capture_output=True, text=True,
    )


@pytest.mark.parametrize("choice", ["herdr", "", "tmux", "rex"])
def test_upgrade_moves_managed_units_and_migrates_local_homes_once(tmp_path, choice):
    root = tmp_path / "Dev/firstmate"
    mate = tmp_path / "api"
    for home in (root, mate):
        (home / "config").mkdir(parents=True)
        (home / ".git").mkdir()
        (home / "config/backend").write_text(choice + "\n")
    (root / "data").mkdir()
    (root / "data/secondmates.md").write_text(f"- api-s1 - API (home: {mate}; scope: api)\n")
    (mate / ".fm-secondmate-home").write_text("api-s1\n")
    units = tmp_path / ".config/systemd/user"
    units.mkdir(parents=True)
    (units / "herdr.service").write_text("Description=Herdr (Crewship managed)\n")
    (units / "herdr-spaces.timer").write_text("Description=Unmanaged\n")
    result = run_upgrade(tmp_path, live=True)
    assert result.returncode != 0 and "active" in result.stderr
    assert (units / "herdr.service").exists()
    assert (root / "config/backend").read_text() == choice + "\n"
    result = run_upgrade(tmp_path)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["changed"]
    assert not (units / "herdr.service").exists()
    assert (units / "herdr-spaces.timer").exists()
    for home in (root, mate):
        assert (home / "config/backend").read_text().strip() == ("tmux" if choice == "tmux" else "rex")
    assert not json.loads(run_upgrade(tmp_path).stdout)["changed"]
