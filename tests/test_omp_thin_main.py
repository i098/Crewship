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
const notices = [], sent = [], reminders = [];
ext({{
  on: (e, h) => (handlers[e] = h),
  registerCommand: (_name, c) => (command = c),
  sendUserMessage: (t) => sent.push(t),
  getAllTools: () => {tools},
}});
const ctx = {{ cwd: {cwd}, hasUI: true, agent: {agent}, ui: {{ notify: (m) => notices.push(m) }} }};
const results = [];
for (const [step, a, b] of {steps}) {{
  if (step === "call") {{
    const out = await handlers.tool_call?.({{ toolName: a, input: b }}, ctx);
    results.push(out?.reason ?? null);
    if (out?.additionalContext) reminders.push(out.additionalContext);
  }} else if (step === "owner") handlers.input?.({{ text: a, source: "interactive" }}, ctx);
  else if (step === "direct") command.handler(a, ctx);
  else if (step === "end") handlers.agent_end?.({{}}, ctx);
}}
console.log(JSON.stringify({{ results, notices, sent, reminders }}));
"""


def mcp(name: str, op: str, **hint) -> dict:
    return {"name": name, "mcpToolName": op, **hint}


# What omp reports for the MCP tools of the session.
TOOLS = [
    mcp("mcp__vault_get_files", "get_files"),
    mcp("mcp__papers_search", "search"),
    mcp("mcp__design_show", "show", mcpReadOnlyHint=True),
    mcp("mcp__sites_call_operation", "call_operation"),  # on the owner's list
    mcp("mcp__sites_login", "login", mcpReadOnlyHint=True),
    mcp("mcp__sites_learn_site", "learn_site"),
    mcp("mcp__sites_feedback", "feedback"),
    mcp("mcp__papers_create_collection", "create_collection"),
    mcp("mcp__papers_delete_collection", "delete_collection"),
    mcp("mcp__papers_get_or_create_thread", "get_or_create_thread"),
    mcp("mcp__mail_send_message", "send_message"),
]


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """An opted-in firstmate home whose lock names this test process, a parent of bun."""
    for name in ("bin", "config", "state", "data", "projects"):
        (tmp_path / name).mkdir()
    (tmp_path / "bin" / "fm-wake-drain.sh").write_text("#!/bin/sh\n")
    (tmp_path / "config" / "thin-main").write_text("# more to allow\nmcp__sites_call_operation\n")
    (tmp_path / "state" / ".lock").write_text(f"{os.getpid()}\n")
    return tmp_path


def run(home: Path, steps: list, cwd: Path | None = None, kind: str = "main", **env) -> dict:
    code = SCRIPT.format(
        ext=json.dumps(str(ROOT / "blueprint/config/omp-thin-main.ts")),
        cwd=json.dumps(str(cwd or home)),
        agent=json.dumps({"kind": kind}),
        steps=json.dumps(steps),
        tools=f"JSON.parse({json.dumps(json.dumps(TOOLS))})",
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
    ["call", "mcp__tickets_close_ticket", {}],
    bash("python3 scrape.py"),
    bash("systemctl --user restart app"),
    bash("git push origin main"),
    bash("gh pr merge 1"),
    bash("uv run pytest"),
    bash("find . -name x -delete"),
    bash("find . -exec rm {} +"),
    bash("sed -i s/a/b/ projects/x/a.py"),
    bash("sed -n '1w projects/x/b' projects/x/a.py"),
    bash("sed s/a/b/e projects/x/a.py"),
    bash("lavish-axi share data/board.html"),
    # MCP tools that write, send, delete or sign in, as a tool call and as a command
    ["call", "mcp__sites_login", {}],
    ["call", "mcp__sites_learn_site", {}],
    ["call", "mcp__sites_feedback", {}],
    ["call", "mcp__papers_create_collection", {}],
    ["call", "mcp__papers_get_or_create_thread", {}],
    ["call", "mcp__mail_send_message", {}],
    ["call", "mcp__unknown_get_thing", {}],
    bash("mcp__papers_delete_collection -j '{}'"),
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
    "mcp__papers_search -j '{}' > projects/x/a.py",
    "mcp__papers_search -j '{}' && mcp__mail_send_message -j '{}'",
    "rg x | xargs rm",
    "rg --pre ./run.sh x",
]

# One group per kind of thing the main chat keeps.
ALLOWED = {
    "coordinate": [
        ["call", "task", {}],
        ["call", "write", {"path": "agent://Worker", "content": "go"}],
        bash("bin/fm-wake-drain.sh && bin/fm-peek.sh crew 2>&1 | tail -5"),
        bash("bin/fm-send.sh crew 'fix it; then (report) > done'"),
        bash("tasks-axi ready; ls state 2>/dev/null"),
        bash("lavish-axi data/board.html && lavish-axi poll data/board.html"),
    ],
    "notes": [
        ["call", "write", {"path": "data/notes.md", "content": ""}],
        ["call", "edit", {"input": "[state/x.status#A1B2]\nCUT 1.=1\n"}],
    ],
    "files": [
        ["call", "read", {"path": "projects/x/a.py"}],
        ["call", "grep", {"pattern": "x"}],
        bash("rg -n x projects | head -5; grep -c x a; tail -3 a; wc -l a"),
        bash("find projects -name '*.py' -newer a | jq -R . | head"),
        bash("sed -n '1,40p;/def a/,+5p;$p' projects/x/a.py"),
        bash('git -C projects/x log --oneline -3 && gh pr view 1 --json title'),
    ],
    "web": [
        ["call", "read", {"path": "https://example.com"}],
        ["call", "web_search", {"query": "x"}],
    ],
    "memory": [["call", "recall", {}], ["call", "retain", {}], ["call", "memory_edit", {}]],
    "mcp tools": [
        ["call", "mcp__vault_get_files", {}],
        ["call", "mcp__papers_search", {}],
        ["call", "mcp__design_show", {}],
        ["call", "mcp__sites_call_operation", {}],
    ],
    "mcp commands": [
        bash("mcp__vault_get_files -j '{\"paths\": [\"README.md\"]}' | head -20"),
        bash("mcp__sites_call_operation @data/args.json"),
    ],
}


def test_primary_is_blocked_from_execution(home):
    result = run(home, FORBIDDEN)
    assert result["results"] == ["Thin main chat: give this to a lead (bin/fm-send.sh) or a worker (bin/fm-spawn.sh)."] * len(FORBIDDEN)


@pytest.mark.parametrize("command", CHAINED)
def test_a_forbidden_part_blocks_the_whole_command(home, command):
    assert run(home, [bash(command)])["results"][0] is not None


@pytest.mark.parametrize("group", ALLOWED)
def test_primary_keeps(home, group):
    assert run(home, ALLOWED[group])["results"] == [None] * len(ALLOWED[group])


def test_subagent_is_untouched(home):
    assert run(home, [EDIT_PROJECT], kind="sub")["results"] == [None]


def test_ordinary_sessions_are_untouched(home, tmp_path_factory):
    elsewhere = tmp_path_factory.mktemp("repo")
    assert run(home, [EDIT_PROJECT], cwd=elsewhere)["results"] == [None]
    assert run(home, [EDIT_PROJECT], FM_TASK_ID="t1")["results"] == [None]  # a crewmate or scout
    other = subprocess.Popen(["sleep", "30"])
    try:
        (home / "state" / ".lock").write_text(f"{other.pid}\n")
        assert run(home, [EDIT_PROJECT]) == {"results": [None], "notices": [], "sent": [], "reminders": []}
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


LOOK = ["call", "read", {"path": "projects/x/a.py"}]


def test_lookups_past_the_limit_run_with_a_reminder(home):
    # 15 by default; hand-off, notes and supervision do not count, and a tool run
    # through bash counts once, when omp raises the tool's own call.
    free = [["call", "task", {}], ["call", "read", {"path": "data/notes.md"}], bash("bin/fm-peek.sh crew")]
    through_bash = [bash("mcp__papers_search -j '{}'"), ["call", "mcp__papers_search", {}]]
    result = run(home, [LOOK] * 14 + free + through_bash)
    assert result["reminders"] == []
    result = run(home, [LOOK] * 17)
    assert result["results"] == [None] * 17
    assert len(result["reminders"]) == 2 and "16 lookups" in result["reminders"][0]


def test_only_the_owner_resets_the_count(home):
    (home / "config" / "thin-main").write_text("1\n")
    wake = ["owner", "\u2063FIRSTMATE_OP: v1 watcher: x"]
    result = run(home, [LOOK, wake, LOOK, ["owner", "hi"], LOOK])
    assert result["results"] == [None] * 3
    assert len(result["reminders"]) == 1
