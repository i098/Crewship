"""Patch 0021: an escalation for an unknown delivery ends.

A record in phase `escalated` with no delivery proof never resolved: the
recovery send needs a completed request turn, and these records never get one.
By the age of the request, the recovery send now runs once while the endpoint of
the mate is alive, and the record closes with one `resolved` line when no
delivery marker exists after the second grace.
"""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/firstmate-patch-layer.sh"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]

CREATED = 1000
FIRST_GRACE = 1800
SECOND_GRACE = 21600
META = "window=sess:w1:p1\nbackend=herdr\nkind=secondmate\nharness=omp\n"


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
    """A scratch parent home with one escalated request to mate `m1`."""

    def __init__(self, checkout, tmp_path):
        self.checkout = checkout
        self.home = tmp_path / "home"
        self.state = self.home / "state"
        self.state.mkdir(parents=True)
        self.status = self.state / "m1.status"
        self.status.write_text("")
        (self.state / "m1.meta").write_text(META)
        self.hook_log = tmp_path / "hook.log"
        self.corr = self.sh(
            'corr=$(fm_pending_reply_create "$HOME_DIR" "$STATE_DIR" m1 "audit the ledger") &&'
            ' fm_pending_reply_mark_delivery_unknown "$STATE_DIR" "$corr" && printf %s "$corr"',
            now=CREATED,
        )
        self.tick(now=CREATED + 60)
        assert self.phase() == "escalated"

    def sh(self, body, now, observation="idle", send_ok=True):
        script = (
            '. "$1/bin/fm-pending-reply-lib.sh"\n'
            f"fm_pending_reply_backend_observation() {{ printf {observation}; }}\n"
            'recovery_hook() { printf "%s\\n" "$2" >> "$HOOK_LOG"; [ -z "$HOOK_FAIL" ]; }\n'
            "export -f recovery_hook\n"
            "FM_PENDING_REPLY_SEND_HOOK=recovery_hook\n"
            f"{body}"
        )
        result = subprocess.run(
            ["bash", "-c", script, "sh", str(self.checkout)],
            env={
                **os.environ,
                "HOME_DIR": str(self.home),
                "STATE_DIR": str(self.state),
                "HOOK_LOG": str(self.hook_log),
                "HOOK_FAIL": "" if send_ok else "1",
                "FM_PENDING_REPLY_NOW": str(now),
            },
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def tick(self, now, observation="idle", send_ok=True):
        self.sh('fm_pending_reply_tick "$STATE_DIR"', now, observation, send_ok)

    def get(self, key):
        rec = f'"$(fm_pending_reply_path "$STATE_DIR" {self.corr})"'
        return self.sh(f"fm_pending_reply_get {rec} {key}", CREATED).strip()

    def phase(self):
        return self.get("phase")

    def sent(self):
        return self.hook_log.read_text().splitlines() if self.hook_log.exists() else []

    def lines(self, verb):
        return [ln for ln in self.status.read_text().splitlines() if ln.startswith(verb)]


def test_record_before_the_first_grace_stays_as_it_is(firstmate, tmp_path):
    h = Home(firstmate, tmp_path)
    before = h.status.read_text()
    h.tick(now=CREATED + FIRST_GRACE - 1)
    assert h.phase() == "escalated"
    assert h.sent() == []
    assert h.status.read_text() == before


def test_record_after_the_first_grace_gets_the_recovery_send_once(firstmate, tmp_path):
    h = Home(firstmate, tmp_path)
    h.tick(now=CREATED + FIRST_GRACE)
    h.tick(now=CREATED + FIRST_GRACE + 60)
    [message] = h.sent()
    assert f"corr={h.corr}" in message
    assert h.phase() == "recovery_sent"
    assert h.get("delivered_epoch") != "", "a confirmed repost proves delivery"
    assert h.lines("resolved") == []


def test_dead_endpoint_gets_no_recovery_send(firstmate, tmp_path):
    h = Home(firstmate, tmp_path)
    h.tick(now=CREATED + FIRST_GRACE + 60, observation="unknown")
    assert h.sent() == []
    assert h.phase() == "escalated"


def test_record_after_the_second_grace_closes_with_a_resolved_line(firstmate, tmp_path):
    h = Home(firstmate, tmp_path)
    h.tick(now=CREATED + SECOND_GRACE, observation="unknown")
    h.tick(now=CREATED + SECOND_GRACE + 60, observation="unknown")
    assert h.phase() == "resolved"
    [line] = h.lines("resolved")
    assert line.startswith(f"resolved [key=pending-reply-{h.corr}] [at=")
    assert "via=delivery-unknown-expired" in line
    assert h.sent() == []


def test_delivery_marker_blocks_the_close(firstmate, tmp_path):
    h = Home(firstmate, tmp_path)
    marker = h.sh(f'fm_pending_reply_delivery_confirmation_path "$STATE_DIR" {h.corr}', CREATED)
    Path(marker).parent.mkdir(parents=True, exist_ok=True)
    Path(marker).write_text("attempted=1000\n")
    h.tick(now=CREATED + SECOND_GRACE, observation="unknown")
    assert h.lines("resolved") == []


def test_failed_recovery_send_is_not_repeated_and_the_record_still_closes(firstmate, tmp_path):
    h = Home(firstmate, tmp_path)
    for step in (0, 60, 120):
        h.tick(now=CREATED + FIRST_GRACE + step, send_ok=False)
    assert len(h.sent()) == 1
    assert h.phase() == "escalated"
    h.tick(now=CREATED + SECOND_GRACE, observation="unknown")
    assert h.phase() == "resolved"
    assert len(h.lines("resolved")) == 1
