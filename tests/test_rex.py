"""Rex opt-in server: units, tailnet listener, socket start and the fleet builder.

The play runs against a throwaway home and local connection. With
start_services false no user manager is touched; with it on, stub rex and
systemctl programs in the home's ~/.local/bin answer, so no live server or
socket is touched.
"""

import getpass
import grp
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
import yaml

ROOT = Path(__file__).parents[1]
GROUP_VARS = [str(f) for f in sorted((ROOT / "blueprint/ansible/group_vars/all").glob("*.yml"))]
GROUP_VARS_ARGS = [arg for f in GROUP_VARS for arg in ("-e", f"@{f}")]


def apply(tmp_path, rex, *flags, start_services=False, server_status=None):
    """Apply tasks/rex.yml to a throwaway home.

    With server_status set, start_services is on and stub rex and systemctl
    programs in the home's ~/.local/bin answer, so the real user manager never
    answers.
    """
    if not (tmp_path / "templates").exists():
        (tmp_path / "templates").symlink_to(ROOT / "blueprint/ansible/templates")
    home = tmp_path / "home"
    local_bin = home / ".local/bin"
    local_bin.mkdir(parents=True, exist_ok=True)
    if server_status is not None:
        rex_stub = local_bin / "rex"
        rex_stub.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\n" "rex $*" >> {tmp_path}/calls\n'
            f'if [ "$*" = "--autostart=false server status" ]; then exit {server_status}; fi\n'
            'if [ "$*" = "--autostart=false whoami --json" ]; then\n'
            '  echo \'{"endpoint":"unix:///run/user/1000/rex/server.sock"}\'; exit 0\n'
            'fi\n'
            'exit 0\n'
        )
        rex_stub.chmod(0o755)
        systemctl_stub = local_bin / "systemctl"
        systemctl_stub.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\n" "systemctl $*" >> {tmp_path}/calls\n'
            'case "$*" in *show*) echo LoadState=loaded; echo ActiveState=inactive;'
            ' echo UnitFileState=disabled ;; esac\n'
            'exit 0\n'
        )
        systemctl_stub.chmod(0o755)
    playbook = tmp_path / "rex.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars_files": GROUP_VARS,
                    "tasks": [
                        {"ansible.builtin.import_tasks": str(ROOT / "blueprint/ansible/tasks/rex.yml")}
                    ],
                    "handlers": [
                        {"name": "user", "ansible.builtin.debug": {"msg": "x"}, "listen": "reload user systemd"}
                    ],
                }
            ]
        )
    )
    config = {
        "user": getpass.getuser(),
        "home": str(home),
        "workspace": str(home / "Dev"),
        "start_services": start_services,
    }
    if rex is not None:
        config["rex"] = rex
    variables = {
        "ansible_become": False,
        "crewship_repo": str(ROOT),
        "crewship_blueprint": str(ROOT / "blueprint"),
        "crewship_become_target": False,
        "crewship_group": grp.getgrgid(os.getgid()).gr_name,
        "ansible_managed": "Crewship managed",
        "crewship_user_runtime_dir": str(tmp_path / "run"),
        "crewship": config,
    }
    result = subprocess.run(
        [
            str(Path(sys.executable).parent / "ansible-playbook"),
            "-i", "localhost,", str(playbook),
            *GROUP_VARS_ARGS,
            "--extra-vars", json.dumps(variables),
            *flags,
        ],
        capture_output=True, text=True, cwd=tmp_path,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return int(result.stdout.rsplit("changed=", 1)[1].split()[0]), home, result.stdout


def keys(path):
    return dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line and not line.startswith("#"))


