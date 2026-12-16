"""Workspace guard: install into a throwaway home, and the guard against a stand-in worker.

The guard runs limited to one test task id (FM_WS_ONLY) with a tiny byte cap and a
scratch state directory. The stand-in shares the test's own cgroup, which is never
provably its own, so the guard reports it and freezes nothing.
"""

import getpass
import grp
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
GUARD = ROOT / "blueprint/fleet/host/fm-workspace-guard"


def apply(tmp_path, *flags):
    home = tmp_path / "home"
    (home / ".config/systemd/user").mkdir(parents=True, exist_ok=True)
    if not (tmp_path / "templates").exists():
        (tmp_path / "templates").symlink_to(ROOT / "blueprint/ansible/templates")
    playbook = tmp_path / "guard.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars_files": [str(f) for f in sorted((ROOT / "blueprint/ansible/group_vars/all").glob("*.yml"))],
                    "tasks": [{"ansible.builtin.import_tasks": str(ROOT / "blueprint/ansible/tasks/workspace_guard.yml")}],
                    "handlers": [
                        {"name": "user", "ansible.builtin.debug": {"msg": "x"}, "listen": "reload user systemd"},
                        {"name": "guard", "ansible.builtin.debug": {"msg": "x"}, "listen": "restart workspace guard"},
                    ],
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
        "crewship_workspace_guard_bin": str(tmp_path / "fm-workspace-guard"),
        "ansible_managed": "Crewship managed",
        "crewship": {"user": getpass.getuser(), "home": str(home), "start_services": False,
                     "fleet": {"workspace_guard": {"enabled": True}}},
    }
    result = subprocess.run(
        [Path(sys.executable).parent / "ansible-playbook", "-i", "localhost,", str(playbook),
         "--extra-vars", json.dumps(variables), *flags],
        capture_output=True, text=True, cwd=tmp_path,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return int(result.stdout.rsplit("changed=", 1)[1].split()[0]), home


def test_the_guard_and_its_enabled_unit_install_and_a_second_apply_changes_nothing(tmp_path):
    assert apply(tmp_path, "--check")[0] > 0
    assert not (tmp_path / "fm-workspace-guard").exists()
    changed, home = apply(tmp_path)
    assert changed > 0
    assert (tmp_path / "fm-workspace-guard").read_bytes() == GUARD.read_bytes()
    units = home / ".config/systemd/user"
    assert f"ExecStart={tmp_path}/fm-workspace-guard watch" in (units / "fm-workspace-guard.service").read_text()
    assert (units / "default.target.wants/fm-workspace-guard.service").resolve() == units / "fm-workspace-guard.service"
    assert apply(tmp_path)[0] == 0


@pytest.fixture
def task(tmp_path):
    if "/fm-jobs.slice/" in Path("/proc/self/cgroup").read_text():
        pytest.skip("the guard skips processes inside an fm-job unit, by design")
    tid = f"wsguard-test-{uuid.uuid4().hex[:8]}"
    state = tmp_path / "home/state"
    state.mkdir(parents=True)
    copy = tmp_path / "copy"
    copy.mkdir()
    (copy / "data").write_bytes(os.urandom(300_000))
    (state / f"{tid}.meta").write_text(f"worktree={copy}\ntasktmp={tmp_path / 'scratch'}\n")
    (state / f"{tid}.status").write_text("")
    worker = subprocess.Popen(["sleep", "120"], env={"PATH": os.environ["PATH"], "FM_TASK_ID": tid,
                                                     "FM_TASK_INBOX": f"{state}/{tid}.inbox"})
    yield tid, state
    worker.kill()
    worker.wait()


def guard(tmp_path, tid, *args, max_bytes="100000"):
    env = {**os.environ, "FM_WS_ONLY": tid, "FM_WS_MAX_BYTES": max_bytes, "FM_WS_STATE": str(tmp_path / "ws-state")}
    return subprocess.run([GUARD, *args], capture_output=True, text=True, env=env)


def test_a_worker_over_its_cap_in_a_shared_cgroup_is_reported_once_and_not_paused(tmp_path, task):
    tid, state = task
    status = state / f"{tid}.status"
    result = guard(tmp_path, tid, "check")
    assert result.returncode == 0, result.stderr
    assert f"task {tid} over its cap" in result.stdout
    assert "so it was not paused" in result.stdout
    lines = status.read_text().splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("blocked [key=workspace-quota] [at=")
    assert "workspace over its per-task cap" in lines[0]
    assert not list((tmp_path / "ws-state").glob("*.frozen"))

    guard(tmp_path, tid, "check")
    assert len(status.read_text().splitlines()) == 1

    (state / f"{tid}.meta").unlink()
    result = guard(tmp_path, tid, "check")
    assert f"task {tid}: its task record is gone" in result.stdout
    assert status.read_text().splitlines()[-1].startswith("resolved [key=workspace-quota]")


def test_a_worker_under_its_cap_gets_no_line(tmp_path, task):
    tid, state = task
    result = guard(tmp_path, tid, "check", max_bytes=str(1 << 40))
    assert result.returncode == 0, result.stderr
    assert "checked 1 workers" in result.stdout
    assert (state / f"{tid}.status").read_text() == ""


@pytest.mark.parametrize(
    ("args", "reason"),
    [
        (["thaw"], "usage: fm-workspace-guard thaw"),
        (["thaw", "../x"], "usage: fm-workspace-guard thaw"),
        (["thaw", "t1", "--grant-gb"], "--grant-gb needs a value"),
        (["thaw", "t1", "--grant-gb", "x"], "grants are whole numbers"),
        (["thaw", "t1"], "task t1 is not paused by this guard"),
        (["nope"], "usage: fm-workspace-guard watch|check|status|thaw"),
    ],
)
def test_bad_requests_are_refused(tmp_path, args, reason):
    result = guard(tmp_path, "t1", *args)
    assert result.returncode == 1
    assert reason in result.stderr
