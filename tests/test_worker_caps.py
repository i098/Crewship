"""Worker caps: the install into a throwaway root, and the launchers' refusals.

No case starts a systemd unit or moves a process: the launchers are only called
with arguments or an environment they refuse before touching cgroups.
fm-job-selftest on a host is the failure-injection check (docs/fleet-guards.md#worker-caps).
"""

import fcntl
import os
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
HOST = ROOT / "blueprint/fleet/host"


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


def test_fm_job_run_inside_wakes_immediately_when_slot0_frees(tmp_path):
    # Replace sleep 1 slot poll with blocking flock -w so freed slot 0 wakes waiters at once.
    state = tmp_path / "fm-job"
    state.mkdir()
    lock0 = open(state / "slot0.lock", "a")
    lock1 = open(state / "slot1.lock", "a")
    fcntl.flock(lock0, fcntl.LOCK_EX | fcntl.LOCK_NB)
    fcntl.flock(lock1, fcntl.LOCK_EX | fcntl.LOCK_NB)
    env = {**os.environ, "XDG_STATE_HOME": str(tmp_path)}
    try:
        job = subprocess.Popen(
            [HOST / "fm-job", "__run", "test-wake", "10", "128M", "0", "echo", "woke"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        time.sleep(0.25)
        assert job.poll() is None
        started = time.monotonic()
        lock0.close()
        out, err = job.communicate(timeout=5)
        elapsed = time.monotonic() - started
    finally:
        lock0.close()
        lock1.close()
    assert job.returncode == 0, err
    assert out == "woke\n"
    assert elapsed < 0.7
