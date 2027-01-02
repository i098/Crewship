import itertools
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/check_pr.py"


@pytest.fixture
def check_pr(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPT.parent))
    import check_pr

    return check_pr


BODY = "Closes #12\n\nReview plan: run the new test.\n"
SHOT = (
    "\n## Review evidence\n\nBefore: none, new view\n"
    "![After](https://github.com/user-attachments/assets/672de857-f49e-4def-95f8-b576d8290bb6)\n"
)


def test_commit_subjects(check_pr):
    assert check_pr.check_commits(["feat(ci): add x", "fix!: drop y"]) == []
    assert check_pr.check_commits(["no-mistakes(review): Reuse CI issue-reference check"]) == []
    assert len(check_pr.check_commits(["Merge branch cleanup into utils"])) == 1
    for bad in [
        "Update thing",
        "fix(CI): x",
        "fix: done.",
        "feat:x",
        "wip: x",
        "no-mistakes: x",
        "fix: " + "a" * 100,
    ]:
        assert len(check_pr.check_commits([bad])) == 1, bad


def test_body_needs_issue_first_and_plan(check_pr):
    assert check_pr.check_body(BODY, False) == []
    assert len(check_pr.check_body("Summary\nRefs #12\nReview plan: x", False)) == 1
    assert len(check_pr.check_body("Refs #12: follow-up stays open\n", False)) == 1
    assert len(check_pr.check_body("```\nRefs #1\nReview plan: x\n```\n", False)) == 2
    errors = check_pr.check_body("Refs #12\nMerge fixes #12.\nReview plan: x", False)
    assert any("Refs #N" in e and "reason" in e for e in errors)


def test_ui_needs_hosted_image_in_review_evidence(check_pr):
    assert check_pr.check_body(BODY, True)
    assert check_pr.check_body(BODY + SHOT.replace("github.com", "example.com"), True)
    assert check_pr.check_body(BODY + SHOT.replace("Review evidence", "Test evidence"), True)
    assert check_pr.check_body(BODY + SHOT, True) == []


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


def _run(check_pr, repo, monkeypatch, *argv):
    monkeypatch.chdir(repo)
    monkeypatch.setattr(sys, "argv", ["check_pr.py", *argv])
    return check_pr.main()


def test_main_checks_base_range_and_detects_ui(check_pr, tmp_path, monkeypatch, capsys):
    _git(tmp_path, "init", "-b", "main")
    (tmp_path / "a.txt").write_text("a")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "Old bad subject")
    site = tmp_path / "site"
    site.mkdir()
    tui = tmp_path / "tools/runs-tui"
    tui.mkdir(parents=True)
    (tui / "runs-tui.ts").write_text("view source\n")
    _git(tmp_path, "config", "diff.relative", "true")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "feat(ui): style")
    body = tmp_path / "body.md"
    body.write_text(BODY)
    assert _run(check_pr, site, monkeypatch, str(body), "--base", "HEAD~1") == 1
    assert "## Review evidence" in capsys.readouterr().err
    body.write_text(BODY + SHOT)
    assert _run(check_pr, site, monkeypatch, str(body), "--base", "HEAD~1") == 0
    (tmp_path / "b.txt").write_text("b")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-m", "Merge branch cleanup into utils")
    body.write_text(BODY)
    assert _run(check_pr, tmp_path, monkeypatch, str(body), "--base", "HEAD~1", "--no-ui") == 1
    assert _run(check_pr, tmp_path, monkeypatch, str(body), "--base", "nope") == 2


def test_main_rejects_closing_keyword_in_the_title(check_pr, tmp_path, monkeypatch, capsys):
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "commit", "--allow-empty", "-m", "Base")
    body = tmp_path / "body.md"
    body.write_text(BODY)
    argv = (str(body), "--base", "HEAD", "--no-ui", "--title", "fix: x (closes #7)")
    assert _run(check_pr, tmp_path, monkeypatch, *argv) == 1
    assert "a merge never closes an issue" in capsys.readouterr().err


