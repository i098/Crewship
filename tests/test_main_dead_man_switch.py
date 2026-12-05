"""blueprint/maintenance/fm-main-dead-man-switch decision logic, with curl stubbed and a test clock."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "blueprint/maintenance/fm-main-dead-man-switch"
NOW = 1_800_000_000
MIN = 60
APPROVED = (
    "Test of the new alert for a silent main session. The alert path works. No reply is needed."
)

# The stub bridge records the arguments and the body of each call; FAIL_FIRST makes the first N calls fail.
CURL = """\
#!/bin/sh
n=$(wc -l < "$CALLS")
echo "$*" >> "$CALLS"
{ cat; echo; } >> "$BODIES"
[ "$n" -lt "${FAIL_FIRST:-0}" ] && exit 22
exit 0
"""
IMESSAGE = """\
#!/bin/sh
echo "$*" >> "$IMESSAGE_CALLS"
"""


@pytest.fixture
def host(tmp_path):
    home = tmp_path / "firstmate"
    (home / "state").mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("curl", CURL), ("fm-imessage", IMESSAGE)):
        (bin_dir / name).write_text(body)
        (bin_dir / name).chmod(0o755)
    calls, bodies, imessage_calls = (
        tmp_path / "calls",
        tmp_path / "bodies",
        tmp_path / "imessage_calls",
    )
    for path in (calls, bodies, imessage_calls):
        path.touch()
    state = tmp_path / "own-state"

    class Host:
        mode = "dry"
        minute = -1

        def queue(self, *rows):
            """rows: (epoch, sequence); the queue file is the main home's, so tests write it before a run."""
            (home / "state/.wake-queue").write_text(
                "".join(f"{epoch}\t{seq}\tsignal\tk{seq}\tsignal: x\n" for epoch, seq in rows)
            )

        def lock(self, pid):
            (home / "state/.lock").write_text(f"{pid}\n")

        def beat(self, age):
            path = home / "state/.last-watcher-beat"
            path.touch()
            os.utime(path, (NOW - age,) * 2)

        def started(self, ago):
            state.mkdir(exist_ok=True)
            (state / "dry-run-start").write_text(str(NOW - ago))

        def run(self, at=0, *args, **env):
            """One timer run `at` seconds after NOW."""
            return subprocess.run(
                [str(SCRIPT), *args],
                capture_output=True,
                text=True,
                env={
                    **os.environ,
                    "PATH": f"{bin_dir}:{os.environ['PATH']}",
                    "FM_HOME": str(home),
                    "STATE_DIR": str(state),
                    "MODE": self.mode,
                    "DEAD_MAN_NOW": str(NOW + at),
                    "CALLS": str(calls),
                    "BODIES": str(bodies),
                    "IMESSAGE_CALLS": str(imessage_calls),
                    **env,
                },
            )

        def through(self, minute, **env):
            """Timer runs at most 5 minutes apart, ending at `minute` (a gap over 10 minutes restarts the wait)."""
            while self.minute < minute:
                self.minute = min(self.minute + 5, minute)
                self.run(self.minute * MIN, **env)

        @property
        def log(self):
            path = state / "dead-man.log"
            return path.read_text().splitlines() if path.exists() else []

        def events(self, word):
            return [line for line in self.log if f" {word} " in f"{line} "]

        @property
        def sends(self):
            return calls.read_text().splitlines()

        @property
        def bodies(self):
            return [b for b in bodies.read_text().split("\n") if b]

        @property
        def imessage(self):
            return imessage_calls.read_text()

        @property
        def home_files(self):
            return sorted((p.name, p.stat().st_mtime_ns) for p in (home / "state").iterdir())

    return Host()


def test_wake_wait_starts_at_its_limits_and_dry_mode_sends_nothing(host):
    host.queue((NOW, 100))
    host.through(14)
    assert host.events("would-warn") == [] and host.events("would-alert") == []
    host.through(15)
    assert len(host.events("would-warn")) == 1
    host.through(29)
    assert host.events("would-alert") == []
    host.through(30)
    assert len(host.events("would-alert")) == 1
    assert "cause=wake-wait minutes=30 wakes=1" in host.events("would-alert")[0]
    assert host.sends == []


def test_a_wake_that_waited_before_the_first_run_counts_from_its_own_time(host):
    host.queue((NOW - 40 * MIN, 100))
    host.run()
    assert "minutes=40" in host.events("would-alert")[0]


