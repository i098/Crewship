"""Worker caps: the install into a throwaway root, and the launchers' refusals.

No case starts a systemd unit or moves a process: the launchers are only called
with arguments or an environment they refuse before touching cgroups.
fm-job-selftest on a host is the failure-injection check (docs/fleet-guards.md#worker-caps).
"""

import os
import subprocess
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
