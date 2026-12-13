"""Exercise release staging with no live Herdr session, Git fetch or Nix switch."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PULL = ROOT / "blueprint/maintenance/crewship-pull"


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("working", "idle", "wait"),
        ("unknown", "idle", "wait"),
        ("broken", "idle", "wait"),
        ("offline", "idle", "wait"),
        ("idle", "working", "staged"),
        ("done", "broken", "staged"),
        ("idle", "done", "switched"),
    ],
)
def test_pull_rechecks_idle_after_staging(tmp_path, before, after, expected):
    (tmp_path / "fleet/.git").mkdir(parents=True)
    # The former six-hour forced switch must not override an active turn.
    (tmp_path / "seen-next").write_text("1\n")
    commands = {
        "git": 'if [ "$3" = rev-parse ]; then echo next; fi',
        "getent": 'echo "test:x:1:1:test:$STATE_DIRECTORY:/bin/sh"',
        "readlink": "echo /previous",
        "docker": "exit 0",
        "sed": "exit 0",
        "systemctl": "exit 0",
        "runuser": 'shift 3; exec "$@"',
        "nix": """
if [ "$1" = flake ]; then
    touch "$STATE_DIRECTORY/staged"
    echo '{"path":"/new"}'
else
    touch "$STATE_DIRECTORY/switched"
fi""",
        "herdr": """
s=$BEFORE
if [ -e "$STATE_DIRECTORY/staged" ]; then s=$AFTER; fi
case "$s" in
    broken) echo '{"result":{}}' ;;
    offline) exit 1 ;;
    *) printf '{"result":{"agents":[{"agent_status":"%s"}]}}\\n' "$s" ;;
esac""",
    }
    for name, body in commands.items():
        cmd = tmp_path / name
        cmd.write_text("#!/bin/sh\n" + body + "\n")
        cmd.chmod(0o700)
    env = dict(
        PATH=f"{tmp_path}:{os.environ['PATH']}",
        STATE_DIRECTORY=str(tmp_path),
        CREWSHIP_PULL_FLEET="test/fleet",
        CREWSHIP_PULL_HOST="test",
        CREWSHIP_PULL_SETTLE="0",
        BEFORE=before,
        AFTER=after,
    )
    result = subprocess.run(["bash", PULL], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "staged").exists() == (expected != "wait")
    assert (tmp_path / "switched").exists() == (expected == "switched")
    assert (tmp_path / "rev").exists() == (expected == "switched")


def test_candidate_preserves_adapter_and_never_moves_a_branch(tmp_path):
    def git(*args):
        return subprocess.check_output(
            [
                "git",
                "-C",
                tmp_path,
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.org",
                *args,
            ],
            text=True,
        ).strip()

    def commit(file, value):
        (tmp_path / file).write_text(value)
        git("add", file)
        git("commit", "-qm", file)
        return git("rev-parse", "HEAD")

    def candidate(upstream):
        return subprocess.run(
            [sys.executable, ROOT / "scripts/stage-firstmate", tmp_path, base, runtime, upstream],
            text=True,
            capture_output=True,
        )

    git("init", "-q", "-b", "main")
    base = commit("entry", "original")
    runtime = commit("integration", "Crewship")
    git("checkout", "-q", "-b", "upstream", base)
    head = commit("entry", "new")
    (tmp_path / "entry").write_text("in progress")
    first = candidate(head)
    assert first.returncode == 0, first.stderr
    staged = json.loads(first.stdout)["runtime"]
    assert git("show", f"{staged}:entry") == "new"
    assert git("show", f"{staged}:integration") == "Crewship"
    assert candidate(head).stdout == first.stdout
    assert git("rev-parse", "HEAD") == head
    assert (tmp_path / "entry").read_text() == "in progress"
    conflict = commit("integration", "upstream")
    failed = candidate(conflict)
    assert failed.returncode and "adapt Crewship" in failed.stderr
    assert git("rev-parse", "HEAD") == conflict

    shared = commit("integration", "Crewship")
    adopted = candidate(shared)
    assert adopted.returncode == 0, adopted.stderr
    assert json.loads(adopted.stdout)["runtime"] == shared
    assert git("rev-parse", "HEAD") == shared
