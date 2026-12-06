"""Patch 0012 on the complete layer: a signal wake fires only for a new status line.

The Firstmate shell test the patch adds drives a real fm-watch.sh and fm-wake-drain.sh
against throwaway state directories. Without FIRSTMATE_TEST_SOURCE the test skips.
"""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/firstmate-patch-layer.sh"


def test_signal_wake_suite_passes_on_the_patched_tree(tmp_path):
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "source"
    # A clone, not an export: the layer applies three-way and needs upstream's history.
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = subprocess.run(
        ["git", "-C", source, "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    subprocess.run(["git", "-C", str(checkout), "checkout", "-q", "-B", "main", target], check=True)
    subprocess.run(
        ["bash", SCRIPT, "apply", checkout, target, ROOT / "blueprint/patches/firstmate"],
        check=True, capture_output=True,
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("FM_")}
    result = subprocess.run(
        ["bash", "tests/fm-watch-signal-new-lines.test.sh"],
        cwd=checkout, env=env, capture_output=True, text=True, timeout=900,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("ok - ") == 4
