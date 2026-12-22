"""blueprint/config/ratchet-omp.ts, run under bun: which commands count as `ratchet approve`."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from host_path import host_path

ROOT = Path(__file__).parents[1]

BUN = shutil.which("bun")
pytestmark = pytest.mark.skipif(not BUN, reason="needs bun")

# A stand-in for the ratchet binary: `git push` asks, `approve` records its arguments.
FAKE_RATCHET = """#!/bin/sh
case "$1" in
hook) if grep -q 'git push' ; then printf '%s' '{"hookSpecificOutput":{"permissionDecision":"ask","permissionDecisionReason":"r\\n  rule"}}'; fi ;;
try) printf '%s' '{"decision":"ask","findings":[{"level":"ask","rule_id":"R1","observed":"git push origin main","waived":false}]}' ;;
approve) echo "$@" >> "$HOME/approvals" ;;
esac
"""

PUSH = "git push origin main"
SCRIPT = """
import ext from {ext};
let h;
ext({{ zod: {{ object: () => 0, array: () => 0, string: () => ({{ optional: () => 0 }}) }}, registerTool() {{}}, getActiveTools: () => [], on: (e, f) => {{ if (e === "tool_call") h = f; }} }});
const ctx = {{ cwd: "/", sessionManager: {{ getSessionId: () => {session} }} }};
const out = [];
for (const command of {commands}) {{
  const r = await h({{ toolName: "bash", input: {{ command }} }}, ctx);
  out.push(r ?? null);
}}
console.log(JSON.stringify(out));
"""


def run(home: Path, commands: list[str], session: str = "s1") -> list:
    (home / ".local/bin").mkdir(parents=True, exist_ok=True)
    fake = home / ".local/bin/ratchet"
    fake.write_text(FAKE_RATCHET)
    fake.chmod(0o755)
    (home / ".config/ratchet-host").mkdir(parents=True, exist_ok=True)
    code = SCRIPT.format(
        ext=json.dumps(str(ROOT / "blueprint/config/ratchet-omp.ts")),
        session=json.dumps(session),
        commands=json.dumps(commands),
    )
    out = subprocess.run(
        [BUN, "-e", code],
        capture_output=True,
        text=True,
        timeout=60,
        env={"HOME": str(home), "PATH": host_path()},
    )
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def approved(home: Path, approve: str) -> tuple[str, str]:
    """Run PUSH, then `approve`; execute the command the hook hands to bash."""
    results = run(home, [PUSH, approve])
    assert results[0]["block"] is True
    command = results[1]["input"]["command"]
    shown = subprocess.run(
        ["sh", "-c", command],
        capture_output=True,
        text=True,
        check=True,
        env={"HOME": str(home), "PATH": host_path()},
    ).stdout
    stored = (home / "approvals").read_text()
    (home / "approvals").unlink()
    return command, shown + stored


def test_plain_approve_stores_the_pending_call(tmp_path):
    _, stored = approved(tmp_path, "ratchet approve")
    assert stored == "approve --rule R1 -- git push origin main\n"


@pytest.mark.parametrize(
    "approve, suffix",
    [
        ("ratchet approve --ttl 2m --uses 1 -- 'git push origin main'", ""),
        ("ratchet approve | tail -3", " | tail -3"),
        ("ratchet approve --ttl 2m --uses 1 -- 'git push origin main' | tail -3", " | tail -3"),
        ("ratchet approve 2>&1 | head -n 5", " 2>&1 | head -n 5"),
    ],
)
def test_args_and_output_pipe_store_the_same_approval(tmp_path, approve, suffix):
    command, stored = approved(tmp_path, approve)
    assert command.endswith(suffix)
    assert stored == "approve --rule R1 -- git push origin main\n"


@pytest.mark.parametrize(
    "command",
    [
        "ratchet approve; rm -rf x",
        "ratchet approve && id",
        "ratchet approve | sh",
        "ratchet approve | tail -3 | sh",
        "ratchet approve $(id)",
        "ratchet approve `id`",
        "ratchet approve > /tmp/x",
        "ratchet approvex",
        "echo ratchet approve",
    ],
)
def test_other_commands_are_not_approves(tmp_path, command):
    results = run(tmp_path, [PUSH, command])
    assert results[1] is None or "input" not in results[1]
    assert not (tmp_path / "approvals").exists()


def test_only_the_session_with_the_ask_approves(tmp_path):
    assert run(tmp_path, ["ratchet approve | tail -3"])[0] == {
        "block": True,
        "reason": "Ratchet has no pending ask in this session.",
    }
