"""Patch 0019: a status line with a malformed time tag gets the current time.

`status_stamp_line` used to keep any line that held "[at=" before its first
colon, so a worker that wrote a template such as `resolved [at=%s] [key=k1]: x`
left a line with no time. Now only a tag that holds digits is kept. Like the
other layer tests, these run only when `FIRSTMATE_TEST_SOURCE` names a
Firstmate checkout; the layer is applied to a clone of it and left unchanged.
"""

import os
import re
import subprocess
import time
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
def stamp_firstmate(tmp_path):
    """The carried patch layer on a clone of the supplied upstream checkout."""
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    checkout = tmp_path / "firstmate"
    subprocess.run(["git", "clone", "-q", "--no-checkout", source, str(checkout)], check=True)
    target = git(Path(source), "rev-parse", "HEAD")
    git(checkout, "checkout", "-q", "-B", "main", target)
    subprocess.run(
        ["bash", str(SCRIPT), "apply", checkout, target, ROOT / "blueprint/patches/firstmate"],
        check=True,
        capture_output=True,
    )
    return checkout


def stamp(checkout, line, prelude=""):
    """Run `status_stamp_line` on one line with the library of the patched checkout."""
    result = subprocess.run(
        ["bash", "-c", f'. bin/fm-classify-lib.sh; {prelude}\nstatus_stamp_line "$1"', "_", line],
        cwd=checkout,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


@pytest.mark.parametrize("tag", ["[at=%s]", "[at=<epoch>]", "[at=]", "[at=bad]", "[at=-1]"])
def test_malformed_tag_gets_the_current_time(stamp_firstmate, tag):
    before = int(time.time())
    out = stamp(stamp_firstmate, f"resolved {tag} [key=k1]: text")
    after = int(time.time())
    match = re.fullmatch(r"resolved \[at=(\d+)\] \[key=k1\]: text", out)
    assert match, out
    assert before <= int(match.group(1)) <= after


@pytest.mark.parametrize(
    "line",
    [
        "done [at=1700000000]: old event",
        "blocked [at=1700000000] [key=k1]: text",
        "done [at=1] [at=2]: two numeric tags",
        "done [at=17:00]: tag cut at its colon",
    ],
)
def test_tag_with_digits_stays(stamp_firstmate, line):
    assert stamp(stamp_firstmate, line) == line


def test_keyed_line_keeps_its_key_and_text(stamp_firstmate):
    out = stamp(
        stamp_firstmate,
        "needs-decision [key=a-b] [at=%s] [corr=c1]: pick: A [at=%s] or B",
    )
    assert re.fullmatch(
        r"needs-decision \[key=a-b\] \[at=\d+\] \[corr=c1\]: pick: A \[at=%s\] or B", out
    ), out


def test_line_without_a_tag_is_stamped(stamp_firstmate):
    out = stamp(stamp_firstmate, "working [key=k1]: text")
    assert re.fullmatch(r"working \[key=k1\] \[at=\d+\]: text", out), out
    assert stamp(stamp_firstmate, "no colon at all") == "no colon at all"


def test_clock_failure_leaves_the_line_unchanged(stamp_firstmate):
    for line in ("working [at=%s]: text", "working: text"):
        assert stamp(stamp_firstmate, line, "date() { return 1; }") == line
