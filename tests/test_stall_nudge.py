"""blueprint/maintenance/fm-main-stall-nudge decision logic, with herdr and the send helper stubbed."""

import json
import os
import random
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "blueprint/maintenance/fm-main-stall-nudge"

# The real helper exits 0 and prints its verdict; the stub prints $SEND_OUT.
BACKEND = """\
fm_backend_send_text_submit() { echo "$@" >> "$CALLS"; printf '%s' "${SEND_OUT-empty}"; return "${SEND_RC-0}"; }
"""
HERDR = """\
#!/bin/sh
echo "$@" >> "$CALLS"
cat "$PANES"
"""


def panes(*rows):
    return json.dumps(
        {
            "result": {
                "panes": [
                    {"pane_id": pid, "foreground_cwd": cwd, **({"agent": "omp"} if agent else {})}
                    for pid, cwd, agent in rows
                ]
            }
        }
    )


@pytest.fixture
def host(tmp_path):
    home = tmp_path / "firstmate"
    (home / "bin").mkdir(parents=True)
    (home / "state/inbox").mkdir(parents=True)
    (home / "bin/fm-backend.sh").write_text(BACKEND)
    herdr = tmp_path / "herdr"
    herdr.write_text(HERDR)
    herdr.chmod(0o755)
    calls = tmp_path / "calls"
    pane_file = tmp_path / "panes.json"
    lavish = tmp_path / "lavish.json"
    pane_file.write_text(panes(("w2:pZ", str(home), True)))

    class Host:
        def note(self, age):
            path = home / "state/inbox/a.note"
            path.write_text("hi")
            os.utime(path, (time.time() - age,) * 2)

        def wake(self, age):
            (home / "state/.wake-queue").write_text(f"{int(time.time() - age)}\tw\n")

        def stamp(self, age):
            (home / "state/.stall-nudge-last").write_text(str(int(time.time() - age)))

        def board(self, role="user", age=400, session="b1", status="open"):
            at = datetime.fromtimestamp(time.time() - age, timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            sessions = json.loads(lavish.read_text())["sessions"] if lavish.exists() else {}
            sessions[session] = {
                "status": status,
                "chat": [{"role": "agent", "at": at}, {"role": role, "at": at}],
            }
            lavish.write_text(json.dumps({"sessions": sessions}))

        @property
        def latch(self):
            path = home / "state/.stall-nudge-boards"
            return path.read_text().split() if path.exists() else []

        def panes(self, *rows):
            pane_file.write_text(panes(*rows))

        @property
        def stamp_file(self):
            return home / "state/.stall-nudge-last"

        @property
        def sends(self):
            lines = calls.read_text().splitlines() if calls.exists() else []
            return [ln for ln in lines if ln.startswith("herdr ")]

        def run(self, **env):
            return subprocess.run(
                [str(SCRIPT)],
                capture_output=True,
                text=True,
                check=False,
                env={
                    **os.environ,
                    "FM_HOME": str(home),
                    "HERDR_BIN_PATH": str(herdr),
                    "CALLS": str(calls),
                    "PANES": str(pane_file),
                    "LAVISH_STATE": str(lavish),
                    **env,
                },
            )

    Host.home = home
    return Host()


def test_nothing_waiting_sends_nothing(host):
    assert host.run().returncode == 0
    assert host.sends == []


@pytest.mark.parametrize(
    ("kind", "age", "sent"),
    [
        ("note", 40, False),
        ("note", 50, True),
        ("wake", 590, False),
        ("wake", 610, True),
    ],
)
def test_thresholds(host, kind, age, sent):
    getattr(host, kind)(age)
    assert host.run().returncode == 0
    assert bool(host.sends) is sent


def test_threshold_variables_override_defaults(host):
    host.note(20)
    assert host.run().returncode == 0 and host.sends == []
    assert host.run(NOTE_MAX="10").returncode == 0 and len(host.sends) == 1


def test_sends_to_discovered_pane_with_session_prefix(host):
    host.note(400)
    result = host.run()
    assert result.returncode == 0
    assert "nudged default:w2:pZ: an operator note waits" in result.stdout
    assert host.sends[0].startswith("herdr default:w2:pZ stall watchdog: an operator note waits")


def test_rate_limit(host):
    host.note(400)
    host.stamp(110)
    assert host.run().returncode == 0 and host.sends == []
    host.stamp(130)
    assert host.run().returncode == 0 and len(host.sends) == 1
    assert int(host.stamp_file.read_text()) > time.time() - 5


def test_discovery_needs_an_agent_in_the_firstmate_home(host):
    host.note(400)
    host.panes(
        ("w1:p1", str(host.home), False),
        ("w3:p2", "/elsewhere", True),
        ("w4:p9", str(host.home), True),
    )
    assert host.run().returncode == 0
    assert host.sends[0].startswith("herdr default:w4:p9 ")


def test_no_main_pane_logs_and_stops(host):
    host.note(400)
    host.panes(("w3:p2", "/elsewhere", True))
    result = host.run()
    assert result.returncode == 1
    assert "no main pane" in result.stderr
    assert host.sends == [] and not host.stamp_file.exists()


def test_pane_override_skips_discovery(host):
    host.note(400)
    host.panes()
    assert host.run(MAIN_PANE="w9:p1", HERDR_SESSION="alt").returncode == 0
    assert host.sends[0].startswith("herdr alt:w9:p1 ")


@pytest.mark.parametrize(
    ("env", "code", "log", "stream"),
    [
        ({}, 0, "nudged default:w2:pZ", "stdout"),
        ({"SEND_OUT": "send-failed"}, 1, "nudge FAILED for default:w2:pZ", "stderr"),
        ({"SEND_OUT": "unknown"}, 0, "nudge uncertain for default:w2:pZ", "stdout"),
        ({"SEND_OUT": "pending"}, 0, "nudge uncertain for default:w2:pZ", "stdout"),
        ({"SEND_RC": "3"}, 1, "nudge FAILED for default:w2:pZ", "stderr"),
        ({"SEND_OUT": ""}, 1, "nudge FAILED for default:w2:pZ", "stderr"),
    ],
    ids=["empty", "send-failed", "unknown", "pending", "nonzero-rc", "no-output"],
)
def test_send_verdict(host, env, code, log, stream):
    host.note(400)
    result = host.run(**env)
    assert result.returncode == code
    assert log in getattr(result, stream)
    assert len(host.sends) == 1
    assert int(host.stamp_file.read_text()) > time.time() - 5


@pytest.mark.parametrize(
    "env", [{"SEND_OUT": "send-failed"}, {"SEND_RC": "3"}, {"SEND_OUT": "unknown"}]
)
def test_no_second_nudge_inside_gap_after_failed_or_uncertain_send(host, env):
    host.note(400)
    host.run(**env)
    assert host.run().returncode == 0
    assert len(host.sends) == 1


@pytest.mark.parametrize(
    ("age", "sent"), [(250, False), (310, True), (86000, True), (86500, False)]
)
def test_board_answer_age_window(host, age, sent):
    host.board(age=age)
    assert host.run().returncode == 0
    assert bool(host.sends) is sent


def test_board_answer_from_the_agent_is_not_waiting(host):
    host.board(role="agent")
    assert host.run().returncode == 0 and host.sends == []


def test_board_threshold_variable(host):
    host.board(age=60)
    assert host.run().returncode == 0 and host.sends == []
    assert host.run(BOARD_MAX="30").returncode == 0 and len(host.sends) == 1


def test_board_answer_nudges_once_per_answer(host):
    host.board()
    result = host.run()
    assert "an answer on Lavish board b1 has no reply" in result.stdout
    assert len(host.latch) == 1
    host.stamp(400)
    assert host.run().returncode == 0 and len(host.sends) == 1
    host.board(age=350)  # a new answer on the same board has a new timestamp
    host.stamp(400)
    assert host.run().returncode == 0 and len(host.sends) == 2
    assert len(host.latch) == 2


def test_board_answer_inside_gap_stays_unlatched(host):
    host.board()
    host.stamp(100)
    assert host.run().returncode == 0 and host.sends == []
    assert host.latch == []
    host.stamp(400)
    assert host.run().returncode == 0 and len(host.sends) == 1


@pytest.mark.parametrize("env", [{"SEND_OUT": "send-failed"}, {"SEND_RC": "3"}, {"SEND_OUT": ""}])
def test_failed_send_leaves_board_unlatched(host, env):
    host.board()
    assert host.run(**env).returncode == 1
    assert host.latch == []
    host.stamp(400)
    assert host.run().returncode == 0 and len(host.sends) == 2
    assert len(host.latch) == 1


def test_uncertain_send_latches_board(host):
    host.board()
    assert host.run(SEND_OUT="unknown").returncode == 0
    assert len(host.latch) == 1


def test_board_answer_stays_unlatched_without_a_main_pane(host):
    host.board()
    host.panes()
    assert host.run().returncode == 1
    assert host.latch == []


def test_missing_lavish_state_is_not_an_error(host):
    assert host.run().returncode == 0 and host.sends == []


def test_note_nudge_leaves_board_unlatched(host):
    host.note(400)
    host.board()
    assert host.run().returncode == 0 and len(host.sends) == 1
    assert host.latch == []


def test_ended_board_is_not_nudged_but_open_board_is(host):
    host.board(status="ended")
    assert host.run().returncode == 0 and host.sends == []
    host.board(status="open", session="b2")
    assert host.run().returncode == 0 and len(host.sends) == 1
    assert "Lavish board" in host.sends[0]


def test_board_clause_only_for_board_reason(host):
    host.note(400)
    assert host.run().returncode == 0
    assert "Lavish" not in host.sends[0]


@pytest.mark.parametrize(
    "content",
    [
        "header\twake\n",
        "now\twake\n",
        "WAKE_MAX\twake\n",
        "-100\tw\n",
        "+100\tw\n",
        "12.5\tw\n",
        "\t1000\n",
        "\n",
        " 100\tw\n",
        "123abc\tw\n",
    ],
)
def test_non_numeric_wake_queue_line_is_ignored(host, content):
    (host.home / "state/.wake-queue").write_text(content)
    result = host.run()
    assert result.returncode == 0
    assert result.stderr == ""
    assert host.sends == []


@pytest.mark.parametrize("bad_line", ["header\twake\n", "now\twake\n"])
def test_non_numeric_wake_queue_line_does_not_block_valid_wake(host, bad_line):
    overdue = int(time.time() - 700)
    (host.home / "state/.wake-queue").write_text(f"{bad_line}{overdue}\tw\n")
    result = host.run()
    assert result.returncode == 0
    assert result.stderr == ""
    assert "nudged default:w2:pZ: a wake waits" in result.stdout
    assert len(host.sends) == 1


def test_non_numeric_wake_queue_line_does_not_block_note_or_board(host):
    (host.home / "state/.wake-queue").write_text("header\twake\n")
    host.note(50)
    note_result = host.run()
    assert note_result.returncode == 0
    assert "an operator note waits" in note_result.stdout
    assert len(host.sends) == 1

    (host.home / "state/inbox/a.note").unlink()
    host.stamp(400)
    host.board(age=400)
    board_result = host.run()
    assert board_result.returncode == 0
    assert "Lavish board" in board_result.stdout
    assert len(host.sends) == 2


@pytest.mark.parametrize("epoch", ["08", "09"])
def test_leading_zero_wake_epoch_is_parsed_as_decimal(host, epoch):
    (host.home / "state/.wake-queue").write_text(f"{epoch}\tw\n")
    result = host.run()
    assert result.returncode == 0
    assert result.stderr == ""
    assert "nudged default:w2:pZ: a wake waits" in result.stdout
    assert len(host.sends) == 1


def test_wake_queue_mixed_lines_select_smallest_numeric_epoch(host):
    rng = random.Random(1947)
    bad_fields = [
        "header",
        "now",
        "WAKE_MAX",
        "GAP",
        "last",
        "oldest_wake",
        "foo",
        "",
        "-5",
        "+5",
        "12.3",
        " 100",
        "100 ",
        "12x",
        "\t1",
    ]
    queue = host.home / "state/.wake-queue"
    for _ in range(100):
        host.stamp(400)
        now = int(time.time())
        rows = []
        valid = []
        for _ in range(rng.randint(1, 6)):
            kind = rng.choice(["bad", "fresh", "overdue", "leading_zero"])
            if kind == "bad":
                rows.append(f"{rng.choice(bad_fields)}\twake")
            elif kind == "fresh":
                epoch = now - rng.randint(10, 550)
                valid.append(epoch)
                rows.append(f"{epoch}\tw" if rng.random() < 0.5 else f"{epoch}\t1\tcheck\tk\tmsg")
            elif kind == "overdue":
                epoch = now - rng.randint(650, 50000)
                valid.append(epoch)
                rows.append(f"{epoch}\tw" if rng.random() < 0.5 else f"{epoch}\t2\tcheck\tk\tmsg")
            else:
                epoch_text = rng.choice(["08", "09"])
                valid.append(int(epoch_text))
                rows.append(f"{epoch_text}\tw")
        rng.shuffle(rows)
        queue.write_text("\n".join(rows) + "\n")
        before = len(host.sends)
        result = host.run()
        assert result.returncode == 0, rows
        assert result.stderr == "", rows
        expected_send = bool(valid) and (now - min(valid)) > 600
        assert (len(host.sends) > before) is expected_send, rows
        if expected_send:
            assert "a wake waits" in result.stdout, rows
