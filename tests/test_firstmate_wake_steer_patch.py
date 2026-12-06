"""0011 makes the primary watch wake start a turn in an idle session.

The patch changes the one `sendUserMessage` wake call in
`.omp/extensions/fm-primary-omp-watch.ts` from `deliverAs: "followUp"` to
`deliverAs: "steer"`, so an idle session drains the wake whatever its last
context message is. Like the other layer tests, these run only when
`FIRSTMATE_TEST_SOURCE` names a Firstmate checkout; the layer is applied to a
clone of it and left unchanged.
"""

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/firstmate-patch-layer.sh"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
WATCH = ".omp/extensions/fm-primary-omp-watch.ts"


def git(repo, *args):
    return subprocess.run(
        [*GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def wake_steer_firstmate(tmp_path):
    """Apply the complete layer to a clone of the supplied upstream checkout."""
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "source"
    # A clone, not an export: the layer applies three-way and needs upstream's history.
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = git(Path(source), "rev-parse", "HEAD")
    git(checkout, "checkout", "-q", "-B", "main", target)
    subprocess.run(
        ["bash", SCRIPT, "apply", checkout, target, ROOT / "blueprint/patches/firstmate"],
        check=True, capture_output=True,
    )
    return checkout


def send_user_message_calls(text):
    """Lines that call `sendUserMessage`, ignoring the local type declaration."""
    return [line for line in text.splitlines() if "sendUserMessage(" in line and "?:" not in line]


def test_wake_steer_patch_delivers_the_wake_as_a_steer(wake_steer_firstmate):
    watch = (wake_steer_firstmate / WATCH).read_text()
    calls = send_user_message_calls(watch)
    assert calls, "no sendUserMessage call in the primary watch extension"
    assert any('deliverAs: "steer"' in line for line in calls), calls
    assert all('"followUp"' not in line for line in calls), calls


def test_wake_steer_patch_second_apply_changes_nothing(wake_steer_firstmate):
    checkout = wake_steer_firstmate
    before = git(checkout, "rev-parse", "HEAD")
    target = git(checkout, "rev-parse", "origin/main")
    result = subprocess.run(
        ["bash", SCRIPT, "apply", checkout, target, ROOT / "blueprint/patches/firstmate"],
        check=True, capture_output=True, text=True,
    )
    assert result.stdout.splitlines()[-1] == "unchanged"
    assert git(checkout, "rev-parse", "HEAD") == before
