"""Rex: the account's Rex units and the fleet session builder, applied to a throwaway home.

start_services is false, so no Rex server or user manager is touched.
`rex` is a stub that records its calls; no Rex server or Herdr session is touched.
"""

import getpass
import grp
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
GROUP_VARS = [str(f) for f in sorted((ROOT / "blueprint/ansible/group_vars/all").glob("*.yml"))]


def apply(tmp_path, rex, *flags, server_status=None):
    """With server_status set, start_services is on and stubs answer for rex and systemctl.

    Both stubs sit in the test home's ~/.local/bin, first on the user-manager PATH,
    and the runtime directory is a temp path, so the real user manager never answers.
    """
    home = tmp_path / "home"
    (home / ".local/bin").mkdir(parents=True, exist_ok=True)
    if server_status is not None:
        for name, body in (
            ("rex", f'[ "$*" = "--autostart=false server status" ] && exit {server_status}\nexit 0'),
            ("systemctl", 'case "$*" in *show*) echo LoadState=loaded; echo ActiveState=inactive;'
                          ' echo UnitFileState=disabled ;; esac\nexit 0'),
        ):
            stub = home / ".local/bin" / name
            stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "{name} $*" >> {tmp_path}/calls\n{body}\n')
            stub.chmod(0o755)
    if not (tmp_path / "templates").exists():
        (tmp_path / "templates").symlink_to(ROOT / "blueprint/ansible/templates")
    playbook = tmp_path / "rex.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars_files": GROUP_VARS,
                    "tasks": [{"ansible.builtin.import_tasks": str(ROOT / "blueprint/ansible/tasks/rex.yml")}],
                    "handlers": [{"name": "user", "ansible.builtin.debug": {"msg": "x"}, "listen": "reload user systemd"}],
                }
            ]
        )
    )
    variables = {
        "ansible_become": False,
        "crewship_repo": str(ROOT),
        "crewship_blueprint": str(ROOT / "blueprint"),
        "crewship_become_target": False,
        "crewship_group": grp.getgrgid(os.getgid()).gr_name,
        "ansible_managed": "Crewship managed",
        "crewship_user_runtime_dir": str(tmp_path / "run"),
        "crewship": {"user": getpass.getuser(), "home": str(home), "workspace": str(home / "Dev"),
                     "start_services": server_status is not None, "rex": rex},
    }
    result = subprocess.run(
        [Path(sys.executable).parent / "ansible-playbook", "-i", "localhost,", str(playbook),
         "--extra-vars", json.dumps(variables), *flags],
        capture_output=True, text=True, cwd=tmp_path,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return int(result.stdout.rsplit("changed=", 1)[1].split()[0]), home


def keys(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line and not line.startswith("#"))


def test_the_units_bound_restarts_name_the_installed_link_and_a_second_apply_changes_nothing(tmp_path):
    changed, home = apply(tmp_path, {})
    assert changed > 0
    units = home / ".config/systemd/user"
    service = keys(units / "rex.service")
    assert service["ExecStart"] == f"{home}/.local/bin/rex server run --log-format text"
    assert (service["StartLimitIntervalSec"], service["StartLimitBurst"]) == ("900", "5")
    assert (service["OOMPolicy"], service["Delegate"]) == ("continue", "yes")
    assert keys(units / "rex.socket")["ListenStream"] == "%t/rex/server.sock"
    assert (units / "sockets.target.wants/rex.socket").resolve() == units / "rex.socket"
    assert os.access(home / ".local/bin/rex-fleet", os.X_OK)
    assert apply(tmp_path, {})[0] == 0


def test_the_tailnet_listener_runs_the_named_node(tmp_path):
    _, home = apply(tmp_path, {"tailnet": True, "tailnet_hostname": "build-rex"})
    assert keys(home / ".config/systemd/user/rex.service")["ExecStart"] == (
        f"{home}/.local/bin/rex server run --log-format text --tailscale --tailscale-hostname build-rex"
    )


@pytest.mark.parametrize(("status", "started"), [(0, False), (1, True)])
def test_the_socket_starts_only_when_no_rex_server_answers(tmp_path, status, started):
    apply(tmp_path, {}, server_status=status)
    calls = (tmp_path / "calls").read_text().splitlines()
    assert "rex --autostart=false server status" in calls
    assert any(c.startswith("systemctl") and "start" in c.split() and "rex.socket" in c for c in calls) is started


@pytest.mark.parametrize(("rex", "backend", "expected"), [({}, "herdr", True), (None, "herdr", False), (None, "rex", True)])
def test_the_installer_picks_rex_for_the_block_or_the_rex_backend(tmp_path, rex, backend, expected):
    config = yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())["crewship"]
    config["firstmate"]["backend"] = backend
    if rex is not None:
        config["rex"] = rex
    result = subprocess.run(
        [Path(sys.executable).parent / "ansible", "localhost", "-i", "localhost,", "-c", "local",
         "-m", "ansible.builtin.debug", "-a", "var=crewship_installer_selection",
         *[a for f in GROUP_VARS for a in ("-e", f"@{f}")],
         "-e", json.dumps({"crewship_cfg": config, "crewship_blaze_version": "v0"})],
        capture_output=True, text=True, cwd=tmp_path,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    selection = json.loads(result.stdout.split("=>", 1)[1])["crewship_installer_selection"]
    assert ("rex" in selection[selection.index("--tools") + 1].split(",")) is expected


@pytest.fixture
def fleet(tmp_path):
    _, home = apply(tmp_path, {})
    out = home / ".local/bin"
    stub = tmp_path / "bin/rex"
    stub.parent.mkdir()
    stub.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >> {tmp_path}/calls\n'
        f'[ "$1" = kill ] && rm -f {tmp_path}/exists\n'
        f'[ "$1" = new ] && [ -e {tmp_path}/fail ] && exit 1\n'
        f'[ "$1" = ls ] && [ -e {tmp_path}/exists ] && echo "fleet 3 windows"\nexit 0\n'
    )
    stub.chmod(0o755)
    env = {**os.environ, "PATH": f"{stub.parent}:{os.environ['PATH']}", "FM_HOME": str(tmp_path / "fm")}

    def run(*args):
        result = subprocess.run([out / "rex-fleet", *args], capture_output=True, text=True, env=env)
        calls = (tmp_path / "calls").read_text().splitlines()
        (tmp_path / "calls").unlink()
        return result, calls

    return run, tmp_path


