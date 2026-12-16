"""The database smoke's lab image step in ci.yml, run with a stand-in docker.

Intent (the CI fix for registry refusals of the docker:dind pull): a shard that has this week's cached
copy asks no registry for the lab image, and a refused pull never fails a shard that has an older copy.
"""
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
# What mirror.gcr.io answered shards 2/4 and 4/4 of ci run 49907474945.
REFUSAL = "docker: error pulling image configuration: download failed after attempts=1: toomanyrequests: "
STAND_IN = """#!/usr/bin/env bash
echo "$*" >> "$CALLS"
case $1 in
  pull) if [[ -n $REFUSE ]]; then echo "$REFUSAL" >&2; exit 125; fi ;;
  save) echo "fresh copy" > "$3" ;;
  load) echo "loaded $(cat "$3")" >> "$CALLS" ;;
esac
"""


def run_step(tmp_path, *, current, cached, refuse):
    job = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]["runtime_smoke"]
    script = next(s["run"] for s in job["steps"] if s.get("id") == "lab-image")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(STAND_IN)
    (bin_dir / "docker").chmod(0o755)
    archive = tmp_path / "database-lab.tar"
    if cached:
        archive.write_text(f"{cached} copy\n")
    calls, output = tmp_path / "calls", tmp_path / "output"
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
        env={
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "CREWSHIP_LAB_IMAGE": job["env"]["CREWSHIP_LAB_IMAGE"],
            "ARCHIVE": str(archive),
            "CURRENT": "true" if current else "false",
            "GITHUB_OUTPUT": str(output),
            "CALLS": str(calls),
            "REFUSE": "1" if refuse else "",
            "REFUSAL": REFUSAL,
        },
        capture_output=True,
        text=True,
    )
    image = job["env"]["CREWSHIP_LAB_IMAGE"]
    lines = calls.read_text().replace(str(archive), "ARCHIVE").replace(image, "IMAGE").splitlines()
    return result, lines, output.read_text() if output.exists() else ""


def test_this_weeks_copy_loads_without_asking_a_registry(tmp_path):
    result, calls, output = run_step(tmp_path, current=True, cached="this week's", refuse=True)
    assert result.returncode == 0, result.stderr
    assert calls == ["load --input ARCHIVE", "loaded this week's copy"]
    assert output == ""


def test_a_refused_pull_loads_the_older_copy_and_keeps_the_cache_unchanged(tmp_path):
    result, calls, output = run_step(tmp_path, current=False, cached="last week's", refuse=True)
    assert result.returncode == 0, result.stderr
    assert calls == ["pull --quiet IMAGE", "load --input ARCHIVE", "loaded last week's copy"]
    assert "::warning::Could not pull" in result.stdout
    assert output == ""


@pytest.mark.parametrize("cached", [None, "last week's"])
def test_a_pulled_image_is_saved_for_the_cache(tmp_path, cached):
    result, calls, output = run_step(tmp_path, current=False, cached=cached, refuse=False)
    assert result.returncode == 0, result.stderr
    assert calls == ["pull --quiet IMAGE", "save --output ARCHIVE IMAGE"]
    assert output == "fresh=true\n"
    assert (tmp_path / "database-lab.tar").read_text() == "fresh copy\n"


def test_a_refused_pull_with_no_copy_fails_once_without_trying_again(tmp_path):
    result, calls, output = run_step(tmp_path, current=False, cached=None, refuse=True)
    assert result.returncode == 1
    assert calls == ["pull --quiet IMAGE"]
    assert REFUSAL in result.stderr
    assert "::error::Could not pull" in result.stdout
    assert output == ""
