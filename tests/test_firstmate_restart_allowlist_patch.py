"""Patch 0013 on the complete layer: fm-secondmate-restart.sh --after-allowlist-change.

The tests run the patched script against a scratch home. Its fm-control.sh and fm-send.sh
are fakes: the first logs each relaunch and fails for the ids in `fail`, the second
delivers the persist request and answers it on the mate's status log, as a live mate
does. Without FIRSTMATE_TEST_SOURCE the tests skip.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/firstmate-patch-layer.sh"

FAKE_CONTROL = """#!/usr/bin/env bash
echo "$1 $2" >> "$FM_FAKE_LOG/relaunch"
if grep -qxF "$1" "$FM_FAKE_LOG/fail" 2>/dev/null; then
  echo "error: the replacement agent did not come up"
  exit 1
fi
echo "relaunched $1 harness=omp"
"""

FAKE_SEND = """#!/usr/bin/env bash
. "$(dirname "$0")/fm-pending-reply-lib.sh"
echo "$1" >> "$FM_FAKE_LOG/send"
state=${FM_STATE_OVERRIDE:-$FM_HOME/state}
fm_pending_reply_confirm_delivery "$state" "$FM_PENDING_REPLY_EXISTING_CORR" || exit 1
echo "done [corr=$FM_PENDING_REPLY_EXISTING_CORR]: open records written down" >> "$state/$1.status"
"""


@pytest.fixture(scope="session")
def patched_bin(tmp_path_factory):
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    base = tmp_path_factory.mktemp("layer")
    checkout = base / "source"
    # A clone, not an export: the layer applies three-way and needs upstream's history.
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = subprocess.run(
        ["git", "-C", source, "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    subprocess.run(["git", "-C", str(checkout), "checkout", "-q", "-B", "main", target], check=True)
    subprocess.run(
        ["bash", SCRIPT, "apply", checkout, target, ROOT / "blueprint/patches/firstmate"],
        check=True, capture_output=True,
    )
    bin_dir = base / "bin"
    shutil.copytree(checkout / "bin", bin_dir)
    for name, body in (("fm-control.sh", FAKE_CONTROL), ("fm-send.sh", FAKE_SEND)):
        (bin_dir / name).write_text(body)
    return bin_dir


class Home:
    def __init__(self, bin_dir, root):
        self.bin, self.root = bin_dir, root
        self.state = root / "home/state"
        self.state.mkdir(parents=True)
        self.log = root / "log"
        self.log.mkdir()
        self.config = root / "config.yml"
        self.record = self.state / "secondmate-restart-allowlist"

    def allowlist(self, *models):
        listing = "".join(f"  - {m}\n" for m in models)
        self.config.write_text(f"theme: dark\nenabledModels:\n{listing}other: 1\n")

    def mate(self, mate_id, *, window="fm-x:0", home=None, backend=None):
        lines = ["kind=secondmate", "harness=omp", f"window={window}" if window else "window="]
        if backend:
            lines.append(f"backend={backend}")
        if home:
            lines.append(f"home={home}")
        (self.state / f"{mate_id}.meta").write_text("\n".join(lines) + "\n")

    def fail(self, *mate_ids):
        (self.log / "fail").write_text("".join(f"{m}\n" for m in mate_ids))

    def relaunched(self):
        path = self.log / "relaunch"
        return sorted(path.read_text().splitlines()) if path.exists() else []

    def run(self):
        env = {k: v for k, v in os.environ.items() if not k.startswith("FM_")}
        env.update(
            FM_HOME=str(self.root / "home"),
            FM_OMP_CONFIG=str(self.config),
            FM_FAKE_LOG=str(self.log),
            FM_SECONDMATE_PERSIST_POLL="1",
            FM_SECONDMATE_PERSIST_WAIT="30",
        )
        return subprocess.run(
            ["bash", self.bin / "fm-secondmate-restart.sh", "--after-allowlist-change"],
            env=env, capture_output=True, text=True, timeout=120,
        )


@pytest.fixture
def home(patched_bin, tmp_path):
    return Home(patched_bin, tmp_path)


def test_an_unchanged_allowlist_restarts_nothing(home):
    home.allowlist("b/two", "a/one")
    home.record.write_text("a/one\nb/two\n")  # same set, other order
    home.mate("alpha")
    result = home.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "allowlist unchanged" in result.stdout
    assert home.relaunched() == []


def test_a_changed_allowlist_restarts_each_live_mate_once_and_records_the_value(home):
    home.allowlist("a/one", "b/two", "c/three")
    home.record.write_text("a/one\nb/two\n")
    home.mate("alpha")
    home.mate("beta")
    result = home.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert home.relaunched() == ["alpha relaunch", "beta relaunch"]
    assert [line for line in result.stdout.splitlines() if line.startswith("restarted:")] == [
        "restarted: alpha (omp)",
        "restarted: beta (omp)",
    ]
    assert home.record.read_text() == "a/one\nb/two\nc/three\n"
    again = home.run()
    assert "allowlist unchanged" in again.stdout
    assert home.relaunched() == ["alpha relaunch", "beta relaunch"]


def test_a_failed_restart_keeps_the_old_value_and_a_retry_skips_the_mates_done(home):
    home.allowlist("a/one", "b/two")
    home.record.write_text("a/one\n")
    home.mate("alpha")
    home.mate("beta")
    home.fail("beta")
    result = home.run()
    assert result.returncode == 3, result.stdout + result.stderr
    assert "unreached: beta:" in result.stdout
    assert home.record.read_text() == "a/one\n"

    home.fail()
    retry = home.run()
    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert home.relaunched() == ["alpha relaunch", "beta relaunch", "beta relaunch"]
    assert home.record.read_text() == "a/one\nb/two\n"
    assert not (home.state / "secondmate-restart-allowlist.pending").exists()


def test_a_mate_with_no_live_session_is_reported_and_not_restarted(home):
    home.allowlist("a/one", "b/two")
    home.record.write_text("a/one\n")
    home.mate("alpha")
    home.mate("gone", window="")
    result = home.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "skipped: gone: no live session to restart" in result.stdout
    assert home.relaunched() == ["alpha relaunch"]
    assert (home.log / "send").read_text().split() == ["alpha"]
    assert home.record.read_text() == "a/one\nb/two\n"


def test_a_live_mate_whose_runtime_cannot_prove_a_restart_keeps_the_old_value(home):
    home.allowlist("a/one", "b/two")
    home.record.write_text("a/one\n")
    home.mate("alpha")
    home.mate("stuck", backend="zellij")
    result = home.run()
    assert result.returncode == 3, result.stdout + result.stderr
    assert "unreached: stuck:" in result.stdout
    assert home.relaunched() == ["alpha relaunch"]
    assert home.record.read_text() == "a/one\n"


def test_the_home_that_runs_the_command_is_never_restarted(home):
    home.allowlist("a/one")
    home.mate("self", home=str(home.root / "home"))
    home.mate("alpha", home=str(home.root / "elsewhere"))
    result = home.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert home.relaunched() == ["alpha relaunch"]