def test_main_rejects_closing_keyword_in_a_commit_message(check_pr, tmp_path, monkeypatch, capsys):
    _git(tmp_path, "init", "-b", "main")
    _git(tmp_path, "commit", "--allow-empty", "-m", "Base")
    body = tmp_path / "body.md"
    body.write_text(BODY)
    _git(tmp_path, "commit", "--allow-empty", "-m", "feat(ci): use Refs in bodies (closes #1445)")
    assert _run(check_pr, tmp_path, monkeypatch, str(body), "--base", "HEAD~1", "--no-ui") == 1
    assert "a merge never closes an issue" in capsys.readouterr().err
    _git(tmp_path, "commit", "--allow-empty", "-m", "feat: y", "-m", "Closes #7")
    assert _run(check_pr, tmp_path, monkeypatch, str(body), "--base", "HEAD~1", "--no-ui") == 1
    assert "a merge never closes an issue" in capsys.readouterr().err


VALID_PRD = """Refs #1827: adds a local pre-queue gate so batch retries stop before queueing.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`).
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
"""


def _write_tool(bin_dir, name, log_path, fail_name=None, fail_msg="boom"):
    script = bin_dir / name
    code = (
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        f"with open({str(log_path)!r}, 'a') as fh:\n"
        f"    fh.write(json.dumps({{'tool': {name!r}, 'argv': sys.argv[1:], 'cwd': os.getcwd()}}) + '\\n')\n"
        f"if {fail_name!r} == {name!r}:\n"
        f"    sys.stderr.write({fail_msg!r} + '\\n')\n"
        "    raise SystemExit(1)\n"
    )
    script.write_text(code)
    script.chmod(script.stat().st_mode | stat.S_IXUSR)


def _init_pre_queue_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "main")
    checker_dst = repo / "scripts/check_pr_body.py"
    checker_dst.parent.mkdir(parents=True)
    checker_dst.write_bytes((ROOT / "scripts/check_pr_body.py").read_bytes())
    (repo / "nix/system").mkdir(parents=True)
    (repo / "nix/system/memory-caps.nix").write_text("{}\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: base")
    _git(repo, "tag", "base")
    return repo


def _tool_bin(bin_dir, names, log_path, fail_map=None):
    git_bin = shutil.which("git")
    assert git_bin is not None
    git_link = bin_dir / "git"
    if not git_link.exists():
        git_link.symlink_to(git_bin)
    fail_map = fail_map or {}
    for name in names:
        msg = fail_map.get(name)
        _write_tool(bin_dir, name, log_path, name if msg else None, msg or "")
    return bin_dir


@pytest.fixture
def exec_bin_dir():
    with tempfile.TemporaryDirectory(dir=ROOT) as directory:
        yield Path(directory)


def _run_cli(cwd, bin_dir, *argv):
    env = {**os.environ, "PATH": str(bin_dir)}
    return subprocess.run(
        [sys.executable, str(SCRIPT), *argv],
        cwd=cwd,
        env=env,
        text=True,
        capture_output=True,
        timeout=30,
    )


def _read_log(log_path):
    if not log_path.exists():
        return []
    return [json.loads(line) for line in log_path.read_text().splitlines() if line]


