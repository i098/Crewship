"""Worker caps: the install into a throwaway root, and the launchers' refusals.

No case starts a systemd unit or moves a process: the launchers are only called
with arguments or an environment they refuse before touching cgroups.
fm-job-selftest on a host is the failure-injection check (docs/fleet-guards.md#worker-caps).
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
HOST = ROOT / "blueprint/fleet/host"


def apply(tmp_path, *flags):
    home = tmp_path / "home"
    (home / ".config/systemd/user").mkdir(parents=True, exist_ok=True)
    (tmp_path / "bin").mkdir(exist_ok=True)
    if not (tmp_path / "templates").exists():
        (tmp_path / "templates").symlink_to(ROOT / "blueprint/ansible/templates")
    playbook = tmp_path / "caps.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars_files": [str(f) for f in sorted((ROOT / "blueprint/ansible/group_vars/all").glob("*.yml"))],
                    "tasks": [{"ansible.builtin.import_tasks": str(ROOT / "blueprint/ansible/tasks/worker_caps.yml")}],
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
        "crewship_worker_caps_bin_dir": str(tmp_path / "bin"),
        "ansible_managed": "Crewship managed",
        "ansible_facts": {"processor_vcpus": 8, "swaptotal_mb": 12287},
        "crewship": {"user": getpass.getuser(), "home": str(home), "start_services": False,
                     "fleet": {"worker_caps": {"enabled": True}}},
    }
    result = subprocess.run(
        [Path(sys.executable).parent / "ansible-playbook", "-i", "localhost,", str(playbook),
         "--extra-vars", json.dumps(variables), *flags],
        capture_output=True, text=True, cwd=tmp_path,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return int(result.stdout.rsplit("changed=", 1)[1].split()[0]), home


def setting(path, key):
    return next(line.split("=", 1)[1] for line in path.read_text().splitlines() if line.startswith(key + "="))


def test_the_launchers_and_slices_install_and_a_second_apply_changes_nothing(tmp_path):
    changed, home = apply(tmp_path, "--check")
    assert changed > 0
    assert not list((tmp_path / "bin").iterdir())
    changed, home = apply(tmp_path)
    assert changed > 0
    for name in ("fm-job", "fm-job-selftest", "fm-agent-scope"):
        installed = tmp_path / "bin" / name
        assert installed.read_bytes() == (HOST / name).read_bytes()
        # Inspect mode bits instead of os.access: /tmp is mounted noexec on some hosts.
        assert installed.stat().st_mode & 0o111 == 0o111
    units = home / ".config/systemd/user"
    assert setting(units / "fm-jobs.slice", "MemoryMax") == "30%"
    assert setting(units / "fm-jobs.slice", "TasksMax") == "1536"
    assert setting(units / "fm-jobs.slice", "CPUQuota") == "400%"
    assert setting(units / "fm-jobs.slice", "MemorySwapMax") == "0"
    assert setting(units / "fm-agents.slice", "MemoryMax") == "60%"
    assert setting(units / "fm-agents.slice", "MemorySwapMax") == "8191M"
    assert not any(line.startswith("MemoryHigh") for line in (units / "fm-agents.slice").read_text().splitlines())
    assert apply(tmp_path)[0] == 0


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        (["only-one"], "usage: fm-agent-scope"),
        (["a/b", "herdr"], "invalid task id: a/b"),
        (["task-1", "tmux"], "unsupported backend: tmux"),
    ],
)
def test_fm_agent_scope_refuses_bad_arguments_and_tells_the_status_file(tmp_path, args, reason):
    status = tmp_path / "task.status"
    result = subprocess.run([HOST / "fm-agent-scope", *args, *([str(status)] if len(args) == 2 else [])],
                            capture_output=True, text=True)
    assert result.returncode == 1
    assert reason in result.stderr
    if len(args) == 2:
        assert f"worker launch refused, no capped cgroup: {reason}" in status.read_text()
        assert status.read_text().startswith("blocked [at=")


@pytest.mark.parametrize(
    ("args", "reason"),
    [([], "usage: fm-job"), (["lint"], "usage: fm-job"), (["deploy", "--", "true"], "unknown profile: deploy")],
)
def test_fm_job_refuses_a_bad_request_with_64(args, reason):
    result = subprocess.run([HOST / "fm-job", *args], capture_output=True, text=True)
    assert result.returncode == 64
    assert reason in result.stderr


def test_fm_job_refuses_to_run_unbounded_without_a_user_manager(tmp_path):
    if "/fm-jobs.slice/fm-job-" in Path("/proc/self/cgroup").read_text():
        pytest.skip("inside an fm-job unit a request runs in place, by design")
    env = {k: v for k, v in os.environ.items() if k != "DBUS_SESSION_BUS_ADDRESS"}
    env["XDG_RUNTIME_DIR"] = str(tmp_path / "none")
    marker = tmp_path / "ran"
    result = subprocess.run([HOST / "fm-job", "test", "--", "touch", str(marker)],
                            capture_output=True, text=True, env=env)
    assert result.returncode == 75
    assert "refusing to run unbounded" in result.stderr
    assert not marker.exists()
