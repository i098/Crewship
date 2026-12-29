"""Tests for blueprint/maintenance/ponytail-review JSON verdict schema and backend adapter."""

from __future__ import annotations

import io
import itertools
import json
import subprocess
import sys
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import jsonschema
import pytest
from host_path import host_path

SCRIPT = Path(__file__).parents[1] / "blueprint/maintenance/ponytail-review"
NO_KEY = "[Fatal Error] Error: No API key found for anthropic."
NOT_LOGGED_IN = json.dumps(
    {
        "type": "result",
        "subtype": "success",
        "is_error": True,
        "terminal_reason": "api_error",
        "api_error_status": None,
        "api_error": "no_credential",
        "result": "Not logged in · Please run /login",
    }
)


def load_module():
    loader = SourceFileLoader("ponytail_review_mod", str(SCRIPT))
    spec = spec_from_loader(loader.name, loader)
    assert spec is not None
    module = module_from_spec(spec)
    sys.modules[loader.name] = module
    loader.exec_module(module)
    return module


MOD = load_module()


def verdict_payload(
    verdict: str = "ship",
    findings: list[dict] | None = None,
    net_lines: int | None = None,
    summary: str = "Simplifies the helper.",
    not_checked: str | None = None,
) -> dict:
    return {
        "summary": summary,
        "verdict": verdict,
        "findings": [] if findings is None else findings,
        "net_lines": net_lines,
        "not_checked": not_checked,
    }


def omp_yield_stdout(data: object, *, is_error: bool = False, status: str = "success") -> str:
    events = [
        {"type": "session", "id": "sess-1"},
        {
            "type": "tool_execution_end",
            "toolName": "yield",
            "isError": is_error,
            "result": {"details": {"status": status, "data": data}},
        },
        {"type": "message_end", "message": {"role": "assistant", "stopReason": "stop"}},
    ]
    return "\n".join(json.dumps(event) for event in events)


def claude_result_stdout(structured_output: object, **extra: object) -> str:
    payload = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "structured_output": structured_output,
        **extra,
    }
    return json.dumps(payload)


def stub(bin_dir: Path, name: str, out: str, rc: int, err: str = "") -> None:
    path = bin_dir / name
    path.write_text(
        f'#!/bin/sh\ncat >"$STUB_LOG.prompt"\necho "{name} $*" >> "$STUB_LOG"\n'
        f"cat <<'PONYTAIL_STUB_OUT'\n{out}\nPONYTAIL_STUB_OUT\n"
        f"cat <<'PONYTAIL_STUB_ERR' >&2\n{err}\nPONYTAIL_STUB_ERR\n"
        f"exit {rc}\n"
    )
    path.chmod(0o755)


@pytest.fixture
def env(tmp_path):
    plugin = tmp_path / "plugin"
    (plugin / "commands").mkdir(parents=True)
    (plugin / "skills/ponytail-review").mkdir(parents=True)
    (plugin / "commands/ponytail-review.toml").write_text(
        'prompt = """\nReview this diff.\nKeep it lean.\n"""\n'
    )
    (plugin / "skills/ponytail-review/SKILL.md").write_text("Name what to cut.\n")
    (tmp_path / "bin").mkdir()
    return {
        "PATH": host_path(tmp_path / "bin"),
        "HOME": str(tmp_path),
        "TMPDIR": str(tmp_path),
        "PONYTAIL_PLUGIN_DIR": str(plugin),
        "STUB_LOG": str(tmp_path / "log"),
    }


def run_cli(env: dict, args: list[str] | None = None, stdin: str = "+x\n", **extra):
    result = subprocess.run(
        [str(SCRIPT), *(["--stdin"] if args is None else args)],
        input=stdin,
        env={**env, **extra},
        capture_output=True,
        text=True,
        timeout=20,
    )
    log = Path(env["STUB_LOG"])
    calls = log.read_text().splitlines() if log.exists() else []
    return result, calls


def test_verdict_schema_is_valid_draft_2020_12():
    jsonschema.Draft202012Validator.check_schema(MOD.VERDICT_SCHEMA)


