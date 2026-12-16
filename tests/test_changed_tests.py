"""Intent: plain pytest runs only tests touched by the change; shared files, no touched
tests, CI=true, and TEST_ALL=1 run everything; named test files stay targeted; xdist
workers reuse the controller's plan instead of recomputing (SCR-1161 / Crewship task).
"""

import os
import subprocess
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent


def _git(repo, *args):
    env = {
        k: v for k, v in os.environ.items() if not k.startswith(("GIT_AUTHOR_", "GIT_COMMITTER_"))
    }
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=repo,
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )


def _make_repo(tmp_path, extra_conftest=""):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / "pyproject.toml").write_text("[tool.pytest.ini_options]\ntestpaths = ['tests']\n")
    (repo / "pkg" / "__init__.py").write_text("")
    (repo / "pkg" / "a.py").write_text("VALUE = 1\n")
    (repo / "pkg" / "b.py").write_text("from pkg import a\nVALUE = a.VALUE\n")
    (repo / "pkg" / "c.py").write_text("VALUE = 3\n")
    (repo / "data.yaml").write_text("key: value\n")
    (repo / "tests" / "conftest.py").write_text(
        f"import sys\nsys.path.insert(0, {str(TESTS_DIR)!r})\n"
        "from changed_tests import (\n"
        "    pytest_collection_modifyitems,\n"
        "    pytest_configure_node,\n"
        "    pytest_report_header,\n"
        ")\n"
        f"{extra_conftest}\n"
    )
    (repo / "tests" / "test_a.py").write_text("from pkg import b\ndef test_a(): assert b.VALUE\n")
    (repo / "tests" / "test_c.py").write_text("from pkg import c\ndef test_c(): assert c.VALUE\n")
    (repo / "tests" / "test_data.py").write_text(
        "from pathlib import Path\n"
        "def test_data(): assert (Path(__file__).parents[1] / 'data.yaml').exists()\n"
    )
    _git(repo, "init", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "init")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


def _run_pytest(repo, *args, extra_env=None):
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("CI", "TEST_ALL", "CREWSHIP_TEST_SHARD", "PYTEST_XDIST_WORKER")
    }
    env["PYTHONPATH"] = str(repo)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-v", "-p", "no:cacheprovider", *args],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )


def _passed_tests(stdout):
    passed = []
    for line in stdout.splitlines():
        if "PASSED" in line and "::test_" in line:
            passed.extend(tok for tok in line.split() if "::test_" in tok)
    return sorted(passed)


def test_small_change_selects_only_touched_tests_plain_and_xdist(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / "pkg" / "a.py").write_text("VALUE = 2\n")

    plain = _run_pytest(repo)
    assert _passed_tests(plain.stdout) == ["tests/test_a.py::test_a"]
    assert "changed-only:" in plain.stdout

    xdist = _run_pytest(repo, "-n", "2")
    assert _passed_tests(xdist.stdout) == ["tests/test_a.py::test_a"]
    assert "changed-only:" in xdist.stdout

    (repo / "data.yaml").write_text("key: updated\n")
    with_data = _run_pytest(repo)
    assert _passed_tests(with_data.stdout) == [
        "tests/test_a.py::test_a",
        "tests/test_data.py::test_data",
    ]


def test_xdist_workers_use_controller_plan_without_recomputing(tmp_path):
    guard = (
        "import changed_tests\n"
        "def pytest_configure(config):\n"
        "    if hasattr(config, 'workerinput'):\n"
        "        assert 'changed_tests_plan' in config.workerinput\n"
        "        def _forbid(*_a, **_kw):\n"
        "            raise AssertionError('xdist worker must not recompute plan')\n"
        "        changed_tests.plan = _forbid\n"
    )
    repo = _make_repo(tmp_path, extra_conftest=guard)
    (repo / "pkg" / "a.py").write_text("VALUE = 2\n")

    res = _run_pytest(repo, "-n", "2")
    assert _passed_tests(res.stdout) == ["tests/test_a.py::test_a"]


def test_shared_file_change_runs_all(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\ntestpaths = ['tests']\n# changed\n"
    )

    res = _run_pytest(repo)
    assert _passed_tests(res.stdout) == [
        "tests/test_a.py::test_a",
        "tests/test_c.py::test_c",
        "tests/test_data.py::test_data",
    ]
    assert "shared file pyproject.toml changed" in res.stdout


def test_no_touched_test_runs_all(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / "NOTES.md").write_text("unrelated note\n")

    res = _run_pytest(repo)
    assert _passed_tests(res.stdout) == [
        "tests/test_a.py::test_a",
        "tests/test_c.py::test_c",
        "tests/test_data.py::test_data",
    ]
    assert "no collected test is touched" in res.stdout


def test_ci_and_test_all_run_all(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / "pkg" / "a.py").write_text("VALUE = 2\n")
    expected = [
        "tests/test_a.py::test_a",
        "tests/test_c.py::test_c",
        "tests/test_data.py::test_data",
    ]

    ci_res = _run_pytest(repo, extra_env={"CI": "true"})
    assert _passed_tests(ci_res.stdout) == expected
    assert "CI or TEST_ALL is set" in ci_res.stdout

    all_res = _run_pytest(repo, extra_env={"TEST_ALL": "1"})
    assert _passed_tests(all_res.stdout) == expected
    assert "CI or TEST_ALL is set" in all_res.stdout


def test_named_test_file_is_left_alone(tmp_path):
    repo = _make_repo(tmp_path)
    (repo / "pkg" / "a.py").write_text("VALUE = 2\n")

    res = _run_pytest(repo, "tests/test_c.py")
    assert _passed_tests(res.stdout) == ["tests/test_c.py::test_c"]
    assert "changed-only:" not in res.stdout
