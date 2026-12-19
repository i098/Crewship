import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "test-affected"


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


def _mode(repo):
    fake = repo.parent / (repo.name + "-bin")
    fake.mkdir(exist_ok=True)
    (fake / "cf-sandbox").write_text(
        '#!/bin/sh\nfor a; do case $a in --testmon*|tests*|test) printf "%s " "$a";; esac; done; echo\n'
    )
    (fake / "cf-sandbox").chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{fake}:{os.environ['PATH']}",
        "CF_TESTMON_DIR": str(repo.parent / (repo.name + "-tm")),
    }
    out = subprocess.run(
        [str(SCRIPT)], cwd=repo, env=env, check=True, capture_output=True, text=True
    )
    return [line.strip() for line in out.stdout.splitlines()]


def _repo(tmp_path):
    _git(tmp_path, "init", "-b", "main")
    (tmp_path / "a.py").write_text("x = 1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "base")
    _git(tmp_path, "checkout", "-b", "work")
    return tmp_path


def test_python_only_change_selects(tmp_path):
    repo = _repo(tmp_path)
    (repo / "a.py").write_text("x = 2\n")
    assert _mode(repo) == ["--testmon tests"]


def test_untracked_non_python_file_runs_everything(tmp_path):
    repo = _repo(tmp_path)
    (repo / "a.py").write_text("x = 2\n")
    (repo / "play.yml").write_text("- hosts: all\n")
    assert _mode(repo) == ["--testmon-noselect tests"]


def test_committed_non_python_change_runs_everything(tmp_path):
    repo = _repo(tmp_path)
    (repo / "run.sh").write_text("true\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "sh")
    assert _mode(repo) == ["--testmon-noselect tests"]


def test_unknown_merge_base_runs_everything(tmp_path):
    _git(tmp_path, "init", "-b", "feature")
    (tmp_path / "a.py").write_text("x = 1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-m", "base")
    assert _mode(tmp_path) == ["--testmon-noselect tests"]


def test_git_failure_runs_everything(tmp_path):
    repo = _repo(tmp_path)
    (repo / "a.py").write_text("x = 2\n")
    (repo / ".git" / "index").write_text("corrupt")
    assert _mode(repo) == ["--testmon-noselect tests"]


def test_without_cf_sandbox_on_path_the_checkout_copy_runs(tmp_path):
    """A NixOS host has no cf-sandbox on PATH; the validation step still runs pytest in the sandbox."""
    repo = _repo(tmp_path)
    copy = repo / "blueprint" / "maintenance" / "cf-sandbox"
    copy.parent.mkdir(parents=True)
    copy.write_text('#!/bin/sh\necho "checkout copy: $*"\n')
    copy.chmod(0o755)
    path = os.pathsep.join(
        d for d in os.environ["PATH"].split(os.pathsep) if not (Path(d) / "cf-sandbox").exists()
    )
    env = {**os.environ, "PATH": path, "CF_TESTMON_DIR": str(tmp_path / "tm")}
    out = subprocess.run([str(SCRIPT)], cwd=repo, env=env, capture_output=True, text=True)
    assert out.returncode == 0, out.stderr
    assert out.stdout.startswith("checkout copy: -- uv run pytest "), out.stdout


def test_default_data_dir_is_per_checkout(tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "cf-sandbox").write_text('#!/bin/sh\necho "$TESTMON_DATAFILE"\n')
    (fake / "cf-sandbox").chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "CF_TESTMON_DIR"}
    env |= {"PATH": f"{fake}:{os.environ['PATH']}", "HOME": str(tmp_path / "home")}
    files = []
    for name in ("one", "two"):
        (tmp_path / name).mkdir()
        repo = _repo(tmp_path / name)
        out = subprocess.run(
            [str(SCRIPT)], cwd=repo, env=env, check=True, capture_output=True, text=True
        )
        files.append(out.stdout.strip())
    assert files[0] != files[1]
    assert all(f.startswith(str(tmp_path / "home")) for f in files)


def test_stale_own_data_dir_survives_and_is_seeded(tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "cf-sandbox").write_text('#!/bin/sh\necho "$TESTMON_DATAFILE"\n')
    (fake / "cf-sandbox").chmod(0o755)
    home = tmp_path / "home"
    env = {k: v for k, v in os.environ.items() if k != "CF_TESTMON_DIR"}
    env |= {"PATH": f"{fake}:{os.environ['PATH']}", "HOME": str(home)}
    repo = _repo(tmp_path)
    run = lambda: subprocess.run(  # noqa: E731
        [str(SCRIPT)], cwd=repo, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()
    datafile = Path(run())
    cache = home / ".cache" / "crewship-testmon"
    (cache / "seed").write_text("seed")
    datafile.unlink(missing_ok=True)
    subprocess.run(["touch", "-d", "20 days ago", str(datafile.parent)], check=True)
    assert Path(run()) == datafile
    assert datafile.parent.is_dir()
    assert datafile.read_text() == "seed"


@pytest.mark.parametrize(("exit_code", "published"), [(0, True), (1, False), (137, False)])
def test_seed_published_only_after_successful_run(tmp_path, exit_code, published):
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "cf-sandbox").write_text(
        f'#!/bin/sh\necho db > "$TESTMON_DATAFILE"\nexit {exit_code}\n'
    )
    (fake / "cf-sandbox").chmod(0o755)
    home = tmp_path / "home"
    env = {k: v for k, v in os.environ.items() if k != "CF_TESTMON_DIR"}
    env |= {"PATH": f"{fake}:{os.environ['PATH']}", "HOME": str(home)}
    proc = subprocess.run([str(SCRIPT)], cwd=_repo(tmp_path), env=env)
    assert proc.returncode == exit_code
    assert (home / ".cache" / "crewship-testmon" / "seed").exists() is published


@pytest.mark.parametrize(
    ("path", "runs"),
    [
        ("changelog.d/1.fixed.md", ["--testmon tests"]),
        ("docs/features.md", ["--testmon-noselect tests"]),
        ("README.md", ["--testmon-noselect tests"]),
        ("tests/rules/x.md", ["--testmon-noselect tests"]),
        (
            "apps/imessage/bridge.ts",
            ["--testmon tests", "--testmon-noselect tests/test_imessage*.py", "test"],
        ),
        ("scripts/x.sh", ["--testmon-noselect tests"]),
        ("Makefile apps/imessage/bridge.ts", ["--testmon-noselect tests", "test"]),
    ],
)
def test_path_maps_to_suite(tmp_path, path, runs):
    repo = _repo(tmp_path)
    for name in path.split():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text("x\n")
    assert _mode(repo) == runs


def test_timeout_scale_applies_once(tmp_path):
    code = (
        "import sys, time, subprocess; sys.path.insert(0, 'tests'); import conftest\n"
        "p = subprocess.Popen(['sleep', '2']); p.communicate(timeout=1)\n"
        "t = time.time()\n"
        "try:\n    subprocess.run(['sleep', '20'], timeout=1)\nexcept subprocess.TimeoutExpired:\n    print(time.time() - t)\n"
    )
    env = os.environ | {"CREWSHIP_TEST_TIMEOUT_SCALE": "3"}
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=SCRIPT.parent.parent,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert 2.5 < float(out.stdout) < 6, out
