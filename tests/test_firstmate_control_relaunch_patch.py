"""Patch 0015 on the complete layer: fm-control relaunch keeps its launch output and refuses first.

Each case drives the real bin/fm-control.sh of the patched tree against a throwaway home,
a stub tmux whose pane the exit command empties, and a fake bin/fm-spawn.sh.
Without FIRSTMATE_TEST_SOURCE the tests skip.
"""

import os
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/firstmate-patch-layer.sh"

# The pane runs the harness named in `command`; /exit empties it. new-window and the
# composer reads are not needed: the fake spawn never creates an endpoint.
TMUX = """#!/usr/bin/env bash
D=$FM_FAKE_DIR
case "${1:-}" in
  send-keys)
    shift
    literal=0
    while [ $# -gt 0 ]; do
      case "$1" in -t) shift 2 ;; -l) literal=1; shift ;; *) break ;; esac
    done
    if [ "$literal" = 1 ]; then
      printf '%s\\n' "${1:-}" >> "$D/literal"
      case "${1:-}" in /exit|/quit) printf zsh > "$D/command" ;; esac
    fi
    exit 0 ;;
  display-message)
    for a in "$@"; do
      case "$a" in
        *cursor_y*) echo 1; exit 0 ;;
        *pane_current_command*) cat "$D/command"; echo; exit 0 ;;
        *pane_current_path*) cat "$D/cwd"; echo; exit 0 ;;
      esac
    done
    echo fakepane; exit 0 ;;
  capture-pane) printf '╭────╮\\n│    │\\n╰────╯\\n'; exit 0 ;;
  list-windows) cat "$D/windows"; exit 0 ;;
esac
exit 0
"""

# FM_FAKE_SPAWN=fail prints a reason on both streams and refuses; anything else
# "launches": the pane runs claude again.
SPAWN = """#!/usr/bin/env bash
D=$FM_FAKE_DIR
echo "$*" >> "$D/spawns"
echo "spawn stdout line"
if [ "${FM_FAKE_SPAWN:-}" = fail ]; then
  echo "error: fake launch refused: no quota" >&2
  exit 1
fi
printf claude > "$D/command"
"""