def test_omp_runs_json_schema_review_when_signed_in(env):
    bin_dir = Path(env["PATH"].split(":")[0])
    stub(bin_dir, "omp", omp_yield_stdout(verdict_payload()), 0)
    stub(bin_dir, "claude", claude_result_stdout(verdict_payload()), 0)
    result, calls = run_cli(env)
    assert result.returncode == 0
    assert [c.split()[0] for c in calls] == ["omp"]
    assert "--mode json" in calls[0]
    assert "--output-schema " in calls[0]
    assert "--output-schema-mode strict" in calls[0]
    assert "What this change does: Simplifies the helper." in result.stdout
    assert "Verdict: Ship." in result.stdout


@pytest.mark.parametrize(
    ("omp_out", "omp_err"),
    [
        ("", NO_KEY),
        (json.dumps({"type": "session"}), "Not logged in"),
        (
            json.dumps(
                {
                    "type": "message_end",
                    "message": {
                        "role": "assistant",
                        "stopReason": "error",
                        "errorStatus": 401,
                        "errorMessage": "Unauthorized",
                    },
                }
            ),
            "",
        ),
        (json.dumps({"type": "session"}) + "\n" + NO_KEY, ""),
    ],
)
def test_claude_takes_over_when_omp_has_no_auth(env, omp_out, omp_err):
    bin_dir = Path(env["PATH"].split(":")[0])
    stub(bin_dir, "omp", omp_out, 1, err=omp_err)
    stub(bin_dir, "claude", claude_result_stdout(verdict_payload()), 0)
    result, calls = run_cli(env)
    assert result.returncode == 0
    assert [c.split()[0] for c in calls] == ["omp", "claude"]
    assert "--model claude-sonnet-5 " in calls[1]
    assert "--output-format json" in calls[1]
    assert "--json-schema " in calls[1]
    assert "--tools Read,Grep,Glob" in calls[1]


def test_claude_runs_when_omp_is_missing_and_reports_findings(env):
    bin_dir = Path(env["PATH"].split(":")[0])
    finding = {
        "file": "a.py",
        "lines": "L3",
        "severity": "should_fix",
        "summary": "Delete dead flag.",
    }
    stub(
        bin_dir,
        "claude",
        claude_result_stdout(verdict_payload("findings", [finding], -2)),
        0,
    )
    result, calls = run_cli(env)
    assert result.returncode == 2
    assert [c.split()[0] for c in calls] == ["claude"]
    assert "a.py:L3" in result.stdout
    assert "Lean: -2 lines possible." in result.stdout
    assert "do not run another round" in result.stderr


def test_forced_omp_never_falls_back_and_keeps_auth_reason(env):
    bin_dir = Path(env["PATH"].split(":")[0])
    stub(bin_dir, "omp", "", 1, err=NO_KEY)
    stub(bin_dir, "claude", claude_result_stdout(verdict_payload()), 0)
    result, calls = run_cli(env, PONYTAIL_REVIEW_AGENT="omp")
    assert result.returncode == 1
    assert [c.split()[0] for c in calls] == ["omp"]
    assert "No API key found" in result.stderr


def test_claude_no_credential_envelope_preserves_not_logged_in(env):
    bin_dir = Path(env["PATH"].split(":")[0])
    stub(bin_dir, "claude", NOT_LOGGED_IN, 1)
    result, calls = run_cli(env, PONYTAIL_REVIEW_AGENT="claude")
    assert result.returncode == 1
    assert [c.split()[0] for c in calls] == ["claude"]
    assert "Not logged in" in result.stderr


def test_no_agent_unknown_agent_and_bad_retries_fail_closed(env):
    result, calls = run_cli(env)
    assert result.returncode == 1
    assert calls == []
    result, _ = run_cli(env, PONYTAIL_REVIEW_AGENT="codex")
    assert result.returncode == 1
    result, _ = run_cli(env, PONYTAIL_REVIEW_RETRIES="0")
    assert result.returncode == 1
    result, _ = run_cli(env, PONYTAIL_REVIEW_RETRIES="abc")
    assert result.returncode == 1


