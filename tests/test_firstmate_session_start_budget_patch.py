"""Firstmate's startup memory budget and whole-digest limit after compaction.

Source: Crewship issue 1627. `fm-session-start.sh --reemit` re-runs the whole digest, and
its CONTEXT section printed captain.md, captain-shared.md and learnings.md whole, so the
budget that `fm-startup-memory-budget.sh report` accounts never limited the startup prompt.
"""

import io
import json
import os
import re
import runpy
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/firstmate-patch-layer.sh"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
TEST_NAME = "test_context_digest_honors_startup_memory_budget_on_start_and_reemit"


def git(repo, *args):
    return subprocess.run(
        [*GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def firstmate(tmp_path):
    """Apply the session-start patches to a fresh upstream checkout."""
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "firstmate"
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = git(Path(source), "rev-parse", "HEAD")
    git(checkout, "checkout", "-q", "-B", "main", target)
    patches = tmp_path / "patches"
    patches.mkdir()
    for patch in (ROOT / "blueprint/patches/firstmate").glob("*-session-start-*.patch"):
        shutil.copy(patch, patches)
    subprocess.run(
        ["bash", str(SCRIPT), "apply", checkout, target, patches],
        check=True,
        capture_output=True,
    )
    return checkout


def test_start_and_reemit_cut_memory_at_the_budget(firstmate):
    """Run the patch's own session-start test alone: upstream's whole suite takes many minutes."""
    lines = (firstmate / "tests/fm-session-start.test.sh").read_text().splitlines()
    first_call = next(n for n, line in enumerate(lines) if re.fullmatch(r"test_\w+", line))
    assert TEST_NAME in lines[first_call:], "patch 0022 does not register its session-start test"
    single = firstmate / "tests/fm-session-start-budget-only.test.sh"
    single.write_text("\n".join([*lines[:first_call], TEST_NAME]) + "\n")
    result = subprocess.run(
        ["bash", str(single)], cwd=firstmate, capture_output=True, text=True, timeout=300
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    assert "ok - the CONTEXT digest honors config/startup-memory-budget" in result.stdout


def test_printed_memory_never_exceeds_the_budget_for_any_size(firstmate, tmp_path):
    """Rule: the three memory files together print at most budget * 3 bytes of content.

    Bounded check: every budget 1..40 tokens (the budget library rejects 0) against files of 0..130 bytes in 13 steps,
    with the patch's own functions pulled out of the script.
    """
    script = (firstmate / "bin/fm-session-start.sh").read_text()
    start = script.index("CONTEXT_BUDGET_LEFT=\"\"\n\n# context_budget_init")
    end = script.index("print_backlog_pointer() {")
    harness = tmp_path / "harness.sh"
    harness.write_text(
        f'. "{firstmate}/bin/fm-startup-memory-budget-lib.sh"\n'
        "subsection() { :; }\n"
        "print_file_or_absent() { cat \"$1\"; }\n"
        + script[start:end]
        + 'CONFIG="$1"; shift\n'
        "context_budget_init\n"
        'for f in "$@"; do print_budgeted_file_or_absent "$f" label; done\n'
    )
    for budget in range(1, 41):
        config = tmp_path / f"c{budget}"
        config.mkdir()
        (config / "startup-memory-budget").write_text(f"{budget}\n")
        files = []
        for n, size in enumerate(range(0, 131, 10)[:3]):
            f = tmp_path / f"f{budget}-{n}"
            f.write_text("".join(f"line{i:02d}-{'x' * 3}\n" for i in range(size // 10)))
            files.append(str(f))
        for size in (0, 10, 130):
            f = tmp_path / f"g{budget}-{size}"
            f.write_text("".join(f"line{i:02d}-{'x' * 3}\n" for i in range(size // 10)))
            files.append(str(f))
        out = subprocess.run(
            ["bash", str(harness), str(config), *files], capture_output=True, text=True, check=True
        ).stdout
        body = "".join(line for line in out.splitlines(keepends=True) if not line.startswith("[TRUNCATED"))
        assert len(body.encode()) <= budget * 3, (budget, len(body))


def test_compact_limits_recovery_and_queued_wakes(firstmate, tmp_path):
    for name in ("config", "data", "state"):
        (firstmate / name).mkdir(exist_ok=True)
    budget = firstmate / "config/startup-memory-budget"
    budget.write_text("30\n")
    (firstmate / "bin/fm-startup-network.sh").write_text("#!/bin/sh\nexit 0\n")
    (firstmate / "data/projects.md").write_text("project 漢字\n" * 40000 + "last project\n")
    (firstmate / "data/captain.md").write_text("preference\n" * 20)
    driver = tmp_path / "omp"
    driver.write_text(r"""
import {writeFileSync} from "node:fs";
const {default: setup} = await import(process.cwd() + "/.omp/extensions/fm-primary-turnend-guard.ts");
const events = new Map(), messages = [];
setup({on: (name, fn) => events.set(name, fn), sendMessage: m => messages.push(m.content)});
const ctx = {sessionManager: {getSessionId: () => "test"}};
const compact = () => events.get("session_compact")({}, ctx);
await compact();
await compact();
writeFileSync("state/.wake-queue", Array.from({length: 8}, (_, i) =>
  `1700000000\t${i+1}\tsignal\twork-${i}\tdone: ${"a".repeat(29000)}\n`).join(""));
await compact();
await events.get("session_shutdown")({}, ctx);
console.log(JSON.stringify(messages));
""")
    result = subprocess.run(
        ["bun", driver],
        cwd=firstmate,
        capture_output=True,
        check=True,
        timeout=240,
        env={k: v for k, v in os.environ.items() if not k.startswith("FM_")},
    )
    recovery, small, queue = json.loads(result.stdout)
    for message in (recovery, small, queue):
        assert len(message.encode()) <= 48 * 1024
        assert message.startswith("\u2063FIRSTMATE_OP: v1 session-start: ")
        assert "LOCK" in message and "\ufffd" not in message
    assert "RE-EMIT CUE" in small and "NEXT STEP" in small and "Full digest:" not in small
    assert "work-0" in queue and "WAKE_ACK_REQUIRED" not in queue
    for message, expected in ((recovery, "last project"), (queue, "work-7")):
        assert "TRUNCATED" in message and expected not in message
        snapshot = Path(message.split("Full digest: ", 1)[1].splitlines()[0])
        assert snapshot.parent == firstmate / "state"
        assert snapshot.stat().st_mode & 0o777 == 0o600
        full = snapshot.read_text()
        assert expected in full and "NEXT STEP" in full
        if message == recovery:
            assert "TRUNCATED by config/startup-memory-budget" in full
        else:
            assert "WAKE_ACK_REQUIRED" in full and "--ack-through 8" in full
    assert budget.read_text() == "30\n"


def test_compact_keeps_whole_lines_and_recovers_every_byte(firstmate, tmp_path):
    compact = runpy.run_path(firstmate / "bin/fm-compact-digest.py")["compact"]
    limit = 48 * 1024 - 64
    state = tmp_path / "state with spaces"
    state.mkdir()
    for size in range(limit - 4, limit + 5):
        for unit in (b"x\n", "漢\n".encode(), "𐍈\n".encode()):
            raw = (unit * (size // len(unit))).ljust(size, b"!")
            output = compact(io.BytesIO(raw), state)
            assert len(output) <= limit
            if size <= limit:
                assert output == raw
                continue
            marker, warning, path, preview = output.decode().split("\n", 3)
            assert "TRUNCATED" in marker and "unread wakes" in warning
            assert Path(path.removeprefix("Full digest: ")).read_bytes() == raw
            assert preview.endswith("\n") and raw.startswith(preview.encode())
    huge = b"LOCK\n" + b"x" * 1000000
    assert compact(io.BytesIO(huge), state).endswith(b"\nLOCK\n")
    stream = io.BytesIO(huge)
    failure = compact(stream, state / "missing")
    assert b"Stay read-only" in failure and b"Full digest:" not in failure and not stream.read()