def test_select_nix_checks_bounded_categories(check_pr):
    nix_paths = [
        *check_pr.NIX_EXACT_CHECKS.keys(),
        "nix/pkgs/backpass.nix",
        "nix/pkgs/locks/npm/omp.json",
        "nix/pkgs/locks/sgrep.Cargo.lock",
        "nix/pkgs/blaze-x86_64-linux/foo.patch",
        "nix/tests/model/Pull.tla",
        "nix/pkgs/pins.json",
        "nix/pkgs/lib/mk-pinned.nix",
        "nix/unknown-future.nix",
        "flake.nix",
        "flake.lock",
        ".github/workflows/nix.yml",
    ]
    non_nix_paths = ["scripts/check_pr.py", "docs/notes.md", "CHANGELOG.md", "tests/test_check_pr.py"]
    for path in nix_paths:
        flake_eval, names = check_pr.select_nix_checks([path], ROOT)
        assert flake_eval or names, f"skipped Nix path: {path}"
    for path in non_nix_paths:
        assert check_pr.select_nix_checks([path], ROOT) == (False, ()), path

    assert check_pr.select_nix_checks(["nix/pkgs/backpass.nix"], ROOT) == (False, ("backpass",))
    assert check_pr.select_nix_checks(["nix/pkgs/locks/npm/omp.json"], ROOT) == (False, ("omp",))
    assert check_pr.select_nix_checks(["nix/pkgs/locks/sgrep.Cargo.lock"], ROOT) == (False, ("sgrep",))
    assert check_pr.select_nix_checks(["nix/pkgs/blaze-x86_64-linux/foo.patch"], ROOT) == (
        False,
        ("blaze-offline", "blaze-patched"),
    )
    assert check_pr.select_nix_checks(["nix/system/memory-caps.nix"], ROOT) == (False, ("memory-caps",))
    assert check_pr.select_nix_checks(["nix/tests/nixos-vm.nix"], ROOT) == (False, ("nixos-host",))
    assert check_pr.select_nix_checks(["nix/pkgs/pins.json"], ROOT) == (True, ())
    assert check_pr.select_nix_checks(["flake.nix"], ROOT) == (True, ())
    assert check_pr.select_nix_checks([".github/workflows/nix.yml"], ROOT) == (True, ())
    assert check_pr.select_nix_checks(["nix/pkgs/removed.nix"], ROOT) == (True, ())


def test_select_test_commands_by_touched_paths(check_pr):
    commands = check_pr.test_commands(
        [
            "tests/test_ship.py",
            "blueprint/config/default.yml",
            "apps/imessage/relay.py",
            "tests/project-databases-smoke.sh",
            "apps/crewboard/src/lib.rs",
        ]
    )
    names = [name for name, *_ in commands]
    assert names == [
        "pytest",
        "config-token-suggestions",
        "config-herdr-patch",
        "config-smokes",
        "config-default",
        "config-container",
        "desk-tests",
        "runtime-smoke",
        "crewboard-build",
        "crewboard-test",
        "crewboard-clippy",
    ]
    pytest = commands[0][1]
    assert pytest[-1] == "tests/test_ship.py"
    assert not [name for name, argv, *_ in commands if "pytest" in argv and "--only-group" in argv]
    assert commands[6][2] == {"FM_DESK_SMOKE_STRICT": "1"}


def test_each_declared_ci_surface_selects_its_local_check(check_pr):
    cases = (
        ("tests/test_ship.py", "pytest"),
        ("blueprint/config/default.yml", "config-smokes"),
        ("tests/test_imessage_v2.py", "desk-tests"),
        ("tests/project-databases-smoke.sh", "runtime-smoke"),
        ("apps/crewboard/src/lib.rs", "crewboard-build"),
    )
    for path, expected in cases:
        assert expected in [name for name, *_ in check_pr.test_commands([path])]


def test_select_test_commands_skips_untouched_smokes(check_pr):
    commands = check_pr.test_commands(["docs/notes.md"])
    assert commands == []


def test_collect_gate_failures_bounded_all_subsets(check_pr):
    names = ("pr.d", "changelog", "ruff", "sentrux", "fallow", "ratchet", "nix-build")
    for outcomes in itertools.product((True, False), repeat=len(names)):
        results = [(n, None if ok else "failed") for n, ok in zip(names, outcomes, strict=True)]
        failures = check_pr.collect_gate_failures(results)
        expected_failed = [n for n, ok in zip(names, outcomes, strict=True) if not ok]
        assert (failures == []) == (not expected_failed)
        assert [line.partition(":")[0] for line in failures] == expected_failed