@pytest.mark.parametrize(
    ("omp_out", "omp_rc", "omp_err"),
    [
        ("Looks good. Ship.", 0, ""),
        (omp_yield_stdout(verdict_payload(), is_error=True), 0, ""),
        (omp_yield_stdout(verdict_payload(), status="aborted"), 0, ""),
        (omp_yield_stdout({"verdict": "ship"}), 0, ""),
        ("", 1, "Tool failed."),
        (
            json.dumps(
                {
                    "type": "message_end",
                    "message": {
                        "role": "assistant",
                        "stopReason": "error",
                        "errorMessage": "Declined under usage policy.",
                    },
                }
            ),
            1,
            "",
        ),
    ],
)
def test_non_auth_omp_failures_never_fall_back(env, omp_out, omp_rc, omp_err):
    bin_dir = Path(env["PATH"].split(":")[0])
    stub(bin_dir, "omp", omp_out, omp_rc, err=omp_err)
    stub(bin_dir, "claude", claude_result_stdout(verdict_payload()), 0)
    result, calls = run_cli(env)
    assert result.returncode == 1
    assert [c.split()[0] for c in calls] == ["omp"]


def test_claude_refusal_and_missing_structured_output_fail_closed(env):
    bin_dir = Path(env["PATH"].split(":")[0])
    stub(
        bin_dir,
        "claude",
        json.dumps(
            {
                "type": "result",
                "is_error": False,
                "stop_reason": "refusal",
                "result": "I cannot review this.",
            }
        ),
        0,
    )
    result, _ = run_cli(env, PONYTAIL_REVIEW_AGENT="claude")
    assert result.returncode == 1
    assert "refused" in result.stderr

    stub(
        bin_dir,
        "claude",
        json.dumps({"type": "result", "is_error": False, "result": "Looks good. Ship."}),
        0,
    )
    result, _ = run_cli(env, PONYTAIL_REVIEW_AGENT="claude")
    assert result.returncode == 1


def test_usage_empty_diff_missing_plugin_and_help(env, tmp_path):
    result, _ = run_cli(env, args=["--help"])
    assert result.returncode == 0
    assert "EXIT CODES" in result.stdout

    result, _ = run_cli(env, stdin="   \n")
    assert result.returncode == 1

    result, _ = run_cli(env, args=["--unknown"])
    assert result.returncode == 1

    result, _ = run_cli(env, args=["--stdin", "extra"])
    assert result.returncode == 1

    empty_plugin = tmp_path / "empty-plugin"
    empty_plugin.mkdir()
    result, _ = run_cli(env, PONYTAIL_PLUGIN_DIR=str(empty_plugin))
    assert result.returncode == 1


