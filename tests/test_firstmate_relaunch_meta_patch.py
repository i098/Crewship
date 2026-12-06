"""0017 keeps a mate's record when a relaunch fails and names the spawn lock owner.

Before the patch, a fresh `fm-spawn.sh <id> --secondmate` over an existing mate
published a provisional record over the prior one and, on any later failure,
removed the record: the mate had no `state/<id>.meta` and no watcher saw it.
`fm-control.sh relaunch` kept a copy of the record in
`state/<id>.control-relaunch.meta-prior` but never put it back. A spawn refused
by its per-task lock printed no holder.

Like the other layer tests these run only when `FIRSTMATE_TEST_SOURCE` names a
Firstmate checkout; the layer is applied to a throwaway clone of it.
"""

import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/firstmate-patch-layer.sh"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]

# A lifecycle-modelling tmux: `/exit` stops the agent, a launch line starts it.
TMUX = r"""#!/usr/bin/env bash
D=$FM_FAKE_DIR
case "${1:-}" in
  send-keys)
    shift
    literal=0
    while [ $# -gt 0 ]; do
      case "$1" in -t) shift 2 ;; -l) literal=1; shift ;; *) break ;; esac
    done
    payload=${1:-}
    if [ "$literal" = 1 ]; then
      printf '%s\n' "$payload" >> "$D/literal"
      case "$payload" in /exit|/quit) printf 'zsh' > "$D/command" ;; esac
    fi
    exit 0 ;;
  display-message)
    for a in "$@"; do
      case "$a" in
        *cursor_y*) printf '1\n'; exit 0 ;;
        *pane_current_command*) cat "$D/command"; printf '\n'; exit 0 ;;
        *pane_current_path*) cat "$D/cwd"; printf '\n'; exit 0 ;;
      esac
    done
    printf 'fakepane\n'; exit 0 ;;
  capture-pane) printf '╭────╮\n│    │\n╰────╯\n'; exit 0 ;;
  list-windows) cat "$D/windows"; exit 0 ;;
esac
exit 0
"""

# A launch owner whose spawn failed after it had replaced the record.
FAKE_SPAWN = """#!/usr/bin/env bash
rm -f "$FM_HOME/state/$1.meta"
exit 1
"""


def git(repo, *args):
    return subprocess.run(
        [*GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def firstmate(tmp_path):
    """Apply the complete layer to a clone of the supplied upstream checkout."""
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "source"
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = git(Path(source), "rev-parse", "HEAD")
    git(checkout, "checkout", "-q", "-B", "main", target)
    subprocess.run(
        ["bash", SCRIPT, "apply", checkout, target, ROOT / "blueprint/patches/firstmate"],
        check=True, capture_output=True,
    )
    return checkout


def env_for(case):
    """A clean Firstmate environment: nothing of the caller's home leaks in."""
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FM_", "HERDR_"))}
    env.update(
        PATH=f"{case / 'fakebin'}:{os.environ['PATH']}", FM_HOME=str(case / "home"),
        FM_FAKE_DIR=str(case / "fake"), HOME=str(case / "user-home"), FM_SPAWN_NO_GUARD="1",
        FM_CONTROL_POLL="0.01", FM_CONTROL_EXIT_WAIT="0.05", FM_CONTROL_LAUNCH_WAIT="0.05",
    )
    return env


@pytest.fixture
def case(tmp_path):
    """A home with one live ship task `t1`, a fake tmux, and its recorded meta."""
    home, fake, fakebin = tmp_path / "home", tmp_path / "fake", tmp_path / "fakebin"
    proj, wt = tmp_path / "proj", tmp_path / "wt"
    for d in (home / "state", home / "data" / "t1", fake, fakebin, tmp_path / "user-home"):
        d.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(proj)], check=True)
    (proj / "README.md").write_text("# proj\n")
    git(proj, "add", "README.md")
    git(proj, "commit", "-q", "-m", "initial")
    git(proj, "worktree", "add", "-q", "-b", "task-t1", str(wt))
    (home / "data/t1/brief.md").write_text("# Task\nExercise relaunch.\n")
    meta = home / "state/t1.meta"
    meta.write_text(
        f"window=fmses:fm-t1\nendpoint_task_id=t1\nworktree={wt}\nproject={proj}\n"
        "harness=claude\nkind=ship\nmode=no-mistakes\nyolo=off\ntasktmp=/tmp/fm-t1\n"
        "model=default\neffort=default\n"
    )
    (fake / "literal").write_text("")
    (fake / "command").write_text("claude")
    (fake / "windows").write_text("fm-t1\n")
    (fake / "cwd").write_text(str(wt))
    (fakebin / "tmux").write_text(TMUX)
    (fakebin / "tmux").chmod(0o755)
    return tmp_path


