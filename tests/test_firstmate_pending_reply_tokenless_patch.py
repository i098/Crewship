"""Patch 0020: a second mate answer with no corr token is flagged.

A mate may answer a marked request in prose and leave out `corr=<id>`. The
resolve path needs the token, so that answer looked like silence. While a
delivered request waits, each new status line with no token now gets one
informational `note` line in the parent status file. Nothing else changes: the
note never resolves the request and never blocks the parent.
"""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/firstmate-patch-layer.sh"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]

PROSE = "2026-12-06 02:38 UTC mate: persisted open work as task t1. Ready for restart."


def git(repo, *args):
    return subprocess.run(
        [*GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def firstmate(tmp_path):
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


class Home:
    """A scratch parent home with one delivered marked request to mate `m1`."""

    def __init__(self, checkout, tmp_path, before="", gap=""):
        self.checkout = checkout
        self.home = tmp_path / "home"
        self.state = self.home / "state"
        self.state.mkdir(parents=True)
        self.status = self.state / "m1.status"
        self.status.write_text(before)
        self.corr = self.sh(
            'fm_pending_reply_create "$HOME_DIR" "$STATE_DIR" m1 "audit the ledger"'
        )
        # Lines the mate writes between the request and its delivery answer nothing.
        with self.status.open("a") as f:
            f.write(gap)
        self.sh(f'fm_pending_reply_mark_delivered "$STATE_DIR" {self.corr}')

    def sh(self, body):
        script = f'. "$1/bin/fm-pending-reply-lib.sh"\n{body}'
        result = subprocess.run(
            ["bash", "-c", script, "sh", str(self.checkout)],
            env={
                **os.environ,
                "HOME_DIR": str(self.home),
                "STATE_DIR": str(self.state),
                "FM_PENDING_REPLY_NOW": "1000",
            },
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def tick(self):
        self.sh('fm_pending_reply_tick "$STATE_DIR"')

    def phase(self):
        rec = f'"$(fm_pending_reply_path "$STATE_DIR" {self.corr})"'
        return self.sh(f"fm_pending_reply_get {rec} phase").strip()

    def append(self, line):
        with self.status.open("a") as f:
            f.write(line + "\n")

    def notices(self):
        return [
            ln for ln in self.status.read_text().splitlines() if "pending-reply-tokenless" in ln
        ]


def test_prose_answer_gets_one_notice_and_a_token_line_gets_none(firstmate, tmp_path):
    h = Home(
        firstmate,
        tmp_path,
        before="working: a line from before the request\n",
        gap="working: a line between the request and its delivery\n",
    )
    h.tick()
    assert h.notices() == []

    h.append(PROSE)
    h.tick()
    h.tick()
    [notice] = h.notices()
    assert notice.startswith("note [at=")
    assert f"pending-reply-id={h.corr} corr={h.corr} line={PROSE}" in notice
    assert h.phase() == "awaiting_report", "the notice must not resolve the request"

    h.append(f"done [corr={h.corr}]: ledger audited")
    h.tick()
    assert h.phase() == "resolved"
    assert len(h.notices()) == 1


def test_notice_quotes_only_the_first_160_characters(firstmate, tmp_path):
    h = Home(firstmate, tmp_path)
    h.append("mate: " + "x" * 300)
    h.tick()
    [notice] = h.notices()
    quoted = notice.split(" line=", 1)[1]
    assert quoted == ("mate: " + "x" * 154) + "..."