def test_rex_fleet_builds_three_tabs_once(fleet):
    run, tmp_path = fleet
    result, calls = run()
    assert result.returncode == 0
    assert "session fleet ready" in result.stdout
    assert calls[1] == "new fleet --window workers -- herdr session attach default"
    assert [c.split(" -- ")[0] for c in calls[2:4]] == [
        "window new -s fleet status --focus=false",
        "window new -s fleet server --focus=false",
    ]
    assert str(tmp_path / "fm") in calls[2]

    (tmp_path / "exists").touch()
    result, calls = run()
    assert "session fleet exists" in result.stdout
    assert calls == ["ls"]


def test_rex_fleet_rebuild_kills_the_old_session_and_makes_it_again(fleet):
    run, tmp_path = fleet
    (tmp_path / "exists").touch()
    result, calls = run("--rebuild")
    assert calls[:3] == ["kill fleet", "ls", "new fleet --window workers -- herdr session attach default"]
    assert "session fleet ready" in result.stdout


def test_rex_fleet_fails_when_rex_cannot_make_the_session(fleet):
    run, tmp_path = fleet
    (tmp_path / "fail").touch()
    result, calls = run()
    assert result.returncode != 0
    assert "ready" not in result.stdout
    assert calls == ["ls", "new fleet --window workers -- herdr session attach default"]