def test_pre_queue_reports_missing_prd_and_still_runs_other_checks(tmp_path, exec_bin_dir):
    repo = _init_pre_queue_repo(tmp_path)
    (repo / "app.py").write_text("x = 1\n")
    _git(repo, "add", "app.py")
    _git(repo, "commit", "-m", "feat(app): add x")
    log_path = tmp_path / "calls.jsonl"
    bin_dir = _tool_bin(exec_bin_dir, ("uv", "bun", "fallow", "ratchet", "nix"), log_path)
    res = _run_cli(repo, bin_dir, "--pre-queue", "--base", "base")
    assert res.returncode == 1
    assert "this commit adds no pr.d/**/*.md answers file." in res.stderr
    assert "[FAIL] pr.d" in res.stdout
    assert "[SKIP] nix" in res.stdout
    called = [entry["tool"] for entry in _read_log(log_path)]
    assert called == ["uv", "uv", "bun", "fallow", "ratchet"]


def test_pre_queue_runs_touched_nix_check_from_subdirectory(tmp_path, exec_bin_dir):
    repo = _init_pre_queue_repo(tmp_path)
    prd = repo / "pr.d/mem-cap.md"
    prd.parent.mkdir(parents=True)
    prd.write_text(VALID_PRD)
    (repo / "nix/system/memory-caps.nix").write_text("{ updated = true; }\n")
    sub = repo / "subdir"
    sub.mkdir()
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "fix(nix): tighten memory cap")
    log_path = tmp_path / "calls.jsonl"
    bin_dir = _tool_bin(exec_bin_dir, ("uv", "bun", "fallow", "ratchet", "nix"), log_path)
    res = _run_cli(sub, bin_dir, "--pre-queue", "--base", "base")
    assert res.returncode == 0, res.stderr
    assert "Pre-queue checks passed." in res.stdout
    calls = _read_log(log_path)
    assert all(Path(c["cwd"]) == repo for c in calls)
    nix_call = next(c for c in calls if c["tool"] == "nix")
    assert nix_call["argv"] == [
        "build",
        "--no-link",
        "--print-build-logs",
        ".#checks.x86_64-linux.memory-caps",
    ]


def test_pre_queue_fails_closed_on_missing_or_failing_tools(tmp_path, exec_bin_dir):
    repo = _init_pre_queue_repo(tmp_path)
    prd = repo / "pr.d/ok.md"
    prd.parent.mkdir(parents=True)
    prd.write_text(VALID_PRD)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "fix(ci): update check")
    log_path = tmp_path / "calls.jsonl"
    bin_dir = _tool_bin(
        exec_bin_dir,
        ("uv", "ratchet", "nix"),
        log_path,
        fail_map={"uv": "lint failed"},
    )
    res = _run_cli(repo, bin_dir, "--pre-queue", "--base", "base")
    assert res.returncode == 1
    assert "changelog: exited 1" in res.stderr
    assert "ruff: exited 1" in res.stderr
    assert "lint failed" in res.stderr
    assert "sentrux: command not found: bun" in res.stderr
    assert "fallow: command not found: fallow" in res.stderr


def test_pre_queue_argument_and_head_guards(tmp_path, exec_bin_dir):
    repo = _init_pre_queue_repo(tmp_path)
    _git(repo, "commit", "--allow-empty", "-m", "feat(ci): second")
    log_path = tmp_path / "calls.jsonl"
    bin_dir = _tool_bin(exec_bin_dir, ("uv", "bun", "fallow", "ratchet", "nix"), log_path)
    no_body = _run_cli(repo, bin_dir, "--base", "base")
    assert no_body.returncode == 2
    assert "body_file is required" in no_body.stderr
    wrong_head = _run_cli(repo, bin_dir, "--pre-queue", "--base", "base", "--head", "base")
    assert wrong_head.returncode == 1
    assert "check out base" in wrong_head.stderr
    ui_no_body = _run_cli(repo, bin_dir, "--pre-queue", "--base", "base", "--ui")
    assert ui_no_body.returncode == 1
    assert "--ui requires BODY_FILE" in ui_no_body.stderr


