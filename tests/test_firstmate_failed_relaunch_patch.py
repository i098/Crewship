"""Patch 0018: a failed relaunch keeps a mate relaunchable.

The liveness probe treats a missing Herdr pane under a running server as closed
on purpose and records .secondmate-closed-<id>. A pane that vanished because a
relaunch stopped the old one and failed to start the new one is recovery work,
not a deliberate close, so a last `failed` ledger row must keep the mate
relaunchable. A successful relaunch must also drop any stale close marker.
"""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/firstmate-patch-layer.sh"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]

META = "window=sess:w1:p1\nbackend=herdr\nkind=secondmate\nharness=omp\n"

FAKE_HERDR = """#!/bin/sh
case "$1 $2" in
  "pane get") echo '{"error":{"code":"pane_not_found"}}'; exit 1 ;;
  "status --json") printf '{"server":{"running":%s}}\\n' "$FM_FAKE_HERDR_RUNNING" ;;
  *) exit 1 ;;
esac
"""

FAKE_SPAWN = """#!/bin/sh
printf 'fake spawn ok\\n'
exit 0
"""


def git(repo, *args):
    return subprocess.run(
        [*GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def failed_relaunch_firstmate(tmp_path):
    """The carried patch layer on a clone of the supplied upstream checkout."""
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "firstmate"
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = git(Path(source), "rev-parse", "HEAD")
    git(checkout, "checkout", "-q", "-B", "main", target)
    subprocess.run(
        ["bash", str(SCRIPT), "apply", checkout, target, ROOT / "blueprint/patches/firstmate"],
        check=True,
        capture_output=True,
    )
    return checkout


def _home(tmp_path, ledger_lines=(), stale_marker=False):
    home = tmp_path / "home"
    state = home / "state"
    state.mkdir(parents=True)
    (state / "sm1.meta").write_text(META)
    if ledger_lines:
        (state / ".secondmate-relaunch-sm1").write_text("\n".join(ledger_lines) + "\n")
    if stale_marker:
        (state / ".secondmate-closed-sm1").write_text("1796000000\n")
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    herdr = fakebin / "herdr"
    herdr.write_text(FAKE_HERDR)
    herdr.chmod(0o755)
    fake = tmp_path / "fake"
    spawn = fake / "bin"
    spawn.mkdir(parents=True)
    (spawn / "fm-spawn.sh").write_text(FAKE_SPAWN)
    (spawn / "fm-spawn.sh").chmod(0o755)
    return state, fakebin, fake


def _run(checkout, state, fakebin, fake, running):
    """Probe, and relaunch when relaunchable; print status and results."""
    script = """#!/bin/sh
. "$1/bin/fm-secondmate-liveness-lib.sh"
fm_secondmate_liveness_probe "$2" sm1 poll
printf '%s|%s\\n' "$FM_SM_LIVE_STATUS" "$FM_SM_LIVE_STATE"
if [ "$FM_SM_LIVE_STATUS" = relaunchable ]; then
  fm_secondmate_liveness_relaunch "$2" sm1
  printf 'rc=%s\\n' "$?"
fi
"""
    result = subprocess.run(
        ["bash", "-c", script, "probe", str(checkout), str(state / "sm1.meta")],
        env={
            **os.environ,
            "PATH": f"{fakebin}{os.pathsep}{os.environ['PATH']}",
            "STATE": str(state),
            "FM_STATE_OVERRIDE": str(state),
            "FM_HOME": str(state.parent),
            "FM_ROOT_OVERRIDE": str(fake),
            "FM_FAKE_HERDR_RUNNING": running,
        },
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip().splitlines()


def test_missing_pane_with_failed_last_attempt_is_relaunched_and_writes_no_marker(
    failed_relaunch_firstmate, tmp_path
):
    state, fakebin, fake = _home(
        tmp_path, ledger_lines=["1796000000\tattempt", "1796000000\tfailed"]
    )
    lines = _run(failed_relaunch_firstmate, state, fakebin, fake, running="true")
    assert lines[0] == "relaunchable|missing"
    assert not (state / ".secondmate-closed-sm1").exists()
    assert lines[1] == "rc=0"
    assert not (state / ".secondmate-closed-sm1").exists()
    ledger = (state / ".secondmate-relaunch-sm1").read_text().splitlines()
    assert ledger[-1].endswith("\trelaunched")


def test_missing_pane_without_failed_attempt_stays_closed_with_marker(
    failed_relaunch_firstmate, tmp_path
):
    state, fakebin, fake = _home(tmp_path)
    lines = _run(failed_relaunch_firstmate, state, fakebin, fake, running="true")
    assert lines[0] == "skipped|missing"
    assert (state / ".secondmate-closed-sm1").exists()


def test_successful_relaunch_removes_stale_closed_marker(failed_relaunch_firstmate, tmp_path):
    state, fakebin, fake = _home(
        tmp_path,
        ledger_lines=["1796000000\tattempt", "1796000000\tfailed"],
        stale_marker=True,
    )
    assert (state / ".secondmate-closed-sm1").exists()
    lines = _run(failed_relaunch_firstmate, state, fakebin, fake, running="true")
    assert lines[0] == "relaunchable|missing"
    assert lines[1] == "rc=0"
    assert not (state / ".secondmate-closed-sm1").exists()