def test_the_units_bound_restarts_name_the_installed_link_and_a_second_apply_changes_nothing(tmp_path):
    changed, home, _ = apply(tmp_path, {})
    assert changed > 0
    units = home / ".config/systemd/user"
    service = keys(units / "rex.service")
    assert service["ExecStart"] == f"{home}/.local/bin/rex server run --log-format text"
    assert (service["StartLimitIntervalSec"], service["StartLimitBurst"]) == ("900", "5")
    assert service["NotifyAccess"] == "main"
    assert service["Restart"] == "on-failure" and service["RestartSec"] == "5s"
    assert (service["KillMode"], service["OOMPolicy"]) == ("mixed", "continue")
    assert (service["OOMScoreAdjust"], service["Delegate"], service["DelegateSubgroup"]) == ("0", "yes", "server")
    text = (units / "rex.service").read_text()
    assert "Environment=GODEBUG=\n" in text
    assert "Environment=REX_CGROUP_DELEGATED=1\n" in text
    assert keys(units / "rex.socket")["ListenStream"] == "%t/rex/server.sock"
    assert keys(units / "rex.socket")["SocketMode"] == "0600"
    assert (units / "sockets.target.wants/rex.socket").resolve() == units / "rex.socket"
    assert stat.S_IMODE((home / ".local/bin/rex-fleet").stat().st_mode) == 0o755
    assert apply(tmp_path, {})[0] == 0


def test_the_tailnet_listener_runs_the_named_node(tmp_path):
    _, home, _ = apply(tmp_path, {"tailnet": True, "tailnet_hostname": "build-rex"})
    assert keys(home / ".config/systemd/user/rex.service")["ExecStart"] == (
        f"{home}/.local/bin/rex server run --log-format text --tailscale --tailscale-hostname build-rex"
    )


def test_the_block_is_opt_in_and_absent_without_it(tmp_path):
    _, home, _ = apply(tmp_path, None)
    assert not (home / ".config/systemd/user/rex.service").exists()
    assert not (home / ".config/systemd/user/rex.socket").exists()
    assert not (home / ".local/bin/rex-fleet").exists()


@pytest.mark.parametrize(("status", "started"), [(0, False), (1, True)])
def test_the_socket_starts_only_when_no_rex_server_answers(tmp_path, status, started):
    apply(tmp_path, {}, start_services=True, server_status=status)
    calls = (tmp_path / "calls").read_text().splitlines()
    assert "rex --autostart=false server status" in calls
    assert any(
        c.startswith("systemctl") and "start" in c.split() and "rex.socket" in c for c in calls
    ) is started
    assert not any("rex.service" in c and "restart" in c for c in calls)


def test_a_changed_unit_waits_for_the_operator_to_restart_rex(tmp_path):
    apply(tmp_path, {}, start_services=True, server_status=0)
    changed, home, output = apply(
        tmp_path, {"tailnet": True, "tailnet_hostname": "build-rex"},
        start_services=True, server_status=0,
    )
    assert changed > 0
    assert "systemctl --user restart rex.service" in output
    assert "--tailscale --tailscale-hostname build-rex" in (
        home / ".config/systemd/user/rex.service").read_text()
    calls = (tmp_path / "calls").read_text().splitlines()
    assert not any("rex.service" in c and "restart" in c for c in calls)


@pytest.fixture
def fleet(tmp_path):
    _, home, _ = apply(tmp_path, {})
    out = home / ".local/bin"
    stub = tmp_path / "bin/rex"
    stub.parent.mkdir()
    stub.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> {tmp_path}/calls\n'
        f'[ "$1" = kill ] && rm -f {tmp_path}/exists\n'
        f'[ "$1" = new ] && [ -e {tmp_path}/fail ] && exit 1\n'
        f'[ "$1" = ls ] && [ -e {tmp_path}/exists ] && echo "fleet 3 windows"\n'
        'exit 0\n'
    )
    stub.chmod(0o755)
    env = {**os.environ, "PATH": f"{stub.parent}:{os.environ['PATH']}", "FM_HOME": str(tmp_path / "fm")}

    def run(*args):
        result = subprocess.run(["bash", str(out / "rex-fleet"), *args], capture_output=True, text=True, env=env)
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


def test_rex_schema_accepts_the_opt_in_block_and_rejects_unknown_values():
    schema = json.loads((ROOT / "blueprint/schemas/crewship.schema.json").read_text())
    base = yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())
    validator = jsonschema.Draft202012Validator(schema)

    good = json.loads(json.dumps(base))
    good["crewship"]["rex"] = {"channel": "stable", "tailnet": True, "tailnet_hostname": "build-rex"}
    assert not list(validator.iter_errors(good))

    for bad in ({"channel": "beta"}, {"tailnet_hostname": "Bad_Name"}, {"unknown": True}):
        config = json.loads(json.dumps(base))
        config["crewship"]["rex"] = bad
        assert list(validator.iter_errors(config)), bad