def test_run_command_check_fails_closed_on_timeout_and_oserror(check_pr, tmp_path):
    err = check_pr.run_command_check(
        "slow",
        [sys.executable, "-c", "import time; time.sleep(5)"],
        cwd=tmp_path,
        timeout=0.05,
    )
    assert err == "slow: timed out after 0.05s"
    non_exec = tmp_path / "not-executable"
    non_exec.write_text("#!/bin/sh\nexit 0\n")
    non_exec.chmod(0o644)
    os_err = check_pr.run_command_check("bad", [str(non_exec)], cwd=tmp_path)
    assert os_err is not None and os_err.startswith("bad: cannot run ")


def _branch_workflow():
    return yaml.safe_load((ROOT / ".github/workflows/branch.yml").read_text())


def _run_branch_step(repo, job, name, output):
    step = next(s for s in _branch_workflow()["jobs"][job]["steps"] if s.get("name") == name)
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
        cwd=repo,
        env={**os.environ, "GITHUB_OUTPUT": str(output)},
        capture_output=True,
        text=True,
        timeout=30,
    )


def _init_branch_repo(tmp_path):
    repo = _init_pre_queue_repo(tmp_path)
    for path in ("scripts/check_pr.py", ".github/PULL_REQUEST_TEMPLATE.md"):
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / path).read_bytes())
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: checker")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


def test_branch_workflow_fails_a_push_until_each_commit_answers(tmp_path):
    """Missing answers show red on the branch, before it joins a batch."""
    workflow = _branch_workflow()
    assert workflow[True] == {"push": {"branches": ["inf/**"]}}
    assert workflow["permissions"] == {"contents": "read"}
    assert not any("permissions" in job for job in workflow["jobs"].values())

    repo = _init_branch_repo(tmp_path)
    (repo / "app.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "feat(app): add x")
    step = ("answers", "Check each commit's answers file", tmp_path / "output")
    missing = _run_branch_step(repo, *step)
    assert missing.returncode == 1
    assert "feat(app): add x: this commit adds no pr.d/**/*.md answers file." in missing.stderr

    (repo / "pr.d").mkdir()
    (repo / "pr.d/x.md").write_text(VALID_PRD)
    _git(repo, "add", ".")
    _git(repo, "commit", "--amend", "--no-edit")
    answered = _run_branch_step(repo, *step)
    assert answered.returncode == 0, answered.stderr


def test_branch_workflow_runs_the_batch_ratchet_check():
    """A new suppression shows red on the branch, before it can hold a batch."""
    gate = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]["quality-gate"]
    batch = next(s for s in gate["steps"] if s.get("name") == "Ratchet check")["run"]
    steps = _branch_workflow()["jobs"]["ratchet"]["steps"]
    assert steps[0]["with"]["fetch-depth"] == 0
    assert steps[-1]["run"] == batch.replace('"$BASE_REF"', "origin/main")


@pytest.mark.parametrize(("path", "expected"), [
    ("scripts/ship.py", "true"),
    ("blueprint/config/default.yml", "true"),
    ("nix/pkgs/omp.nix", "true"),
    ("Dockerfile", "true"),
    ("docs/notes.md", "false"),
    ("nix/home/tools.nix", "false"),
])
def test_branch_workflow_selects_the_image_smoke_by_path(tmp_path, path, expected):
    """The image check runs on GitHub for every path the local gate ran it for."""
    repo = _init_branch_repo(tmp_path)
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("changed\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "chore: change")
    _git(repo, "commit", "--allow-empty", "-m", "chore: later")
    output = tmp_path / "output"
    result = _run_branch_step(repo, "changes", "Classify changed paths", output)
    assert result.returncode == 0, result.stderr
    assert output.read_text() == f"image={expected}\n"