def relaunch(firstmate, case):
    return subprocess.run(
        [firstmate / "bin/fm-control.sh", "t1", "relaunch", "--note", "carry on"],
        env=env_for(case), capture_output=True, text=True, timeout=120,
    )


def test_a_failed_relaunch_keeps_the_prior_meta(firstmate, case):
    spawn = firstmate / "bin/fm-spawn.sh"
    spawn.write_text(FAKE_SPAWN)
    spawn.chmod(0o755)
    meta = case / "home/state/t1.meta"
    before = meta.read_text()
    result = relaunch(firstmate, case)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "could not be launched" in result.stdout + result.stderr
    assert meta.read_text() == before, result.stdout + result.stderr


def test_a_relaunch_refused_by_the_spawn_lock_keeps_the_prior_meta(firstmate, case):
    """The lock holder is a spawn of the same task whose failure removes the record.

    The relaunch refuses either in the preflight of patch 0015 (before the old agent stops) or,
    without it, in the spawn of patch 0017; the prior meta stays in both cases.
    """
    state = case / "home/state"
    before = (state / "t1.meta").read_text()
    holder = subprocess.Popen(
        ["bash", "-c", (
            f". {firstmate}/bin/fm-wake-lib.sh; fm_lock_try_acquire {state}/.spawn-t1.lock && echo ready && "
            f"while [ ! -e {state}/t1.control-relaunch.meta-prior ]; do sleep 0.05; done; "
            f"rm -f {state}/t1.meta; sleep 60"
        )],
        stdout=subprocess.PIPE, text=True, start_new_session=True,
    )
    try:
        assert holder.stdout.readline().strip() == "ready"
        result = relaunch(firstmate, case)
    finally:
        os.killpg(holder.pid, signal.SIGKILL)
        holder.wait()
    output = result.stdout + result.stderr
    assert result.returncode == 1, output
    assert (
        f"another spawn holds task t1's spawn lock (pid {holder.pid})" in output
        or f"lock is held by pid {holder.pid}" in output
    ), output
    assert (state / "t1.meta").read_text() == before, output


@pytest.fixture
def lock_holder(firstmate, case):
    """A live process that holds mate-a's spawn lock, taken with the real lock library."""
    lock = case / "home/state/.spawn-mate-a.lock"
    holder = subprocess.Popen(
        ["bash", "-c", f". {firstmate}/bin/fm-wake-lib.sh; fm_lock_try_acquire {lock} && echo ready && sleep 60"],
        stdout=subprocess.PIPE, text=True, start_new_session=True,
    )
    assert holder.stdout.readline().strip() == "ready"
    yield holder
    os.killpg(holder.pid, signal.SIGKILL)
    holder.wait()


def test_a_spawn_refused_by_its_lock_names_the_holder_in_one_line(firstmate, case, lock_holder):
    time.sleep(1.1)
    result = subprocess.run(
        [firstmate / "bin/fm-spawn.sh", "mate-a", "--secondmate"],
        env=env_for(case), capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 1
    lines = [ln for ln in result.stderr.splitlines() if ln.startswith("error:")]
    assert len(lines) == 1, result.stderr
    assert "mate-a" in lines[0]
    assert f"pid {lock_holder.pid}" in lines[0]
    assert re.search(r"\b[1-9]\d*s old", lines[0]), lines[0]


def test_a_failed_fresh_spawn_over_an_existing_record_puts_that_record_back(firstmate, case):
    """The fresh-spawn rollback removed the record; it now restores the one it replaced."""
    src = (firstmate / "bin/fm-spawn.sh").read_text()
    rollback = re.search(r"^spawn_fresh_commit_rollback\(\) \{\n.*?^\}\n", src, re.S | re.M).group(0)
    meta = case / "home/state/t1.meta"
    before = meta.read_text()
    prior = case / "home/state/.t1.meta.prior"
    shutil.copy2(meta, prior)
    meta.write_text(before + "spawn_gen=provisional\n")
    script = (
        f"set -u; STATE={case}/home/state; ID=t1; FM_ROOT={firstmate}\n"
        f". {firstmate}/bin/fm-backlog-transition-lib.sh\n"
        f"SPAWN_FRESH_COMMIT_PENDING=1; SPAWN_PRIOR_META={prior}\n{rollback}\n"
        "spawn_fresh_commit_rollback\n"
    )
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env_for(case))
    assert result.returncode == 0, result.stderr
    assert meta.read_text() == before
