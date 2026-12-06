"""A board close must keep working when the worker record of its decision is gone.

This is the test file for the 0009-decision-queue-board-close.patch change: a
close must resolve the first mate's open-decisions ledger even when the worker
record (state/<origin>.meta) is gone, keep sending through fm-send for a live
worker, and return 1 with the reason on stderr when that send fails.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/firstmate-patch-layer.sh"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]


def git(repo, *args):
    return subprocess.run(
        [*GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def decision_queue_close_firstmate(tmp_path):
    """Apply the decision queue and its board-close patch to upstream Firstmate."""
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "source"
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = git(Path(source), "rev-parse", "HEAD")
    git(checkout, "checkout", "-q", "-B", "main", target)
    patches = tmp_path / "patches"
    patches.mkdir()
    for patch in ("0006-*.patch", "0009-*.patch"):
        shutil.copy(next((ROOT / "blueprint/patches/firstmate").glob(patch)), patches)
    subprocess.run(["bash", SCRIPT, "apply", checkout, target, patches], check=True, capture_output=True)
    return checkout


def make_home(tmp_path, name):
    home = tmp_path / name
    (home / "state").mkdir(parents=True)
    (home / "config").mkdir()
    (home / "data").mkdir()
    (home / "stubs").mkdir()
    (home / "bin").mkdir()
    (home / "stubs/say").write_text(
        "#!/usr/bin/env bash\n"
        '[ "$1" = -- ] && shift\n'
        'printf \'%s\\n\' "$*" >> "$FM_HOME/texts.log"\n'
    )
    (home / "stubs/brief").write_text(
        "#!/usr/bin/env bash\n"
        'mkdir -p "${FM_DATA_OVERRIDE:-$FM_HOME/data}/$1"\n'
        "printf '# Task\\n{TASK}\\n{FIRSTMATE_SPEC}\\n' "
        '> "${FM_DATA_OVERRIDE:-$FM_HOME/data}/$1/brief.md"\n'
    )
    (home / "stubs/spawn").write_text(
        "#!/usr/bin/env bash\n"
        'printf \'%s\\n\' "$1" >> "$FM_HOME/spawned.log"\n'
        ': > "$FM_HOME/state/$1.meta"\n'
    )
    for stub in ("say", "brief", "spawn"):
        (home / "stubs" / stub).chmod(0o755)
    return home


def add_worker(home, origin="w", key="k1"):
    (home / "state" / f"{origin}.meta").write_text("kind=crewmate\n")
    (home / "state" / f"{origin}.status").write_text(
        f"needs-decision [at=1] [key={key}]: q\n"
    )


def send_stub(home, *, fail=False):
    path = home / "bin/fm-send.sh"
    if fail:
        path.write_text(
            "#!/usr/bin/env bash\n"
            'echo "fm-send: cannot reach worker $1" >&2\n'
            "exit 1\n"
        )
    else:
        path.write_text(
            "#!/usr/bin/env bash\n"
            "target=$1; shift\n"
            '[ "${1:-}" = --resolve-key ] || exit 2\n'
            "shift\n"
            "key=$1; shift\n"
            'printf \'%s\\t%s\\t%s\\n\' "$target" "$key" "$*" '
            '>> "$FM_HOME/resolve-calls.log"\n'
            'printf \'resolved [key=%s]: %s\\n\' "$key" "$*" '
            '>> "$FM_HOME/state/$target.status"\n'
        )
    path.chmod(0o755)
    return path


def dq(checkout, home, *args, send=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("FM_")}
    env.update(
        {
            "FM_HOME": str(home),
            "FM_STATE_OVERRIDE": str(home / "state"),
            "FM_DATA_OVERRIDE": str(home / "data"),
            "FM_DQ_IMESSAGE": str(home / "stubs/say"),
            "FM_DQ_BRIEF": str(home / "stubs/brief"),
            "FM_DQ_SPAWN": str(home / "stubs/spawn"),
            "FM_DQ_SEND": str(send or home / "bin/fm-send.sh"),
            "FM_DQ_REPLY_LOG": str(home / "routing.jsonl"),
        }
    )
    return subprocess.run(
        ["bash", str(checkout / "bin/fm-decision-queue.sh"), *args],
        env=env, capture_output=True, text=True,
    )


def open_decisions(checkout, home, origin):
    env = {
        "FM_HOME": str(home),
        "STATE": str(home / "state"),
        "FM_STATE_OVERRIDE": str(home / "state"),
    }
    result = subprocess.run(
        ["bash", "-c", '. "$1/bin/fm-classify-lib.sh"; status_own_open_decisions "$2/state/$3.status"',
         "_", str(checkout), str(home), origin],
        env=env, capture_output=True, text=True,
    )
    return result.stdout.splitlines()


def open_keys(checkout, home, origin):
    return [line.split("\t", 1)[0] for line in open_decisions(checkout, home, origin)]


def enqueue_and_close(checkout, home, reason="dismissed", send=None):
    assert dq(checkout, home, "enqueue", "w", "k1", "needs-decision", "q", send=send).returncode == 0
    return dq(checkout, home, "close", "w+k1", reason, send=send)


def test_close_without_a_live_worker_resolves_the_ledger(decision_queue_close_firstmate, tmp_path):
    """A close with no live worker record writes the resolution to the ledger and returns 0."""
    checkout = decision_queue_close_firstmate
    home = make_home(tmp_path, "gone")
    add_worker(home)
    (home / "state/w.meta").unlink()
    send = send_stub(home, fail=True)

    result = enqueue_and_close(checkout, home, send=send)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "w+k1" in dq(checkout, home, "list", "closed").stdout
    assert not (home / "resolve-calls.log").exists(), "fm-send must not be called"
    assert "k1" not in open_keys(checkout, home, "w"), "the ledger keeps the key"


def test_close_with_a_live_worker_sends_through_fm_send(decision_queue_close_firstmate, tmp_path):
    """A live worker keeps the path of today: the close resolves through fm-send."""
    checkout = decision_queue_close_firstmate
    home = make_home(tmp_path, "live")
    add_worker(home)
    send = send_stub(home)

    result = enqueue_and_close(checkout, home, send=send)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "w+k1" in dq(checkout, home, "list", "closed").stdout
    assert "w\tk1\tDismissed: dismissed" in (home / "resolve-calls.log").read_text()
    assert "k1" not in open_keys(checkout, home, "w"), "the ledger keeps the key"


def test_close_when_the_send_fails_returns_1_and_keeps_the_record_open(
    decision_queue_close_firstmate, tmp_path,
):
    """A send failure still returns 1 with the reason on stderr and leaves the record open."""
    checkout = decision_queue_close_firstmate
    home = make_home(tmp_path, "sendfail")
    add_worker(home)
    send = send_stub(home, fail=True)

    result = enqueue_and_close(checkout, home, send=send)

    assert result.returncode == 1
    assert "cannot reach worker" in result.stderr
    assert dq(checkout, home, "list", "closed").stdout.strip() == ""
    assert "k1" in open_keys(checkout, home, "w")