def test_base_ref_diff_mode_runs_against_git_repo(env, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "app.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "app.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    (repo / "app.py").write_text("x = 2\n")
    subprocess.run(["git", "commit", "-q", "-am", "change"], cwd=repo, check=True)

    bin_dir = Path(env["PATH"].split(":")[0])
    stub(bin_dir, "omp", omp_yield_stdout(verdict_payload()), 0)
    result = subprocess.run(
        [str(SCRIPT), "HEAD~1"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0
    assert "Verdict: Ship." in result.stdout


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux procfs")
def test_review_budget_rejects_a_short_timeout_before_launch(env, tmp_path):
    stub(tmp_path / "bin", "omp", omp_yield_stdout(verdict_payload()), 0)
    result = subprocess.run(
        ["timeout", "-k", "5", "240s", SCRIPT, "--stdin"],
        env=env, input="-limit = 4\n+limit = 2\n", capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 1 and not result.stdout
    assert "not started" in result.stderr and "seconds left" in result.stderr
    assert not Path(env["STUB_LOG"]).exists()


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux control groups and procfs")
def test_review_budget_checks_both_limits_before_spending_a_round(env, tmp_path, monkeypatch, capsys):
    stub(tmp_path / "bin", "omp", omp_yield_stdout(verdict_payload()), 0)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    patches = SCRIPT.parents[1] / "patches/firstmate"
    log = Path(env["STUB_LOG"])
    for prefix, mib, seconds in [("0001", 896, 600), ("0006", 960, 720)]:
        patch = next(patches.glob(f"{prefix}-*.patch")).read_text()
        for mem, wall in itertools.product((-1, 0, 1), repeat=2):
            monkeypatch.setattr(MOD, "memory_limits", lambda: [mib + mem, 4096])
            monkeypatch.setattr(MOD, "timeout_limits", lambda: [3600, seconds + wall])
            monkeypatch.setattr(sys, "stdin", io.StringIO(patch))
            rc = MOD.main(["--stdin"])
            output = capsys.readouterr()
            if mem < 0 or wall < 0:
                assert rc == 1 and not log.exists() and not output.out
                assert "not started" in output.err and f"{mib} MiB" in output.err
                assert f"{seconds} seconds" in output.err
            else:
                assert rc == 0 and len(log.read_text().splitlines()) == 1
                log.unlink()


@pytest.fixture
def scheduler(env, tmp_path):
    load = tmp_path / "bin/infinitary-load-axi"
    load.write_text(
        '#!/bin/sh\nif [ "$#" = 0 ]; then echo "$LISTING"; exit; fi\n'
        'echo "$1 $4 $5" >> "$STUB_LOG"\nshift 6\n'
        'INFINITARY_LOAD_HOLD=held exec "$@"\n'
    )
    load.chmod(0o755)
    stub(tmp_path / "bin", "omp", omp_yield_stdout(verdict_payload()), 0)
    return {**env, "LISTING": "  held,00000001,2,1006632960,running,0,1444,1438"}


@pytest.mark.parametrize("listing", ["  held,00000001,1,67108864,running,0,1231,1226", ""])
def test_review_budget_refuses_small_or_unreadable_hold(scheduler, listing):
    result, calls = run_cli(scheduler, INFINITARY_LOAD_HOLD="held", LISTING=listing)
    assert result.returncode == 1 and not result.stdout and not calls
    assert "not started" in result.stderr and "960 MiB" in result.stderr
    assert ("64 MiB reserved" if listing else "cannot read reservation") in result.stderr


def test_review_budget_reserves_once_and_keeps_stdin(scheduler, tmp_path):
    patch = "-limit = 4\n+limit = 2\n"
    result, calls = run_cli(scheduler, stdin=patch)
    assert result.returncode == 0 and "Verdict: Ship." in result.stdout
    assert calls[0] == "run --memory-mib 960" and len(calls) == 2
    assert (tmp_path / "log.prompt").read_text().count(patch) == 1


@pytest.mark.parametrize(
    ("stop", "cause"),
    [
        ("exit 124", "time limit"),
        ("exit 137", "SIGKILL (possible memory limit)"),
        ("exit 143", "external stop (SIGTERM)"),
        ("kill -KILL $$", "SIGKILL (possible memory limit)"),
        ("kill -TERM $$", "external stop (SIGTERM)"),
        ("kill -TERM $PPID", "external stop (SIGTERM)"),
        ("kill -ALRM $PPID", "time limit"),
    ],
)
def test_review_limit_stops_never_retry_or_print_a_verdict(env, tmp_path, stop, cause):
    agent = tmp_path / "bin/omp"
    agent.write_text(
        '#!/bin/sh\ncat >/dev/null\necho omp >> "$STUB_LOG"\n'
        f"echo '{omp_yield_stdout(verdict_payload())}'\necho '{NO_KEY}' >&2\n{stop}\n"
    )
    agent.chmod(0o755)
    stub(tmp_path / "bin", "claude", claude_result_stdout(verdict_payload()), 0)
    result, calls = run_cli(env)
    assert result.returncode == 1 and calls == ["omp"]
    assert f"{cause}: no verdict" in result.stderr and not result.stdout


def test_parse_helpers_edge_cases():
    assert MOD.parse_claude_output(0, "[]", "").status == "error"
    assert MOD.parse_claude_output(0, "not json", "").status == "error"
    assert (
        MOD.parse_claude_output(
            0, json.dumps({"type": "result", "is_error": True, "api_error_status": 502}), ""
        ).status
        == "retryable"
    )
    assert MOD.classify_error("Request declined: rate limit 429") == "refusal"
    assert MOD.classify_error("Not logged in - HTTP 500") == "no_auth"
    assert MOD.classify_error("HTTP 503", http_status=503) == "retryable"
    assert MOD.classify_error("Unauthorized", http_status=401) == "no_auth"
    assert (
        MOD.parse_omp_output(
            0,
            omp_yield_stdout(verdict_payload())
            + "\n"
            + json.dumps(
                {
                    "type": "agent_end",
                    "messages": [
                        {"role": "assistant", "stopReason": "error", "errorStatus": 429}
                    ],
                }
            ),
            "",
        ).status
        == "retryable"
    )


def test_bounded_verdict_validator_matches_jsonschema_and_exit_rule():
    """Bounded check: schema agreement and exit rule over 160 verdict payloads and 5 statuses."""
    validator = jsonschema.Draft202012Validator(MOD.VERDICT_SCHEMA)
    finding = {
        "file": "a.py",
        "lines": "L10",
        "severity": "must_fix",
        "summary": "Fix edge case.",
    }
    cases = list(
        itertools.product(
            ["ship", "findings"],
            [[], [finding]],
            [None, 0, 3, -1, -4],
            [None, "Live model."],
            ["valid", "missing_key", "extra_key", "bool_net_lines"],
        )
    )
    assert len(cases) == 160
    for verdict, findings, net_lines, not_checked, shape in cases:
        payload = verdict_payload(verdict, findings, net_lines, not_checked=not_checked)
        if shape == "missing_key":
            del payload["not_checked"]
        elif shape == "extra_key":
            payload["extra"] = 1
        elif shape == "bool_net_lines":
            payload["net_lines"] = True
        js_valid = validator.is_valid(payload)
        mod_errors = MOD.validate_verdict(payload)
        assert (not mod_errors) == js_valid, (payload, mod_errors, js_valid)
        if js_valid:
            expected = (
                0
                if verdict == "ship"
                and not findings
                and (net_lines is None or net_lines >= 0)
                else 2
            )
            assert MOD.classify_verdict(payload) == expected, payload

    for extra_bad in [
        None,
        [],
        "ship",
        verdict_payload(summary=""),
        verdict_payload(verdict="maybe"),
        verdict_payload(net_lines=1.5),
        verdict_payload(not_checked=123),
        verdict_payload(findings=["bad"]),
        verdict_payload(findings=[{**finding, "severity": "low"}]),
        verdict_payload(findings=[{**finding, "file": ""}]),
    ]:
        assert not validator.is_valid(extra_bad)
        assert MOD.validate_verdict(extra_bad)


def test_bounded_backend_adapter_fallback_and_retry_matrix():
    """Bounded check: all 600 combinations of override, availability, outcomes, and retries."""
    statuses = ("ok", "no_auth", "retryable", "refusal", "error")
    combos = list(
        itertools.product(
            ("", "omp", "claude"),
            (False, True),
            (False, True),
            statuses,
            statuses,
            (1, 2),
        )
    )
    assert len(combos) == 600
    for override, has_omp, has_claude, omp_status, claude_status, retries in combos:
        calls: list[str] = []
        sleeps: list[float] = []
        available = {"omp": has_omp, "claude": has_claude}
        outcomes = {"omp": omp_status, "claude": claude_status}

        def which(name: str) -> str | None:
            return f"/bin/{name}" if available.get(name) else None

        def runner(agent: str, prompt: str, model: str, repo: str):
            calls.append(agent)
            return MOD.BackendResult(outcomes[agent], payload=verdict_payload(), detail="d")

        final_agent, result = MOD.run_review(
            override,
            "prompt",
            MOD.DEFAULT_MODEL,
            "/repo",
            retries,
            which=which,
            runner=runner,
            sleeper=sleeps.append,
        )

        initial = override if override else ("omp" if has_omp else "claude")
        if not available[initial]:
            assert calls == []
            assert sleeps == []
            assert result.status == "error"
            continue

        expected_fallback = (
            override == "" and initial == "omp" and has_claude and omp_status == "no_auth"
        )
        expected_calls: list[str] = []
        expected_sleeps: list[float] = []
        first_count = retries if outcomes[initial] == "retryable" else 1
        expected_calls.extend([initial] * first_count)
        expected_sleeps.extend(
            MOD.RETRY_STEP_SECONDS * step for step in range(1, first_count)
        )
        if expected_fallback:
            second_count = retries if claude_status == "retryable" else 1
            expected_calls.extend(["claude"] * second_count)
            expected_sleeps.extend(
                MOD.RETRY_STEP_SECONDS * step for step in range(1, second_count)
            )
            assert final_agent == "claude"
            assert result.status == claude_status
        else:
            assert final_agent == initial
            assert result.status == outcomes[initial]

        assert calls == expected_calls, (
            override,
            has_omp,
            has_claude,
            omp_status,
            claude_status,
            retries,
            calls,
            expected_calls,
        )
        assert sleeps == expected_sleeps
