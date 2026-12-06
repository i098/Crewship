"""Patch 0009 keeps the decision-queue suite of patch 0006 green.

A record close now resolves the ledger key through fm-send. The 0006 suite
closes records without a send stub, so the real fm-send failed and the close
left the record open. The test applies the whole layer to the checkout named by
FIRSTMATE_TEST_SOURCE and runs both suites there.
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
    return subprocess.run([*GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def full_layer_firstmate(tmp_path):
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "source"
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = git(Path(source), "rev-parse", "HEAD")
    git(checkout, "checkout", "-q", "-B", "main", target)
    patches = tmp_path / "patches"
    patches.mkdir()
    for patch in (ROOT / "blueprint/patches/firstmate").glob("*.patch"):
        shutil.copy(patch, patches)
    subprocess.run(["bash", SCRIPT, "apply", checkout, target, patches], check=True, capture_output=True)
    return checkout


@pytest.mark.parametrize(
    ("suite", "passes"),
    [("fm-decision-queue", 11), ("fm-decision-queue-parent", 3)],
)
def test_decision_queue_suites_pass_on_the_whole_layer(full_layer_firstmate, suite, passes):
    env = {k: v for k, v in os.environ.items() if not k.startswith("FM_")}
    result = subprocess.run(
        ["bash", f"tests/{suite}.test.sh"],
        cwd=full_layer_firstmate, env=env, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("ok - ") == passes
    assert "not ok" not in result.stdout