def test_a_gap_in_the_script_own_runs_does_not_count_as_a_stall(host):
    host.queue((NOW, 100))
    host.run()
    host.run(2 * 3600)  # the timer was down; the wake is not known to have waited that long
    assert host.events("would-warn") == [] and host.events("would-alert") == []


def test_watcher_silent_needs_a_live_lock_process_and_a_beat_older_than_its_limit(host):
    host.lock(os.getpid())
    host.beat(9 * MIN)
    host.run()
    assert host.events("would-alert") == []
    host.beat(11 * MIN)
    host.run()
    assert "cause=watcher-silent minutes=11 wakes=0" in host.events("would-alert")[0]
    dead = subprocess.Popen(["true"])
    dead.wait()
    host.lock(dead.pid)
    host.run(60)
    assert len(host.events("recovered")) == 1


def test_one_alarm_for_each_incident_and_a_failed_send_is_retried(host):
    host.mode = "live"
    host.started(25 * 3600)
    host.queue((NOW, 100), (NOW + 1, 101))
    host.through(130, FAIL_FIRST="1")
    assert len(host.sends) == 2  # the first send failed, the retry went out, nothing after
    assert len(host.events("send-failed")) == 1 and len(host.events("alert")) == 1
    host.queue((NOW + 2 * 3600, 101))  # the head moved
    before = host.home_files
    host.through(131, FAIL_FIRST="1")
    assert len(host.events("recovered")) == 1
    host.through(250, FAIL_FIRST="1")
    assert len(host.sends) == 3  # one more alarm for the second incident
    assert host.home_files == before  # nothing written in the main home


def test_a_failing_bridge_gets_three_tries_per_incident(host):
    host.mode = "live"
    host.started(25 * 3600)
    host.queue((NOW - 40 * MIN, 100))
    host.through(30, FAIL_FIRST="99")
    assert len(host.sends) == 3


def test_alarm_text_has_the_cause_and_both_counts_and_no_path(host):
    host.mode = "live"
    host.started(25 * 3600)
    host.queue(*((NOW - 34 * MIN, 100 + i) for i in range(7)))
    host.lock(os.getpid())
    host.beat(0)
    host.run()
    assert host.bodies == [
        "Firstmate alert: the main session is stuck. Cause: a wake waited 34 minutes. 7 wakes wait."
    ]
    host.beat(12 * MIN)
    host.run(60)
    watcher = host.bodies[1]
    assert (
        watcher
        == "Firstmate alert: the main session is stuck. Cause: the watcher was silent for 13 minutes. 7 wakes wait."
    )
    for text in host.bodies:
        assert "/" not in text and os.uname().nodename not in text


def test_live_mode_is_held_for_the_dry_run_and_then_sends(host):
    host.mode = "live"
    host.queue((NOW - 40 * MIN, 100))
    host.started(23 * 3600)
    host.run()
    assert host.sends == []
    assert "live-held-until=" in host.events("would-alert")[0]
    host.started(25 * 3600)
    host.queue((NOW - 40 * MIN, 101))  # a new incident after the dry run
    host.run(60)
    host.through(40)
    assert len(host.sends) == 1


def test_the_alarm_goes_straight_to_the_bridge_with_no_desk_and_no_model(host):
    host.mode = "live"
    host.started(25 * 3600)
    host.queue((NOW - 40 * MIN, 100))
    host.run()
    [call] = host.sends
    assert call.endswith("http://127.0.0.1:8765/send")
    assert "X-Firstmate: 1" in call and "X-Fm-Sender: main-dead-man" in call
    assert host.imessage == ""
    code = [line for line in SCRIPT.read_text().splitlines() if not line.lstrip().startswith("#")]
    assert not any("fm-imessage" in line or "/outcome" in line for line in code)


def test_the_test_command_sends_only_the_approved_text_once_even_in_dry_mode(host):
    host.queue((NOW - 40 * MIN, 100))
    assert host.run(0, "test-text").returncode == 0
    assert host.bodies == [APPROVED]
    assert host.run(60, "test-text").returncode == 1
    assert host.bodies == [APPROVED] and len(host.sends) == 1
    host.run(120)  # a normal dry run adds no send
    assert len(host.sends) == 1


def test_a_refused_test_text_is_logged_and_can_be_tried_again(host):
    assert host.run(0, "test-text", FAIL_FIRST="1").returncode == 1
    assert host.events("test-text") and "refused" in host.log[-1]
    assert host.run(60, "test-text").returncode == 0
    assert host.bodies == [APPROVED, APPROVED]
