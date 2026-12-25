"""blueprint/maintenance/ponytail-review: which agent runs the review, against stub omp and claude programs."""

import subprocess
from pathlib import Path

import pytest
from host_path import host_path

SCRIPT = Path(__file__).parents[1] / "blueprint/maintenance/ponytail-review"
NO_KEY = "error: No API key found for anthropic."


def stub(bin_dir: Path, name: str, out: str, rc: int) -> None:
    # Each stub logs its argv, so a test can tell which agent ran and with what model.
    # The review text goes in a quoted heredoc so backticks and quotes stay literal.
    path = bin_dir / name
    path.write_text(
        f'#!/bin/sh\ncat >/dev/null\necho "{name} $*" >> "$STUB_LOG"\n'
        f"cat <<'PONYTAIL_STUB_OUT'\n{out}\nPONYTAIL_STUB_OUT\nexit {rc}\n"
    )
    path.chmod(0o755)


@pytest.fixture
def env(tmp_path):
    plugin = tmp_path / "plugin"
    (plugin / "commands").mkdir(parents=True)
    (plugin / "skills/ponytail-review").mkdir(parents=True)
    (plugin / "commands/ponytail-review.toml").write_text('prompt = "Review this diff."\n')
    (plugin / "skills/ponytail-review/SKILL.md").write_text("Name what to cut.\n")
    (tmp_path / "bin").mkdir()
    return {
        "PATH": host_path(tmp_path / "bin"),
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "PONYTAIL_PLUGIN_DIR": str(plugin),
        "STUB_LOG": str(tmp_path / "log"),
    }


def run(env: dict, **extra) -> tuple[int, list[str]]:
    result = subprocess.run(
        [str(SCRIPT), "--stdin"],
        input="+x\n",
        env={**env, **extra},
        capture_output=True,
        text=True,
        timeout=20,
    )
    log = Path(env["STUB_LOG"])
    return result.returncode, log.read_text().splitlines() if log.exists() else []


def test_omp_runs_the_review_when_signed_in(env):
    bin_dir = Path(env["PATH"].split(":")[0])
    stub(bin_dir, "omp", "Looks good. Ship.", 0)
    stub(bin_dir, "claude", "Looks good. Ship.", 0)
    rc, calls = run(env)
    assert rc == 0
    assert [c.split()[0] for c in calls] == ["omp"]


def test_claude_takes_over_when_omp_has_no_sign_in(env):
    bin_dir = Path(env["PATH"].split(":")[0])
    stub(bin_dir, "omp", NO_KEY, 1)
    stub(bin_dir, "claude", "Looks good. Ship.", 0)
    rc, calls = run(env)
    assert rc == 0
    assert [c.split()[0] for c in calls] == ["omp", "claude"]
    assert "--model claude-sonnet-5 " in calls[1]
    assert "--tools Read,Grep,Glob" in calls[1]


def test_claude_runs_when_omp_is_missing(env):
    bin_dir = Path(env["PATH"].split(":")[0])
    stub(bin_dir, "claude", "1) `a.py:L3:` delete: dead flag.", 0)
    rc, calls = run(env)
    assert rc == 2
    assert [c.split()[0] for c in calls] == ["claude"]


def test_forced_omp_never_falls_back(env):
    bin_dir = Path(env["PATH"].split(":")[0])
    stub(bin_dir, "omp", NO_KEY, 1)
    stub(bin_dir, "claude", "Looks good. Ship.", 0)
    rc, calls = run(env, PONYTAIL_REVIEW_AGENT="omp")
    assert rc == 1
    assert [c.split()[0] for c in calls] == ["omp"]


def test_no_agent_is_a_failure_not_a_pass(env):
    rc, calls = run(env)
    assert rc == 1
    assert calls == []


def test_unknown_agent_is_refused(env):
    rc, _ = run(env, PONYTAIL_REVIEW_AGENT="codex")
    assert rc == 1


def test_omp_failure_other_than_sign_in_does_not_switch(env):
    bin_dir = Path(env["PATH"].split(":")[0])
    stub(bin_dir, "omp", "Tool failed.", 1)
    stub(bin_dir, "claude", "Looks good. Ship.", 0)
    rc, calls = run(env)
    assert rc == 1
    assert [c.split()[0] for c in calls] == ["omp"]


def test_backtick_led_note_is_not_a_finding(env):
    bin_dir = Path(env["PATH"].split(":")[0])
    stub(
        bin_dir,
        "omp",
        "`buffer_offset` is set once at setup.\n\nVerdict: Looks good. Ship.",
        0,
    )
    rc, calls = run(env)
    assert rc == 0
    assert [c.split()[0] for c in calls] == ["omp"]


def test_backtick_led_file_line_finding_still_blocks_a_ship_verdict(env):
    bin_dir = Path(env["PATH"].split(":")[0])
    stub(bin_dir, "omp", "`a.py:L3:` delete: dead flag.\nVerdict: Looks good. Ship.", 0)
    rc, _ = run(env)
    assert rc == 2
