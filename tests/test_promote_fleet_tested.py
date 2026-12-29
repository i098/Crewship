import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/promote-fleet-tested.sh"
WORKFLOW = ROOT / ".github/workflows/promote-fleet-tested.yml"
BRANCH_REF = "refs/heads/fleet-tested"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        text=True,
        capture_output=True,
        env={
            **os.environ,
            "GIT_AUTHOR_NAME": "Test User",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "Test User",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
        },
    ).stdout.strip()


def _setup_repos(tmp_path: Path):
    remote = tmp_path / "remote.git"
    work = tmp_path / "work"
    _git(tmp_path, "init", "--bare", "-b", "main", str(remote))
    _git(tmp_path, "clone", str(remote), str(work))
    _git(work, "checkout", "-B", "main")
    (work / "f").write_text("c0\n")
    _git(work, "add", "f")
    _git(work, "commit", "-m", "c0")
    c0 = _git(work, "rev-parse", "HEAD")

    (work / "f").write_text("c1\n")
    _git(work, "add", "f")
    _git(work, "commit", "-m", "c1")
    c1 = _git(work, "rev-parse", "HEAD")

    (work / "f").write_text("c2\n")
    _git(work, "add", "f")
    _git(work, "commit", "-m", "c2")
    c2 = _git(work, "rev-parse", "HEAD")

    (work / "f").write_text("c3\n")
    _git(work, "add", "f")
    _git(work, "commit", "-m", "c3")
    c3 = _git(work, "rev-parse", "HEAD")

    _git(work, "push", "origin", "main")

    _git(work, "checkout", "--detach", c1)
    (work / "f").write_text("side\n")
    _git(work, "add", "f")
    _git(work, "commit", "-m", "side")
    side = _git(work, "rev-parse", "HEAD")
    _git(work, "checkout", "main")
    _git(work, "fetch", "origin")

    return {"remote": remote, "work": work, "c0": c0, "c1": c1, "c2": c2, "c3": c3, "side": side}


def _make_gh_stub(tmp_path: Path, fixtures: dict) -> Path:
    bin_dir = tmp_path / "stub-bin"
    bin_dir.mkdir(exist_ok=True)
    data_file = tmp_path / "gh-fixtures.json"
    data_file.write_text(json.dumps(fixtures))
    stub = bin_dir / "gh"
    stub.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
data={json.dumps(str(data_file))}
endpoint="${{@: -1}}"
python3 - "$data" "$endpoint" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
endpoint = sys.argv[2]
if endpoint not in data:
    print(f"unexpected gh api endpoint: {{endpoint}}", file=sys.stderr)
    sys.exit(1)
