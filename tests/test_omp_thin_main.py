"""blueprint/config/omp-thin-main.ts, run under bun: what the primary session may do itself."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]

pytestmark = pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")

SCRIPT = """
import ext from {ext};
const handlers = {{}};
let command;
const notices = [], sent = [];
ext({{
  on: (e, h) => (handlers[e] = h),
  registerCommand: (_name, c) => (command = c),
  sendUserMessage: (t) => sent.push(t),
}});
const ctx = {{ cwd: {cwd}, hasUI: true, agent: {agent}, ui: {{ notify: (m) => notices.push(m) }} }};
const results = [];
for (const [step, a, b] of {steps}) {{
  if (step === "call") results.push((await handlers.tool_call?.({{ toolName: a, input: b }}, ctx))?.reason ?? null);
  else if (step === "owner") handlers.input?.({{ text: a, source: "interactive" }}, ctx);
  else if (step === "direct") command.handler(a, ctx);
  else if (step === "end") handlers.agent_end?.({{}}, ctx);
}}
console.log(JSON.stringify({{ results, notices, sent }}));
"""


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """An opted-in firstmate home whose lock names this test process, a parent of bun."""
    for name in ("bin", "config", "state", "data", "projects"):
        (tmp_path / name).mkdir()
    (tmp_path / "bin" / "fm-wake-drain.sh").write_text("#!/bin/sh\n")
    (tmp_path / "config" / "thin-main").write_text("")
    (tmp_path / "state" / ".lock").write_text(f"{os.getpid()}\n")
    return tmp_path


def run(home: Path, steps: list, cwd: Path | None = None, kind: str = "main", **env) -> dict:
    code = SCRIPT.format(
        ext=json.dumps(str(ROOT / "blueprint/config/omp-thin-main.ts")),
        cwd=json.dumps(str(cwd or home)),
        agent=json.dumps({"kind": kind}),
        steps=json.dumps(steps),
    )
    clean = {k: v for k, v in os.environ.items() if not k.startswith("FM_")}
    out = subprocess.run(
        ["bun", "-e", code], capture_output=True, text=True, check=True, timeout=60, env=clean | env
    )
    return json.loads(out.stdout)


def bash(command: str) -> list:
    return ["call", "bash", {"command": command}]


EDIT_PROJECT = ["call", "edit", {"input": "[projects/x/a.py#A1B2]\nPUT 1.=1:\n+x\n"}]

FORBIDDEN = [
    EDIT_PROJECT,
    ["call", "write", {"path": "projects/x/a.py", "content": ""}],
    ["call", "write", {"path": "data/../projects/x/a.py", "content": ""}],
    ["call", "edit", {"input": "[data/notes.md#A1B2]\nMV projects/x/notes.md\n"}],
    ["call", "eval", {"code": "1"}],
    ["call", "browser", {}],
    ["call", "mcp__api_anything_call_operation", {}],
    bash("python3 scrape.py"),
    bash("systemctl --user restart app"),
    bash("git push origin main"),
    bash("gh pr merge 1"),
]

CHAINED = [
    "ls; rm -rf projects",
    "git status && git commit -am x",
    "cat a | tee b",
    "echo hi > projects/x/a.py",
    "cat $(rm x)",
    "echo \"`rm x`\"",
    "ls # it's fine\nrm x",
    "bin/fm-peek.sh a; sh -c 'rm x'",
    "git diff --output=projects/x/a.py",
    "cat <<EOF\nx\nEOF",
]

ALLOWED = [
    ["call", "read", {"path": "projects/x/a.py"}],
    ["call", "grep", {"pattern": "x"}],
    ["call", "task", {}],
    ["call", "write", {"path": "agent://Worker", "content": "go"}],
    ["call", "write", {"path": "data/notes.md", "content": ""}],
    ["call", "edit", {"input": "[state/x.status#A1B2]\nCUT 1.=1\n"}],
    bash("bin/fm-wake-drain.sh && bin/fm-peek.sh crew 2>&1 | tail -5"),
    bash("tasks-axi ready; ls state 2>/dev/null"),
    bash('git -C projects/x log --oneline -3 && gh pr view 1 --json title'),
    bash("bin/fm-send.sh crew 'fix it; then (report) > done'"),
]


def test_primary_is_blocked_from_execution(home):
    result = run(home, FORBIDDEN)
    assert result["results"] == ["Thin main chat: give this to a subagent with the task tool."] * len(FORBIDDEN)


@pytest.mark.parametrize("command", CHAINED)
def test_a_forbidden_part_blocks_the_whole_command(home, command):
    assert run(home, [bash(command)])["results"][0] is not None


def test_primary_may_coordinate_and_look(home):
    (home / "config" / "thin-main").write_text("20\n")
    assert run(home, ALLOWED)["results"] == [None] * len(ALLOWED)


def test_subagent_is_untouched(home):
    assert run(home, [EDIT_PROJECT], kind="sub")["results"] == [None]


def test_ordinary_sessions_are_untouched(home, tmp_path_factory):
    elsewhere = tmp_path_factory.mktemp("repo")
    assert run(home, [EDIT_PROJECT], cwd=elsewhere)["results"] == [None]
    assert run(home, [EDIT_PROJECT], FM_TASK_ID="t1")["results"] == [None]  # a crewmate or scout
    other = subprocess.Popen(["sleep", "30"])
    try:
        (home / "state" / ".lock").write_text(f"{other.pid}\n")
        assert run(home, [EDIT_PROJECT]) == {"results": [None], "notices": [], "sent": []}
    finally:
        other.kill()
        other.wait()


def test_off_without_the_config_file_and_for_a_second_mate(home):
    (home / ".fm-secondmate-home").write_text("")
    assert run(home, [EDIT_PROJECT])["results"] == [None]
    (home / ".fm-secondmate-home").unlink()
    (home / "config" / "thin-main").unlink()
    assert run(home, [EDIT_PROJECT])["results"] == [None]


@pytest.mark.parametrize("lock", [None, "", "999999999\n"])
def test_unknown_session_runs_everything_with_one_notice(home, lock):
    if lock is None:
        (home / "state" / ".lock").unlink()
    else:
        (home / "state" / ".lock").write_text(lock)
    result = run(home, [EDIT_PROJECT, bash("rm x")])
    assert result["results"] == [None, None]
    assert len(result["notices"]) == 1 and "NOT guarding" in result["notices"][0]


def test_direct_lifts_the_guard_for_one_turn(home):
    result = run(home, [["direct", ""], ["owner", "/direct"], EDIT_PROJECT, ["owner", "do it"], EDIT_PROJECT, ["end"], EDIT_PROJECT])
    before, during, after = result["results"]
    assert before is not None and during is None and after is not None
    result = run(home, [["direct", "fix it"], EDIT_PROJECT, ["owner", "thanks"], EDIT_PROJECT])
    assert result["sent"] == ["fix it"]
    assert result["results"][0] is None and result["results"][1] is not None


def test_budget_counts_direct_calls_until_the_owner_writes_again(home):
    (home / "config" / "thin-main").write_text("2\n")
    look = ["call", "read", {"path": "projects/x/a.py"}]
    free = [["call", "task", {}], ["call", "read", {"path": "data/notes.md"}], bash("bin/fm-peek.sh crew")]
    result = run(home, [look, look, look, *free, ["owner", "\u2063FIRSTMATE_OP: v1 watcher: x"], look, ["owner", "hi"], look])
    first, second, over, *still_free, after_wake, after_owner = result["results"]
    assert [first, second, after_owner] == [None] * 3
    assert "2 direct tool calls" in over
    assert still_free == [None] * 3  # hand-off and supervision work over budget
    assert "2 direct tool calls" in after_wake  # a watcher wake is not the owner
