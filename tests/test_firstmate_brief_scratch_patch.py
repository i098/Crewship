"""Patch 0024 on the complete layer: every worker brief carries the scratch-folder rule.

Issue #1622: the rule lives in blueprint/config/brief-include.md, which only the
main home receives; config/brief-include.md is not inheritable config, so a
second mate's home briefs workers without it. Without FIRSTMATE_TEST_SOURCE the
test skips.
"""

import os
import subprocess
from pathlib import Path

import pytest
from test_firstmate_mate_model_check_patch import apply_layer

ROOT = Path(__file__).parents[1]
MAIN_HOME_INCLUDE = ROOT / "blueprint/config/brief-include.md"
SCRATCH_LINE = next(
    line for line in MAIN_HOME_INCLUDE.read_text().splitlines()
    if line.startswith("A worker keeps its drafts and scratch files")
)


def scout_brief(tmp_path, checkout, home, task):
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "FM_HOME": str(home)}
    subprocess.run(
        ["bash", "bin/fm-brief.sh", task, "some-proj", "--scout"],
        cwd=checkout, env=env, check=True, capture_output=True,
    )
    return (home / "data" / task / "brief.md").read_text()


@pytest.fixture
def checkout(tmp_path):
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("Set FIRSTMATE_TEST_SOURCE to an upstream Firstmate source tree")
    return apply_layer(tmp_path, source)


def test_home_without_include_gets_the_scratch_rule_once(tmp_path, checkout):
    home = tmp_path / "second-mate-home"
    (home / "config").mkdir(parents=True)
    brief = scout_brief(tmp_path, checkout, home, "no-include")
    assert brief.splitlines().count(SCRATCH_LINE) == 1


def test_main_home_include_keeps_the_scratch_rule_once(tmp_path, checkout):
    home = tmp_path / "main-home"
    (home / "config").mkdir(parents=True)
    (home / "config" / "brief-include.md").write_text(MAIN_HOME_INCLUDE.read_text())
    brief = scout_brief(tmp_path, checkout, home, "with-include")
    assert brief.splitlines().count(SCRATCH_LINE) == 1
