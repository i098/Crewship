from pathlib import Path

import yaml

WORKFLOW = Path(__file__).parents[1] / ".github/workflows/nix.yml"


def test_nixos_host_runs_separately_and_cache_waits_for_both_jobs():
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    jobs = workflow["jobs"]

    assert "nixos-host" in jobs
    assert jobs["nixos-host"]["timeout-minutes"] == 75
    assert all(
        ".#checks.x86_64-linux.nixos-host" not in step.get("run", "")
        for step in jobs["build"]["steps"]
    )
    assert jobs["cache"]["needs"] == ["build", "nixos-host"]