print(json.dumps(data[endpoint]))
PY
"""
    )
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    return bin_dir


def _run_fixture(sha: str, run_id: int, status="completed", conclusion="success", event="push", branch="main"):
    return {
        "id": run_id,
        "head_sha": sha,
        "head_branch": branch,
        "event": event,
        "status": status,
        "conclusion": conclusion,
    }


def _jobs_fixture(build="success", cache="success"):
    return {
        "jobs": [
            {"name": "build", "status": "completed", "conclusion": build},
            {"name": "cache", "status": "completed", "conclusion": cache},
        ]
    }


def _api_fixtures(sha: str, ci_runs, nix_runs, jobs_by_run=None):
    base = "repos/i098/Crewship/actions"
    fixtures = {
        f"{base}/workflows/ci.yml/runs?head_sha={sha}&branch=main&event=push&per_page=100": [
            {"workflow_runs": ci_runs}
        ],
        f"{base}/workflows/nix.yml/runs?head_sha={sha}&branch=main&event=push&per_page=100": [
            {"workflow_runs": nix_runs}
        ],
    }
    for run_id, payload in (jobs_by_run or {}).items():
        fixtures[f"{base}/runs/{run_id}/jobs?per_page=100"] = [payload]
    return fixtures


def _run_promote(tmp_path: Path, repos: dict, fixtures: dict, extra_env: dict):
    stub_dir = _make_gh_stub(tmp_path, fixtures)
    env = {
        **os.environ,
        "PATH": f"{stub_dir}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "i098/Crewship",
        "MIN_COMMIT": repos["c1"],
        "EVENT_NAME": "workflow_run",
        "WR_EVENT": "push",
        "WR_HEAD_BRANCH": "main",
        "WR_CONCLUSION": "success",
        **extra_env,
    }
    return subprocess.run(
        ["bash", str(SCRIPT)],
        cwd=repos["work"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )


def _remote_ref(repos: dict) -> str:
    return _git(repos["work"], "ls-remote", "--heads", "origin", BRANCH_REF)


def test_creates_branch_and_fast_forwards_only(tmp_path):
    repos = _setup_repos(tmp_path)
    c1, c2, c3 = repos["c1"], repos["c2"], repos["c3"]

    res1 = _run_promote(
        tmp_path,
        repos,
        _api_fixtures(c1, [_run_fixture(c1, 1)], [_run_fixture(c1, 2)], {2: _jobs_fixture()}),
        {"TARGET_SHA": c1},
    )
    assert res1.returncode == 0, res1.stderr
    assert _remote_ref(repos) == f"{c1}\t{BRANCH_REF}"

    res_same = _run_promote(
        tmp_path,
        repos,
        _api_fixtures(c1, [_run_fixture(c1, 1)], [_run_fixture(c1, 2)], {2: _jobs_fixture()}),
        {"TARGET_SHA": c1},
    )
    assert res_same.returncode == 0, res_same.stderr
    assert "Already promoted" in res_same.stdout
    assert _remote_ref(repos) == f"{c1}\t{BRANCH_REF}"

    res_ff = _run_promote(
        tmp_path,
        repos,
        _api_fixtures(c3, [_run_fixture(c3, 3)], [_run_fixture(c3, 4)], {4: _jobs_fixture()}),
        {"TARGET_SHA": c3},
    )
    assert res_ff.returncode == 0, res_ff.stderr
    assert _remote_ref(repos) == f"{c3}\t{BRANCH_REF}"

    res_stale = _run_promote(
        tmp_path,
        repos,
        _api_fixtures(c2, [_run_fixture(c2, 5)], [_run_fixture(c2, 6)], {6: _jobs_fixture()}),
        {"TARGET_SHA": c2},
    )
    assert res_stale.returncode == 0, res_stale.stderr
    assert "Skipping stale commit" in res_stale.stdout
    assert _remote_ref(repos) == f"{c3}\t{BRANCH_REF}"


def test_workflow_dispatch_defaults_to_main_head(tmp_path):
    repos = _setup_repos(tmp_path)
    c3 = repos["c3"]
    res = _run_promote(
        tmp_path,
        repos,
        _api_fixtures(c3, [_run_fixture(c3, 1)], [_run_fixture(c3, 2)], {2: _jobs_fixture()}),
        {"EVENT_NAME": "workflow_dispatch", "TARGET_SHA": ""},
    )
    assert res.returncode == 0, res.stderr
    assert _remote_ref(repos) == f"{c3}\t{BRANCH_REF}"


def test_refuses_diverged_branch_without_force(tmp_path):
    repos = _setup_repos(tmp_path)
    side, c3 = repos["side"], repos["c3"]
    _git(repos["work"], "push", "origin", f"{side}:{BRANCH_REF}")

    res = _run_promote(
        tmp_path,
        repos,
        _api_fixtures(c3, [_run_fixture(c3, 1)], [_run_fixture(c3, 2)], {2: _jobs_fixture()}),
        {"TARGET_SHA": c3},
    )
    assert res.returncode == 1
    assert "non-fast-forward" in res.stderr
    assert _remote_ref(repos) == f"{side}\t{BRANCH_REF}"


@pytest.mark.parametrize(
    ("ci_runs", "nix_runs", "jobs_by_run", "label"),
    [
        ("ok", [], {}, "missing nix run"),
        ([], "ok", {2: _jobs_fixture()}, "missing ci run"),
        ("in_progress", "ok", {2: _jobs_fixture()}, "ci still running"),
        ("ok", "in_progress", {2: _jobs_fixture()}, "nix still running"),
        ("failure", "ok", {2: _jobs_fixture()}, "ci failed"),
        ("ok", "failure", {2: _jobs_fixture()}, "nix failed"),
        ("ok", "ok", {2: _jobs_fixture(cache="skipped")}, "nix cache skipped"),
        ("ok", "ok", {2: _jobs_fixture(build="failure")}, "nix build failed"),
        ("older_pass_newer_fail", "ok", {2: _jobs_fixture()}, "newer ci failure"),
    ],
)
def test_gates_on_both_ci_and_nix(tmp_path, ci_runs, nix_runs, jobs_by_run, label):
    repos = _setup_repos(tmp_path)
    c2 = repos["c2"]

    def expand(spec, base_id):
        if spec == "ok":
            return [_run_fixture(c2, base_id)]
        if spec == "in_progress":
            return [_run_fixture(c2, base_id, status="in_progress", conclusion=None)]
        if spec == "failure":
            return [_run_fixture(c2, base_id, status="completed", conclusion="failure")]
        if spec == "older_pass_newer_fail":
            return [
                _run_fixture(c2, base_id, status="completed", conclusion="success"),
                _run_fixture(c2, base_id + 10, status="completed", conclusion="failure"),
            ]
        return spec

    fixtures = _api_fixtures(c2, expand(ci_runs, 1), expand(nix_runs, 2), jobs_by_run)

    wr_res = _run_promote(tmp_path, repos, fixtures, {"EVENT_NAME": "workflow_run", "TARGET_SHA": c2})
    assert wr_res.returncode == 0, f"{label}: {wr_res.stderr}"
    assert _remote_ref(repos) == "", f"{label} unexpectedly promoted on workflow_run"

    wd_res = _run_promote(tmp_path, repos, fixtures, {"EVENT_NAME": "workflow_dispatch", "TARGET_SHA": c2})
    assert wd_res.returncode == 1, f"{label} unexpectedly succeeded on workflow_dispatch"
    assert _remote_ref(repos) == "", f"{label} unexpectedly promoted on workflow_dispatch"


@pytest.mark.parametrize(
    ("target_key", "err_fragment"),
    [
        ("c0", "precedes minimum baseline"),
        ("side", "is not on"),
    ],
)
def test_rejects_pre_baseline_and_off_main_commits(tmp_path, target_key, err_fragment):
    repos = _setup_repos(tmp_path)
    sha = repos[target_key]
    res = _run_promote(
        tmp_path,
        repos,
        _api_fixtures(sha, [_run_fixture(sha, 1)], [_run_fixture(sha, 2)], {2: _jobs_fixture()}),
        {"TARGET_SHA": sha},
    )
    assert res.returncode == 1
    assert err_fragment in res.stderr
    assert _remote_ref(repos) == ""


@pytest.mark.parametrize("bad_sha", ["deadbeef", "A" * 40, "0" * 40 + ";echo", "main"])
def test_rejects_malformed_sha(tmp_path, bad_sha):
    repos = _setup_repos(tmp_path)
    res = _run_promote(tmp_path, repos, {}, {"TARGET_SHA": bad_sha})
    assert res.returncode == 1
    assert "Invalid target SHA" in res.stderr
    assert _remote_ref(repos) == ""


@pytest.mark.parametrize(
    ("env_override",),
    [
        ({"WR_EVENT": "pull_request"},),
        ({"WR_HEAD_BRANCH": "feature"},),
        ({"WR_CONCLUSION": "failure"},),
    ],
)
def test_skips_non_passing_or_non_main_workflow_run(tmp_path, env_override):
    repos = _setup_repos(tmp_path)
    res = _run_promote(tmp_path, repos, {}, {"TARGET_SHA": repos["c2"], **env_override})
    assert res.returncode == 0
    assert "Skipping workflow_run" in res.stdout
    assert _remote_ref(repos) == ""


def test_fails_closed_when_gh_api_fails(tmp_path):
    repos = _setup_repos(tmp_path)
    res = _run_promote(tmp_path, repos, {}, {"TARGET_SHA": repos["c2"]})
    assert res.returncode == 1
    assert "unexpected gh api endpoint" in res.stderr
    assert _remote_ref(repos) == ""


def test_workflow_permissions_triggers_and_safety():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    events = workflow.get("on", workflow.get(True))
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"] == {"group": "promote-fleet-tested", "cancel-in-progress": False}
    assert set(events.keys()) == {"workflow_run", "workflow_dispatch"}
    assert "repository_dispatch" not in events
    assert events["workflow_run"] == {
        "workflows": ["ci", "nix"],
        "types": ["completed"],
        "branches": ["main"],
    }
    assert list(workflow["jobs"].keys()) == ["promote"]
    job = workflow["jobs"]["promote"]
    assert job["permissions"] == {"contents": "write", "actions": "read"}
    assert "github.ref == 'refs/heads/main'" in job["if"]
    assert "github.event.workflow_run.event == 'push'" in job["if"]
    assert "github.event.workflow_run.head_branch == 'main'" in job["if"]
    assert "github.event.workflow_run.conclusion == 'success'" in job["if"]
    checkout = job["steps"][0]
    assert checkout["uses"].startswith("actions/checkout@")
    assert len(checkout["uses"].split("@", 1)[1]) == 40
    assert checkout["with"] == {"ref": "main", "fetch-depth": 0}
    script_text = SCRIPT.read_text()
    assert "--force" not in script_text
    assert "repository_dispatch" not in script_text