def sh(*cmd, cwd=None, env=None):
    return subprocess.run(list(cmd), cwd=cwd, env=env, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path_factory.mktemp("tree") / "source"
    # A clone, not an export: the layer applies three-way and needs upstream's history.
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = sh("git", "-C", source, "rev-parse", "HEAD")
    sh("git", "-C", str(checkout), "checkout", "-q", "-B", "main", target)
    subprocess.run(
        ["bash", SCRIPT, "apply", checkout, target, ROOT / "blueprint/patches/firstmate"],
        check=True, capture_output=True,
    )
    (checkout / "bin/fm-spawn.sh").write_text(SPAWN)
    return checkout


@pytest.fixture
def case(tree, tmp_path):
    """A live claude ship task t1 in a throwaway home."""
    home, fake, wt = tmp_path / "home", tmp_path / "fake", tmp_path / "wt"
    for d in (home / "state", home / "data/t1", fake, tmp_path / "fakebin", tmp_path / "user-home"):
        d.mkdir(parents=True)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    sh(*git, "init", "-q", "-b", "main", str(wt))
    sh(*git, "-C", str(wt), "commit", "-q", "--allow-empty", "-m", "init")
    (home / "data/t1/brief.md").write_text("# Task\n## Captain's intent\nKeep the task.\n")
    (home / "state/t1.meta").write_text(
        f"window=fmses:fm-t1\nendpoint_task_id=t1\nworktree={wt}\nproject={wt}\nharness=claude\n"
        "kind=ship\nmode=no-mistakes\nyolo=off\ntasktmp=/tmp/fm-t1\nmodel=default\neffort=default\n"
    )
    (fake / "command").write_text("claude")
    (fake / "windows").write_text("fm-t1\n")
    (fake / "session-name").write_text("fmses")
    (fake / "cwd").write_text(str(wt))
    (fake / "literal").touch()
    (tmp_path / "fakebin/tmux").write_text(TMUX)
    (tmp_path / "fakebin/tmux").chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FM_", "HERDR_"))}
    env.update(
        PATH=f"{tmp_path / 'fakebin'}:{env['PATH']}", FM_HOME=str(home), FM_FAKE_DIR=str(fake),
        HOME=str(tmp_path / "user-home"), FM_SPAWN_NO_GUARD="1", FM_CONTROL_POLL="0.05",
        FM_CONTROL_EXIT_WAIT="1", FM_CONTROL_LAUNCH_WAIT="1", FM_CONTROL_SPAWN_WAIT="1",
    )

    class Case:
        state = home / "state"
        agent = fake / "command"

        def control(self, *args, **extra):
            return subprocess.run(
                ["bash", tree / "bin/fm-control.sh", "t1", "relaunch", "--note", "it died", *args],
                env={**env, **extra}, capture_output=True, text=True, timeout=120,
            )

        def exits(self):
            return (fake / "literal").read_text().count("/exit")

        def spawns(self):
            path = fake / "spawns"
            return len(path.read_text().splitlines()) if path.exists() else 0

        def hold(self, lock, seconds):
            """A live process that owns state/<lock> for <seconds>."""
            proc = subprocess.Popen(
                ["bash", "-c", f'. "$1/bin/fm-wake-lib.sh"; fm_lock_try_acquire "$2" && echo held; sleep {seconds}; fm_lock_release "$2"',
                 "_", str(tree), str(home / "state" / lock)],
                env=env, stdout=subprocess.PIPE, text=True,
            )
            assert proc.stdout.readline().strip() == "held"
            return proc

    return Case()


def make_secondmate(case):
    """Turn the ship task into a second mate of a home that pins a verified harness, as a real one does."""
    meta = case.state / "t1.meta"
    meta.write_text(meta.read_text().replace("kind=ship", "kind=secondmate"))
    (case.state.parent / "config").mkdir()
    (case.state.parent / "config/secondmate-harness").write_text("claude\n")


def test_a_failed_launch_leaves_its_output_and_its_reason(case):
    result = case.control(FM_FAKE_SPAWN="fail")
    assert result.returncode != 0
    log = (case.state / "t1.relaunch.log").read_text()
    assert "spawn stdout line" in log and "error: fake launch refused: no quota" in log
    assert "fake launch refused: no quota" in result.stderr
    status = (case.state / "t1.status").read_text()
    assert status.startswith("blocked [at=") and "fake launch refused: no quota" in status
    journal = (case.state / "t1.control-relaunch").read_text()
    assert "phase=failed:launching" in journal
    assert "launch_error=the replacement agent for t1 could not be launched on claude: error: fake launch refused: no quota" in journal
    assert f"launch_log={case.state / 't1.relaunch.log'}" in journal
    assert case.exits() == 1 and case.spawns() == 1


def test_a_known_refusal_keeps_the_old_agent(case):
    # commandcode is not installed on a test host; fm-spawn would refuse it only after the stop.
    result = case.control("--harness", "commandcode")
    assert result.returncode != 0
    assert "commandcode executable not found on PATH" in result.stderr
    assert case.agent.read_text() == "claude"
    assert case.exits() == 0 and case.spawns() == 0
    assert not (case.state / "t1.control-relaunch").exists()


def test_a_held_spawn_keeps_the_old_agent(case):
    holder = case.hold(".spawn-t1.lock", 30)
    try:
        result = case.control()
    finally:
        holder.kill()
    assert result.returncode != 0
    assert "another spawn holds task t1's spawn lock" in result.stderr
    assert "the old agent was not stopped" in result.stderr
    assert case.agent.read_text() == "claude"
    assert case.exits() == 0 and case.spawns() == 0


def test_a_held_liveness_lock_keeps_a_secondmate_agent(case):
    make_secondmate(case)
    holder = case.hold(".secondmate-liveness-t1.lock", 30)
    try:
        result = case.control()
    finally:
        holder.kill()
    assert result.returncode != 0
    assert "holds its liveness lock" in result.stderr
    assert case.agent.read_text() == "claude"
    assert case.exits() == 0 and case.spawns() == 0


def test_a_secondmate_refused_before_the_stop_lets_go_of_its_liveness_lock(case):
    make_secondmate(case)
    # The spawn lock refuses after the liveness lock is taken, so the refusal must let the liveness lock go.
    holder = case.hold(".spawn-t1.lock", 30)
    try:
        result = case.control()
    finally:
        holder.kill()
    assert result.returncode != 0
    assert "another spawn holds task t1's spawn lock" in result.stderr
    assert case.agent.read_text() == "claude"
    assert case.exits() == 0 and case.spawns() == 0
    case.hold(".secondmate-liveness-t1.lock", 1).wait()  # asserts that the lock is free


def test_a_good_relaunch_replaces_the_agent_once(case):
    started = time.time()
    result = case.control()
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("relaunched t1 harness=claude")
    assert case.exits() == 1 and case.spawns() == 1
    assert case.agent.read_text() == "claude"
    assert "spawn stdout line" in (case.state / "t1.relaunch.log").read_text()
    assert "phase=complete" in (case.state / "t1.control-relaunch").read_text()
    assert not (case.state / "t1.status").exists()
    assert time.time() - started < 60
