"""Patch 0022: session start holds the CONTEXT memory files to config/startup-memory-budget.

Source: Crewship issue 1627. `fm-session-start.sh --reemit` re-runs the whole digest, and
its CONTEXT section printed captain.md, captain-shared.md and learnings.md whole, so the
budget that `fm-startup-memory-budget.sh report` accounts never limited the startup prompt.
"""

import os
import re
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
    """Patch 0022 alone on a clone of the supplied upstream checkout; no other patch touches this script."""
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "firstmate"
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = git(Path(source), "rev-parse", "HEAD")
    git(checkout, "checkout", "-q", "-B", "main", target)
    patches = tmp_path / "patches"
    patches.mkdir()
    shutil.copy(next((ROOT / "blueprint/patches/firstmate").glob("0022-*.patch")), patches)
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
