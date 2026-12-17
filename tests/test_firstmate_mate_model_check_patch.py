"""Patch 0014 on the complete layer: flag a second mate whose live model is off a rule.

The Firstmate check the patch adds reads omp session records and compares the live
model with the allowlist (enabledModels) and with config/secondmate-harness.
Without FIRSTMATE_TEST_SOURCE the test skips.
"""

import json
import os
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/firstmate-patch-layer.sh"

ALLOWED = "anthropic/claude-haiku-5-5"
PINNED = "anthropic/claude-opus-5-5"
OFF_LIST = "zhipu/glm-5.4"

HOME_PATH = "/srv/mate-alpha"


def apply_layer(tmp_path, source):
    checkout = tmp_path / "source"
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = subprocess.run(
        ["git", "-C", source, "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    subprocess.run(["git", "-C", str(checkout), "checkout", "-q", "-B", "main", target], check=True)
    subprocess.run(
        ["bash", SCRIPT, "apply", checkout, target, ROOT / "blueprint/patches/firstmate"],
        check=True, capture_output=True,
    )
    return checkout


def write_session(sessions_dir, *, model, live):
    sess = sessions_dir / "alpha"
    sess.mkdir(parents=True, exist_ok=True)
    lines = [
        {"type": "session", "v": 3, "id": "sess", "timestamp": "t", "cwd": HOME_PATH},
        {"type": "model_change", "id": "m1", "parentId": None, "timestamp": "t",
         "runtime": {"version": "19.4.5"}, "model": model, "resolvedModelIsFallback": False},
    ]
    (sess / "2026-12-06T00-00-00-000Z_sess.jsonl").write_text(
        "".join(json.dumps(line, separators=(",", ":")) + "\n" for line in lines)
    )
    fresh = time.time()
    old = fresh - 7200
    os.utime(sess / "2026-12-06T00-00-00-000Z_sess.jsonl", (fresh if live else old,) * 2)


def make_home(tmp_path, *, pin=PINNED):
    home = tmp_path / "home"
    (home / "config").mkdir(parents=True)
    (home / "data").mkdir()
    (home / "data" / "secondmates.md").write_text(
        f"- alpha - proof (home: {HOME_PATH}; scope: s; projects: ; added 2026-12-06)\n"
    )
    agent = tmp_path / "agent"
    agent.mkdir(parents=True, exist_ok=True)
    (agent / "config.yml").write_text(
        "enabledModels:\n"
        f"  - {ALLOWED}\n"
        f"  - {PINNED}\n"
    )
    if pin is not None:
        (home / "config" / "secondmate-harness").write_text(f"omp {pin} high\n")
    return home


def run_check(tmp_path, checkout):
    env = {k: v for k, v in os.environ.items() if not k.startswith("FM_")}
    env["FM_HOME"] = str(tmp_path / "home")
    env["FM_OMP_AGENT_DIR"] = str(tmp_path / "agent")
    return subprocess.run(
        ["bash", "bin/fm-check-mate-model.sh"],
        cwd=checkout, env=env, capture_output=True, text=True,
    )


def test_allowed_and_matching_prints_nothing(tmp_path):
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = apply_layer(tmp_path, source)
    make_home(tmp_path, pin=ALLOWED)
    write_session(tmp_path / "agent" / "sessions", model=ALLOWED, live=True)
    result = run_check(tmp_path, checkout)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout == ""


def test_outside_allowlist_prints_one_line_and_exits_1(tmp_path):
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = apply_layer(tmp_path, source)
    make_home(tmp_path, pin=None)
    write_session(tmp_path / "agent" / "sessions", model=OFF_LIST, live=True)
    result = run_check(tmp_path, checkout)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout == (
        f"check: mate model not allowed: alpha runs {OFF_LIST}; rule allowlist; "
        "restart: bin/fm-secondmate-restart.sh alpha\n"
    )


def test_allowed_but_off_harness_pin_prints_one_line(tmp_path):
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = apply_layer(tmp_path, source)
    make_home(tmp_path, pin=PINNED)
    write_session(tmp_path / "agent" / "sessions", model=ALLOWED, live=True)
    result = run_check(tmp_path, checkout)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout == (
        f"check: mate model not allowed: alpha runs {ALLOWED}; rule secondmate-harness; "
        "restart: bin/fm-secondmate-restart.sh alpha\n"
    )


def test_no_live_session_prints_nothing(tmp_path):
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = apply_layer(tmp_path, source)
    make_home(tmp_path, pin=PINNED)
    write_session(tmp_path / "agent" / "sessions", model=OFF_LIST, live=False)
    result = run_check(tmp_path, checkout)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout == ""


def run_watch_cycle(tmp_path, checkout, *, timeout=None):
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "FM_HOME": str(tmp_path / "home"),
        "FM_STATE_OVERRIDE": str(tmp_path / "home" / "state"),
        "FM_OMP_AGENT_DIR": str(tmp_path / "agent"),
        "FM_POLL": "1",
        "FM_HEARTBEAT": "999999",
        "FM_SECONDMATE_LIVENESS_SECS": "99999999",
    }
    try:
        return subprocess.run(
            ["bash", "bin/fm-watch.sh"], cwd=checkout, env=env,
            capture_output=True, text=True, timeout=timeout,
        ), env
    except subprocess.TimeoutExpired as stopped:
        return stopped, env


def test_watcher_wakes_once_for_an_off_allowlist_mate(tmp_path):
    # Issue #1609: the watcher's check sweep runs the mate-model check and wakes
    # the first mate once per change in its output, not on every sweep.
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = apply_layer(tmp_path, source)
    make_home(tmp_path, pin=None)
    write_session(tmp_path / "agent" / "sessions", model=OFF_LIST, live=True)

    first, env = run_watch_cycle(tmp_path, checkout, timeout=30)
    assert first.stdout == (
        f"check: mate-model: mate model not allowed: alpha runs {OFF_LIST}; rule allowlist; "
        "restart: bin/fm-secondmate-restart.sh alpha\n"
    ), first.stderr

    drain = subprocess.run(
        ["bash", "bin/fm-wake-drain.sh"], cwd=checkout, env=env, capture_output=True, text=True,
    )
    ack = drain.stderr.split("run bin/fm-wake-drain.sh ", 1)[1].split()
    subprocess.run(["bash", "bin/fm-wake-drain.sh", *ack], cwd=checkout, env=env, check=True)

    last_check = tmp_path / "home" / "state" / ".last-check"
    due = time.time() - 7200
    os.utime(last_check, (due, due))
    second, _ = run_watch_cycle(tmp_path, checkout, timeout=6)
    assert last_check.stat().st_mtime > due + 3600, "the second sweep did not run"
    assert not second.stdout
