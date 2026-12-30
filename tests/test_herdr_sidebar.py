"""Herdr sidebar feeders: blueprint/config/herdr-sidebar.ts and blueprint/maintenance/herdr-spaces.py.

The reporter runs against a fixture home and a stub `herdr` command that
records what would be reported, so the live Herdr session is never touched.
"""

import base64
import importlib.util
import json
import os
import pty
import re
import select
import shutil
import subprocess
import time
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
REPORTER = ROOT / "blueprint/maintenance/herdr-spaces.py"
BLANK = "\u2800"
BUN_EVAL = ["bun", "--preload", str(ROOT / "tests/omp_terminal_stub.ts"), "-e"]

spec = importlib.util.spec_from_file_location("herdr_spaces", REPORTER)
spaces = importlib.util.module_from_spec(spec)
spec.loader.exec_module(spaces)

LABELS = {
    "firstmate": "firstmate",
    "2ndmate-webapp-mate-s4": "webapp",
    "2ndmate-api-mate-b8": "api",
    "firstmate-afk-daemon-1587287-6940-1790642036": "☾ afk",
    "└ fix-login · p:Qm3vX8kT2aLp9RwZcN4yHd": "└ fix-login",
    "scratch": "",
}


def ts(expr: str, file="herdr-sidebar.ts"):
    """Evaluate an expression against the extension's exports with bun."""
    code = f"import * as m from {json.dumps(str(ROOT / 'blueprint/config' / file))};"
    code += f"console.log(JSON.stringify({expr}));"
    env = {k: v for k, v in os.environ.items() if k != "FM_TASK_ID"}
    out = subprocess.run([*BUN_EVAL, code], capture_output=True, text=True, check=True, env=env)
    return json.loads(out.stdout)


def rex_eval(expr):
    return ts(expr, "rex-sidebar.ts")


def osc_pairs(sequence):
    assert sequence.startswith("\x1b]7501;") and sequence.endswith("\x1b\\")
    pairs = {}
    for part in sequence[7:-2].split(":"):
        key, sep, value = part.partition("=")
        assert sep and key and key not in pairs
        assert len(key.encode()) <= 16
        assert re.fullmatch(r"[A-Za-z0-9_.,+/=-]*", value)
        pairs[key] = value
    return pairs


def osc_decoded(pairs, key):
    return base64.b64decode(pairs[key], validate=True).decode("utf-8")


def osc_clean(text):
    return not any(
        ord(ch) < 32 or ord(ch) == 127 or 0x80 <= ord(ch) <= 0x9F or ch == "\u202e"
        for ch in text
    )


def assert_osc_clean_text(pairs):
    for key in ("title", "msg"):
        if key in pairs:
            assert osc_clean(osc_decoded(pairs, key))


def check_osc_records(sequences, records):
    assert records[0]["state"] == "idle"
    for sequence, record in zip(sequences, records):
        assert len(sequence.encode()) <= 4096
        assert record["app"] == "omp"
        assert "id" not in record
        assert_osc_clean_text(record)


def drain_pty(master, output):
    while True:
        try:
            chunk = os.read(master, 4096)
        except OSError:
            return
        if not chunk:
            return
        output.extend(chunk)


def run_with_pty(args, env, cwd, timeout=20):
    master, slave = pty.openpty()
    proc = subprocess.Popen(
        args, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
        stdout=slave, stderr=subprocess.PIPE, close_fds=True,
    )
    os.close(slave)
    output = bytearray()
    deadline = time.monotonic() + timeout
    while proc.poll() is None:
        ready, _, _ = select.select([master], [], [], 0.05)
        if ready:
            try:
                chunk = os.read(master, 4096)
            except OSError:
                chunk = b""
            if chunk:
                output.extend(chunk)
                continue
        if time.monotonic() > deadline:
            proc.kill()
            proc.wait()
            os.close(master)
            pytest.fail("rex extension did not finish")
    drain_pty(master, output)
    os.close(master)
    return proc.returncode, bytes(output), proc.stderr.read().decode("utf-8", "replace")


needs_bun = pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")


def test_short_names():
    assert {label: spaces.short_name(label) for label in LABELS} == LABELS


@needs_bun
def test_extension_short_names_match_the_reporter():
    assert (
        ts(f"Object.fromEntries({json.dumps(list(LABELS))}.map(l => [l, m.shortName(l)]))")
        == LABELS
    )


@needs_bun
def test_rex_progress_tracks_omp_todos_across_phases():
    ts = rex_eval
    phases = [{"tasks": [{"status": "completed"}, {"status": "abandoned"}]},
              {"tasks": [{"content": "Run regression tests", "status": "in_progress"},
                         {"status": "blocked"}, {"status": "pending"}]}]
    plan = ts(f'm.rexPlan({json.dumps(phases)})')
    assert plan == {"done": 1, "total": 4, "step": "Run regression tests"}
    entries = [{"type": "custom", "customType": "user_todo_edit", "data": {"phases": phases}},
               {"type": "message", "message": {"role": "toolResult", "toolName": "todo",
                                               "isError": True, "details": {"phases": []}}}]
    assert ts(f'm.rexResume({json.dumps(entries)})') == plan
    assert ts('m.rexPlan([])') == {}


@needs_bun
def test_rex_question_decodes_html_entities_once():
    ts = rex_eval
    assert ts('m.rexQuestion({html:"<legend>Use &amp;lt;tag&amp;gt; now</legend>"})') == "Use &lt;tag&gt; now"
    assert ts('m.rexQuestion({html:"<legend>A &amp;amp; B &lt;ok&gt; &#39;x&#39;</legend>"})') == "A &amp; B <ok> 'x'"


@needs_bun
def test_rex_worker_shows_work_and_steps_without_change_references():
    ts = rex_eval
    work = '{id:"login", worker:true}'
    value = '{state:"working", done:2, total:5, step:"Run regression tests", tool:"test"}'
    row = ts(f'm.rexRow("Fix login · #1759, #1760", {value}, {work})')
    assert row["name"] == "Fix login"
    assert row["detail"] == "Run regression tests"
    assert row["progress"] == "2/5"
    assert row["icon"] != ts(f'm.rexRow("Fix login", {{tool:"edit"}}, {work})')["icon"]
    assert ts(f'm.rexTitle({json.dumps(row)})') == f'{BLANK}{row["icon"]} Fix login · 2/5'
    assert ts(f'm.rexRow("Tests", {{state:"blocked"}}, {work})')["detail"] == "Waiting for input"
    assert ts(f'm.rexRow("Tests", {{state:"working",progress:65}}, {work})')["progress"] == "65%"
    assert ts(f'm.rexRow("Tests", {{state:"working"}}, {work})')["progress"] == ""
    assert ts('m.rexTool("bash", {command:"bun run test"})') == "test"
    assert ts('m.rexTool("bash", {command:"git status"})') == "git"
    assert ts('m.rexTool("bash", {command:"echo private-value"})') == "bash"


@needs_bun
def test_rex_native_tab_state_follows_progress_without_moving_the_title():
    ts = rex_eval
    titles = ts("""["done","working","blocked","error"].map(state =>
      m.rexTitle(m.rexRow("Auth", {state, tool:"test", done:3,total:3}, {worker:true})))""")
    base = f"{BLANK}\uf0c3 Auth · 3/3"
    assert titles == [base + " ✓", base, base + " !", base + " ×"]


@needs_bun
def test_rex_live_events_publish_only_progress_and_clean_up_on_exit(tmp_path):
    write(tmp_path / "rex", """#!/bin/sh
case "$2 $3" in
  "block call") echo '{"records":[{"app":"omp","state":"working"}]}' ;;
  "window inspect") echo '{"layers":[]}' ;;
esac
""", 0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "OMPCODE", "FM_"))}
    env.update(XDG_RUNTIME_DIR=str(tmp_path), TERM_PROGRAM="rex", REX_BLOCK="block:demo",
               REX_BIN_DIR=str(tmp_path), FM_TASK_ID="test", FM_HOME=str(tmp_path))
    code = f"""
import ext from {json.dumps(str(ROOT / "blueprint/config/rex-sidebar.ts"))};
import fs from "node:fs";
const on = {{}};
ext({{on:(key,handler) => on[key] = handler}});
const ctx = {{hasUI:true,cwd:process.cwd(),sessionManager:{{getSessionName:()=> "Auth PR #123"}}}};
on.session_start({{}},ctx);
on.tool_execution_end({{toolName:"todo",result:{{details:{{phases:[{{tasks:[
    {{status:"completed"}},{{status:"in_progress",content:"Check refresh"}}
]}}]}}}}}});
on.tool_execution_start({{toolName:"bash",args:{{command:"pytest PRIVATE_ARGUMENT"}}}});
const dir = "crewship/rex";
for (let i=0;i<200;i++) {{
  const file = fs.existsSync(dir) && fs.readdirSync(dir).find(f => f.endsWith(".json"));
  if (file) {{
    console.log(fs.readFileSync(dir+"/"+file,"utf8"));
    break;
  }}
  await Bun.sleep(20);
}}
await on.session_shutdown();
"""
    raw = subprocess.check_output([*BUN_EVAL, code], env=env, cwd=tmp_path, text=True, timeout=10)
    row = json.loads(raw)
    assert (row["name"], row["detail"], row["progress"], row["icon"]) == ("Auth", "Check refresh", "1/2", "\uf0c3")
    assert (row["state"], row["kind"], row["block"]) == ("idle", "worker", "block:demo")
    assert "PRIVATE_ARGUMENT" not in raw
    assert not list((tmp_path / "crewship/rex").iterdir())


@needs_bun
@pytest.mark.parametrize("label, task, scenario, expected", [
    ("fm-login", "login", "normal", [f"{BLANK}\uf120 Fix login", "fm-login"]),
    ("fm-login", "login", "child", [f"{BLANK}\uf120 Fix login", "fm-login"]),
    ("fm-api-mate-s4", "", "mate", ["api · 2/5 active · 1 waiting", "fm-api-mate-s4"]),
    ("Window abcd1234", "", "primary", ["Firstmate", ""]),
    ("Window abcd1234", "", "normal", ["firstmate · 2/5 active · 1 waiting", ""]),
    ("Personal", "login", "custom", []),
    ("fm-other", "login", "custom", []),
    ("fm-login", "login", "renamed", [f"{BLANK}\uf120 Fix login"]),
    ("fm-login", "login", "split", []),
    ("fm-login", "login", "wrong-block", []),
])
def test_rex_only_updates_its_own_tab(tmp_path, label, task, scenario, expected):
    log = tmp_path / "calls"
    window = dict(window_id="window:abcd1234", session_id="session:demo", label=label,
                  layers=[dict(blocks=[dict(block_id="block:demo")])])
    if scenario == "split":
        window["layers"][0]["blocks"].append(dict(block_id="block:another"))
    if scenario == "wrong-block":
        window["layers"][0]["blocks"][0]["block_id"] = "block:another"
    write(tmp_path / "rex", f"""#!/bin/sh
echo "$@" >> "{log}"
shift
case "$1 $2" in
  "window inspect") cat "{tmp_path}/view" ;;
  "window rename") [ "$3 $4 $5 $6" = "-s session:demo window:abcd1234 --" ] || exit 1
                   printf '%s\\n' "$7" >> "{tmp_path}/labels" ;;
  "block call") echo '{{"records":[{{"app":"omp","state":"working"}}]}}' ;;
  "do "*) [ "$2 $3" = "-b block:demo" ] || exit 1
          echo '{{"working":2,"total":5,"blocked":1}}' ;;
esac
""", 0o755)
    view = tmp_path / "view"
    view.write_text(json.dumps(window))
    write(tmp_path / "state/login.meta", "")
    write(tmp_path / "data/login/brief.md", "Resolve issue #62")
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "FM_", "REX_", "OMPCODE"))}
    env.update(XDG_RUNTIME_DIR=str(tmp_path), TERM_PROGRAM="rex", REX_BLOCK="block:demo", REX_BIN_DIR=str(tmp_path),
               FM_TASK_ID=task, FM_TASK_INBOX=str(tmp_path / "state/login.inbox"))
    if scenario in ("mate", "child"):
        env["FM_HOME"] = str(tmp_path)
        write(tmp_path / ".fm-secondmate-home", "api-mate-s4\n")
    if scenario == "mate":
        env["FM_TASK_INBOX"] = str(tmp_path / "state/api-mate-s4.inbox")
    if scenario == "primary":
        write(tmp_path / "bin/fm-spawn.sh", "")
    code = f"""
import ext from {json.dumps(str(ROOT / "blueprint/config/rex-sidebar.ts"))};
import fs from "node:fs";
const on = {{}};
ext({{on: (key, handler) => on[key] = handler}});
on.session_start({{}}, {{hasUI:true, cwd: process.cwd(), ui:{{setTitle() {{}}}},
  sessionManager:{{getSessionName:() => {json.dumps("Fix login" if task else "firstmate")}}}}});
for (let i = 0; i < 200; i++) {{
  if ({json.dumps(bool(expected))} ? fs.existsSync("labels") && fs.readFileSync("labels","utf8").endsWith("\\n") :
      fs.existsSync("calls") && fs.readFileSync("calls","utf8").includes("window inspect")) break;
  await Bun.sleep(20);
}}
if (fs.existsSync("labels")) {{
  const w = JSON.parse(fs.readFileSync("view"));
  w.label = {json.dumps(scenario == "renamed")} ? "Personal" : fs.readFileSync("labels","utf8").trim();
  fs.writeFileSync("view", JSON.stringify(w));
}}
await on.session_shutdown();
"""
    subprocess.run([*BUN_EVAL, code], env=env, cwd=tmp_path, check=True, timeout=10)
    labels = tmp_path / "labels"
    assert (labels.read_text().splitlines() if labels.exists() else []) == expected
    assert "window inspect" in log.read_text()


@needs_bun
def test_rex_crew_view_groups_workers_and_ignores_expired_reports(tmp_path):
    folder = tmp_path / "crewship/rex"
    folder.mkdir(parents=True)
    for index, (kind, group, name) in enumerate([
        ("worker", "a", "Login"), ("secondmate", "b", "Docs"), ("worker", "b", "Readme"),
        ("firstmate", "root", "Firstmate"), ("secondmate", "a", "App"), ("worker", "b", "Expired"),
    ]):
        row = dict(kind=kind, group=group, name=name, detail="Run tests", state=["done","blocked","error","idle","working","working"][index],
                   progress="2/5", started=index, at=0 if name == "Expired" else time.time() * 1000)
        (folder / f"{index}.json").write_text(json.dumps(row))
    output = subprocess.check_output(
        ["bun", ROOT / "blueprint/maintenance/rex-crew", "--once"],
        text=True, env={**os.environ, "XDG_RUNTIME_DIR": str(tmp_path)},
    )
    rows = [line.strip() for line in output.splitlines() if line.strip()]
    assert [row.split()[0] for row in rows[::2]] == ["Firstmate", "Docs", "Readme", "App", "Login"]
    assert all("2/5" in row for row in rows[::2])
    assert [line[-1] for line in rows[::2]] == ["○", "!", "×", "●", "✓"]
    assert len({len(line) for line in output.splitlines()[::2]}) == 1
    assert all("Run tests" in row for row in rows[1::2])


@needs_bun
def test_rex_osc_reports_map_states_kinds_and_progress():
    sequences = rex_eval("""(() => {
      const work = {worker: true};
      const report = (topic, value, role = work) => m.oscReport(m.rexRow(topic, value, role));
      return {
        working: report("Fix login", {state:"working", done:2, total:5, step:"Run regression tests", tool:"test"}),
        fallback: report("Build", {state:"working", tool:"build"}),
        supervisor: report("firstmate", {state:"working", tool:"work", peers:{working:2, total:5, blocked:1}}, {}),
        blocked: report("Tests", {state:"blocked", kind:"permission", reason:"Approve the command", done:1, total:2}),
        question: report("Tests", {state:"blocked"}),
        auth: report("Tests", {state:"blocked", kind:"auth"}),
        error: report("Auth", {state:"error", reason:"Token expired", done:1, total:2}),
        failed: report("Auth", {state:"error"}),
        done: report("Auth", {state:"done", done:3, total:3}),
        idle: report("Auth", {state:"idle", step:"Review the diff"}),
        clamped: report("Auth", {state:"working", progress:165}),
        negative: report("Auth", {state:"working", progress:-4}),
        unknown: report("Auth", {state:"running"}),
      };
    })()""")
    records = {name: osc_pairs(sequence) for name, sequence in sequences.items()}
    assert all(len(sequence.encode()) <= 4096 for sequence in sequences.values())
    for pairs in records.values():
        assert pairs["app"] == "omp"
        assert "id" not in pairs
        assert len(osc_decoded(pairs, "title")) > 0
    working = records["working"]
    assert working["state"] == "working"
    assert working["progress"] == "40"
    assert "kind" not in working
    assert osc_decoded(working, "title") == "Fix login"
    assert osc_decoded(working, "msg") == "Run regression tests"
    fallback = records["fallback"]
    assert fallback["state"] == "working"
    assert "progress" not in fallback
    assert "kind" not in fallback
    assert osc_decoded(fallback, "title") == "Build"
    assert osc_decoded(fallback, "msg") == "Building"
    supervisor = records["supervisor"]
    assert supervisor["state"] == "working"
    assert supervisor["progress"] == "40"
    assert osc_decoded(supervisor, "msg") == "2/5 active · 1 waiting"
    for name, kind, message in (
        ("blocked", "permission", "Approve the command"),
        ("question", "question", "Waiting for input"),
        ("auth", "auth", "Waiting for sign-in"),
    ):
        pairs = records[name]
        assert pairs["state"] == "blocked"
        assert pairs["kind"] == kind
        assert "progress" not in pairs
        assert osc_decoded(pairs, "msg") == message
    error = records["error"]
    assert error["state"] == "error"
    assert "kind" not in error
    assert "progress" not in error
    assert osc_decoded(error, "msg") == "Token expired"
    assert osc_decoded(records["failed"], "msg") == "Run failed"
    done = records["done"]
    assert done["state"] == "done"
    assert "progress" not in done
    assert "kind" not in done
    assert osc_decoded(done, "msg") == "Turn finished"
    idle = records["idle"]
    assert idle["state"] == "idle"
    assert "progress" not in idle
    assert osc_decoded(idle, "msg") == "Review the diff"
    assert records["clamped"]["progress"] == "100"
    assert records["negative"]["progress"] == "0"
    assert records["unknown"]["state"] == "idle"
    assert osc_decoded(records["unknown"], "msg") == "Idle"


@needs_bun
def test_rex_status_mapping_keeps_tab_progress_and_wait_kinds():
    mapped = rex_eval("""(() => {
      const work = {worker: true};
      const rows = {
        blocked: m.rexRow("Tests", {state:"blocked", kind:"permission", reason:"Approve", done:1, total:2, tool:"test"}, work),
        error: m.rexRow("Tests", {state:"error", reason:"Token\\nexpired", done:1, total:2, tool:"test"}, work),
        idle: m.rexRow("Auth", {state:"idle", step:"Check refresh", tool:"test"}, work),
        working: m.rexRow("Auth", {state:"working", step:"Check refresh", tool:"test"}, work),
        unknown: m.rexRow("Auth", {state:"weird", tool:"test"}, work),
      };
      return {rows, titles: Object.fromEntries(Object.entries(rows).map(([k, r]) => [k, m.rexTitle(r)]))};
    })()""")
    rows = mapped["rows"]
    assert (rows["blocked"]["detail"], rows["blocked"]["waitKind"]) == ("Approve", "permission")
    assert rows["blocked"]["progress"] == "1/2"
    assert rows["blocked"]["icon"] == "\uf0c3"
    assert "percent" not in rows["blocked"]
    assert mapped["titles"]["blocked"] == f"{BLANK}\uf0c3 Tests · 1/2 !"
    assert rows["error"]["detail"] == "Token expired"
    assert rows["error"]["progress"] == "1/2"
    assert "percent" not in rows["error"]
    assert mapped["titles"]["error"] == f"{BLANK}\uf0c3 Tests · 1/2 ×"
    assert (rows["idle"]["detail"], rows["idle"]["progress"]) == ("Check refresh", "")
    assert (rows["working"]["detail"], rows["working"]["progress"]) == ("Check refresh", "")
    assert rows["unknown"]["state"] == "idle" and rows["unknown"]["detail"] == "Idle"


@needs_bun
def test_rex_osc_report_limits_and_control_character_stripping():
    title = "a" * 191 + "é"
    message = "a" * 2047 + "é"
    rows = {
        "boundary": {"state": "working", "name": title, "detail": message},
        "huge": {"state": "blocked", "waitKind": "permission", "name": "😀" * 200, "detail": "😀" * 1200},
        "weird": {
            "state": "working",
            "name": "Bad\nName\t\x1b[31m\u202e",
            "detail": "Line one\r\nline two\x00\x7f\x85\u202e end",
        },
        "empty": {"state": "working", "name": "\x00\n\u202e", "detail": "\x00\t\u202e"},
    }
    sequences = rex_eval(
        f"Object.fromEntries(Object.entries({json.dumps(rows)}).map(([k, row]) => [k, m.oscReport(row)]))"
    )
    assert all(len(sequence.encode()) <= 4096 for sequence in sequences.values())
    parsed = {name: osc_pairs(sequence) for name, sequence in sequences.items()}
    boundary = parsed["boundary"]
    assert osc_decoded(boundary, "title") == "a" * 191
    assert osc_decoded(boundary, "msg") == "a" * 2047
    huge = parsed["huge"]
    assert huge["state"] == "blocked"
    assert huge["kind"] == "permission"
    assert len(huge["title"]) <= 256
    assert len(huge["msg"]) <= 2732
    huge_title = osc_decoded(huge, "title")
    huge_msg = osc_decoded(huge, "msg")
    assert len(huge_title.encode()) <= 192
    assert len(huge_msg.encode()) <= 2048
    assert "\ufffd" not in huge_title
    assert "\ufffd" not in huge_msg
    weird = parsed["weird"]
    assert_osc_clean_text(weird)
    assert osc_decoded(weird, "title").startswith("Bad Name")
    assert osc_decoded(weird, "msg").startswith("Line one line two")
    empty = parsed["empty"]
    assert empty["state"] == "working"
    assert "title" not in empty
    assert "msg" not in empty


@needs_bun
def test_rex_events_emit_osc_status_and_clear_on_shutdown(tmp_path):
    view = tmp_path / "view"
    view.write_text(json.dumps(dict(
        window_id="window:abcd1234", session_id="session:demo", label="fm-test",
        layers=[dict(blocks=[dict(block_id="block:demo")])],
    )))
    write(tmp_path / "rex", f"""#!/bin/sh
case "$2 $3" in
  "window inspect") cat "{view}" ;;
  "window rename") : ;;
  "do "*) echo '{{"working":0,"total":0,"blocked":0}}' ;;
esac
""", 0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "OMPCODE", "FM_", "REX_"))}
    env.update(XDG_RUNTIME_DIR=str(tmp_path), TERM_PROGRAM="rex", REX_BLOCK="block:demo",
               REX_BIN_DIR=str(tmp_path), FM_TASK_ID="test", FM_HOME=str(tmp_path))
    code = """
import ext from __EXT__;
import fs from "node:fs";
const on = {};
ext({on: (key, handler) => on[key] = handler});
const ctx = {hasUI: true, cwd: process.cwd(), sessionManager: {getSessionName: () => "Auth PR #123"}};
const dir = "crewship/rex";
async function waitFor(check) {
  for (let i = 0; i < 600; i++) {
    const file = fs.existsSync(dir) && fs.readdirSync(dir).find(f => f.endsWith(".json"));
    if (file) {
      try {
        const row = JSON.parse(fs.readFileSync(dir + "/" + file, "utf8"));
        if (check(row)) return row;
      } catch {}
    }
    await Bun.sleep(5);
  }
  throw new Error("timeout");
}
on.session_start({}, ctx);
await waitFor(r => r.state === "idle");
on.agent_start({}, ctx);
await waitFor(r => r.state === "working");
on.tool_execution_end({toolName: "todo", result: {details: {phases: [{tasks: [
  {status: "completed"}, {status: "completed"},
  {status: "in_progress", content: "Run regression tests"}, {status: "pending"}, {status: "pending"}
]}]}}}, ctx);
await waitFor(r => r.progress === "2/5" && r.detail === "Run regression tests");
on.tool_execution_start({toolCallId: "bash1", toolName: "bash", args: {command: "pytest"}}, ctx);
await waitFor(r => r.icon === "\uf0c3" && r.percent === 40 && r.progress === "2/5");
on.tool_approval_requested({approvalId: "a1", toolName: "bash", prompt: {compact: "Approve command: rm -rf tmp"}}, ctx);
await waitFor(r => r.state === "blocked" && r.waitKind === "permission" && r.detail === "Approve command: rm -rf tmp");
on.tool_approval_resolved({approvalId: "a1"}, ctx);
await waitFor(r => r.state === "working" && r.percent === 40);
on.tool_execution_start({toolCallId: "ask1", toolName: "ask", args: {html: "<form><fieldset><legend>Which color?</legend></fieldset></form>"}}, ctx);
await waitFor(r => r.state === "blocked" && r.waitKind === "question" && r.detail === "Which color?");
on.tool_execution_end({toolCallId: "ask1", toolName: "ask", result: {}}, ctx);
await waitFor(r => r.state === "working");
on.plan_review_requested({reviewId: "r1", title: "Ship it?"}, ctx);
await waitFor(r => r.state === "blocked" && r.waitKind === "permission" && r.detail === "Review plan: Ship it?");
on.plan_review_resolved({reviewId: "r1"}, ctx);
await waitFor(r => r.state === "working");
on.agent_end({messages: [{role: "assistant", stopReason: "error", errorMessage: "Provider failed"}]}, ctx);
await waitFor(r => r.state === "error" && r.detail === "Provider failed");
on.agent_start({}, ctx);
await waitFor(r => r.state === "working");
on.agent_end({messages: [{role: "assistant", stopReason: "stop"}]}, ctx);
await waitFor(r => r.state === "done" && r.detail === "Turn finished");
await on.session_shutdown();
""".replace("__EXT__", json.dumps(str(ROOT / "blueprint/config/rex-sidebar.ts")))
    returncode, output, stderr = run_with_pty([*BUN_EVAL, code], env, tmp_path)
    assert returncode == 0, stderr
    text = output.decode("utf-8", "replace")
    sequences = re.findall(r"\x1b\]7501;.*?\x1b\\", text)
    assert sequences
    records = [osc_pairs(sequence) for sequence in sequences[:-1]]
    assert osc_pairs(sequences[-1]) == {"state": "clear"}
    check_osc_records(sequences[:-1], records)
    working = [r for r in records if r["state"] == "working"]
    assert all("kind" not in r for r in working)
    assert any(osc_decoded(r, "title") == "Auth" for r in working)
    assert any(r.get("progress") == "40" and osc_decoded(r, "msg") == "Run regression tests" for r in working)
    blocked = [r for r in records if r["state"] == "blocked"]
    assert [(r["kind"], osc_decoded(r, "msg")) for r in blocked] == [
        ("permission", "Approve command: rm -rf tmp"),
        ("question", "Which color?"),
        ("permission", "Review plan: Ship it?"),
    ]
    assert all("progress" not in r for r in blocked)
    errors = [r for r in records if r["state"] == "error"]
    assert len(errors) == 1
    assert "progress" not in errors[0]
    assert "kind" not in errors[0]
    assert osc_decoded(errors[0], "msg") == "Provider failed"
    done = [r for r in records if r["state"] == "done"]
    assert len(done) == 1
    assert "progress" not in done[0]
    assert osc_decoded(done[0], "msg") == "Turn finished"
    assert not list((tmp_path / "crewship/rex").iterdir())


@needs_bun
def test_rex_gets_working_and_blocked_again_only_after_it_dropped_them(tmp_path):
    record = {"state": "working", "app": "omp", "effective_app": "omp", "updated_at": "2026-12-30T00:35:45.562841303Z",
              "owner": {"pid": 2685019, "name": "omp"}}
    write(tmp_path / "rex", """#!/bin/sh
case "$*" in
  "--autostart=false do -b block:demo com.superlogical.terminal.program_status --json") cat records ;;
  *) exit 1 ;;
esac
""", 0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERDR_", "OMPCODE", "FM_", "REX_"))}
    env.update(XDG_RUNTIME_DIR=str(tmp_path), TERM_PROGRAM="rex", REX_BLOCK="block:demo",
               REX_BIN_DIR=str(tmp_path), FM_TASK_ID="test", FM_HOME=str(tmp_path))
    code = """
import ext from __EXT__;
import fs from "node:fs";
const startInterval = globalThis.setInterval;
let fiveSecondsPass;
globalThis.setInterval = (f, ms) => ms === 5000 ? (fiveSecondsPass = f, {unref() {}}) : startInterval(f, ms);
const on = {};
ext({on: (key, handler) => on[key] = handler});
const ctx = {hasUI: true, cwd: process.cwd(), sessionManager: {getSessionName: () => "Auth"}};
const dir = "crewship/rex";
async function nextRow(state) {
  for (let i = 0; i < 600; i++) {
    const file = fs.existsSync(dir) && fs.readdirSync(dir).find(f => f.endsWith(".json"));
    if (file) {
      const row = JSON.parse(fs.readFileSync(dir + "/" + file, "utf8"));
      fs.rmSync(dir + "/" + file);
      if (row.state === state) return;
    }
    await Bun.sleep(5);
  }
  throw new Error("timeout waiting for " + state);
}
async function rexHolds(records, state) {
  fs.writeFileSync("records", JSON.stringify({records}));
  await fiveSecondsPass();
  await nextRow(state);
}
on.session_start({}, ctx);
await nextRow("idle");
await rexHolds([], "idle");
on.agent_start({}, ctx);
await nextRow("working");
await rexHolds([__RECORD__], "working");
await rexHolds([], "working");
on.tool_approval_requested({approvalId: "a1", prompt: {compact: "Approve command: make"}}, ctx);
await nextRow("blocked");
await rexHolds([], "blocked");
on.agent_end({messages: [{role: "assistant", stopReason: "stop"}]}, ctx);
await nextRow("done");
await rexHolds([], "done");
await on.session_shutdown();
""".replace("__EXT__", json.dumps(str(ROOT / "blueprint/config/rex-sidebar.ts"))).replace("__RECORD__", json.dumps(record))
    returncode, output, stderr = run_with_pty([*BUN_EVAL, code], env, tmp_path)
    assert returncode == 0, stderr
    assert re.findall(r"\x1b\]7501;state=(\w+)", output.decode()) == [
        "idle", "working", "working", "blocked", "blocked", "done", "clear"]


@needs_bun
def test_rex_crew_agents_reads_runtime_reports(tmp_path):
    folder = tmp_path / "crewship/rex"
    folder.mkdir(parents=True)
    now = time.time() * 1000
    rows = [
        dict(kind="worker", group="a", name="Login", detail="Run tests", state="working", progress="2/5",
             icon="\uf0c3", block="block:11111111-1111-1111-1111-111111111111", cwd="/home/crew/a", started=1, at=now),
        dict(kind="secondmate", group="b", name="api", detail="Waiting for input", state="blocked", progress="",
             waitKind="question", block="block:22222222-2222-2222-2222-222222222222", cwd="/home/crew/b", started=2, at=now),
        dict(kind="firstmate", group="root", name="Firstmate", detail="Idle", state="idle", progress="",
             block="block:33333333-3333-3333-3333-333333333333", cwd="/home/crew/root", started=0, at=now),
        dict(kind="worker", group="a", name="Expired", detail="Run tests", state="working", progress="1/2",
             block="block:44444444-4444-4444-4444-444444444444", cwd="/home/crew/e", started=3, at=0),
        dict(kind="worker", group="a", name="NoBlock", detail="Run tests", state="working", progress="1/2",
             block="", cwd="/home/crew/n", started=4, at=now),
    ]
    for index, row in enumerate(rows):
        (folder / f"{index}.json").write_text(json.dumps(row))
    output = subprocess.check_output(
        ["bun", ROOT / "blueprint/maintenance/rex-crew", "--agents"],
        text=True, env={**os.environ, "XDG_RUNTIME_DIR": str(tmp_path)},
    )
    agents = json.loads(output)["result"]["agents"]
    assert [agent["terminal_title_stripped"] for agent in agents] == ["Firstmate", "api", "Login"]
    assert [agent["tokens"]["who"] for agent in agents] == ["firstmate", "api", ""]
    assert [agent["agent_status"] for agent in agents] == ["idle", "blocked", "working"]
    assert [agent["pane_id"] for agent in agents] == [
        "block:33333333-3333-3333-3333-333333333333",
        "block:22222222-2222-2222-2222-222222222222",
        "block:11111111-1111-1111-1111-111111111111",
    ]
    assert [agent["cwd"] for agent in agents] == ["/home/crew/root", "/home/crew/b", "/home/crew/a"]
    assert all(set(agent) == {"pane_id", "agent_status", "cwd", "terminal_title_stripped", "tokens"} for agent in agents)
    assert all(set(agent["tokens"]) == {"who"} for agent in agents)


@needs_bun
def test_rex_box_instructions_are_removed_and_omp_root_status_is_disabled():
    def read(name):
        return (ROOT / name).read_text()

    assert "rex-crew" not in read("SETUP.md")
    assert "rex-crew" not in read("docs/rex.md")
    assert "split-pane" not in read("docs/rex.md")
    configuration = read("docs/configuration.md")
    for phrase in ("#### Two-line crew view", "rex split", "--split=left", "rex-crew --once", "| `rex-crew`"):
        assert phrase not in configuration
    assert "rex-crew --agents" in configuration
    assert "terminal.programStatus: false" in configuration
    assert "rex-crew" not in read("tools/npm/crewship.js")
    assert "rex-crew" not in read("tools/npm/README.md")
    readme = read("README.md")
    highlights = readme.split("## Features", 1)[1].split("\n## ", 1)[0]
    assert "Rex crew view" not in highlights
    assert "Rex sidebar" in highlights and "Activity view" in highlights
    omp = yaml.safe_load(read("blueprint/config/omp.yml"))
    assert omp["terminal"]["programStatus"] is False



@needs_bun
def test_pr_parts():
    full = {"pr": 1537, "issue": "1529", "add": 12847, "del": 3902, "files": 214}
    assert ts(f"m.prParts({json.dumps(full)}, 4)") == {
        "pr": BLANK * 4 + "⎇ 1537",
        "issue": "○ 1529",
        "add": "+12847",
        "del": "−3902",
        "files": "✎ 214",
    }
    # A worker with an issue but no pull request: the issue carries the indent.
    assert ts('m.prParts({issue: "88"}, 2)') == {
        "pr": "",
        "issue": BLANK * 2 + "○ 88",
        "add": "",
        "del": "",
        "files": "",
    }
    assert ts("m.shortstat(' 3 files changed, 84 insertions(+), 12 deletions(-)')") == {
        "files": 3,
        "add": 84,
        "del": 12,
    }
    assert ts("m.shortstat(' 1 file changed, 2 deletions(-)')") == {"files": 1, "add": 0, "del": 2}


@needs_bun
def test_issue_sources():
    assert ts('m.bodyIssue("Refs #1445\\n\\nSummary")') == "1445"
    assert ts('m.bodyIssue("Adds X.\\n\\nFixes #1529 and closes #7")') == "1529"
    assert ts('m.bodyIssue("See #12")') == ""
    record = [
        "- [ ] fix-login - app: fix login (repo: app) (kind: ship)",
        "Implement https://github.com/o/app/issues/1383 in full. Split #1229 first.",
    ]
    assert ts(f"m.recordIssue({json.dumps(record)})") == "1383"
    assert ts('m.recordIssue(["- [ ] x - y (issue 1523) (repo: r)"])') == "1523"
    assert ts('m.recordIssue(["no issue here", ""])') == ""


@needs_bun
def test_pr_owners_from_remotes():
    remotes = (
        "fork\tgit@github.com:alice/webapp.git (fetch)\n"
        "fork\tgit@github.com:alice/webapp.git (push)\n"
        "origin\thttps://github.com/acme/webapp.git (fetch)\n"
        "origin\thttps://github.com/acme/webapp.git (push)\n"
        "mirror\tssh://git@github.com/alice/webapp (fetch)\n"
        "other\thttps://gitlab.com/someone/webapp.git (fetch)\n"
    )
    assert ts(f"m.prOwners({json.dumps(remotes)})") == [
        "{owner}",
        "alice",
        "acme",
    ]
    assert ts('m.prOwners("")') == ["{owner}"]


STUB_GH = """#!/bin/sh
echo "$*" >> "$GH_LOG"
mode=$(cat "$GH_MODE" 2>/dev/null)
[ "$mode" = fail ] && { echo "HTTP 403 rate limit" >&2; exit 1; }
case "$*" in *'If-None-Match: "v1"'*) printf 'HTTP/2.0 304 Not Modified\\r\\nEtag: "v1"\\r\\n\\r\\n'; exit 1;; esac
[ "$mode" = empty ] && { printf 'HTTP/2.0 200 OK\\r\\nEtag: "v0"\\r\\n\\r\\n[]'; exit 0; }
printf 'HTTP/2.0 200 OK\\r\\nEtag: "v1"\\r\\n\\r\\n[{"number": 7}]'
"""


@pytest.fixture
def lookup(tmp_path):
    """lookupPr in a fresh bun process against a stub gh: (run, git, push, gh_calls, cache_dir)."""
    bin_dir = tmp_path / "bin"
    write(bin_dir / "gh", STUB_GH, 0o755)
    log = tmp_path / "gh.log"
    log.touch()
    repo = tmp_path / "repo"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "GH_LOG": str(log),
        "GH_MODE": str(tmp_path / "gh.mode"),
        "CREWSHIP_SIDEBAR_CACHE": str(tmp_path / "cache"),
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    env.pop("FM_TASK_ID", None)

    def git(*args):
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)

    subprocess.run(["git", "init", "-q", "-b", "feat", str(repo)], check=True, env=env)
    git("commit", "-q", "--allow-empty", "-m", "one")
    code = f"import * as m from {json.dumps(str(ROOT / 'blueprint/config/herdr-sidebar.ts'))};"
    code += f"console.log(JSON.stringify(await m.lookupPr({json.dumps(str(repo))})) ?? 'null');"

    def run():
        out = subprocess.run(
            ["bun", "-e", code], capture_output=True, text=True, check=True, env=env
        )
        return json.loads(out.stdout)

    def push():
        bare = tmp_path / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True, env=env)
        git("remote", "add", "origin", str(bare))
        git("push", "-q", "-u", "origin", "feat")

    return run, git, push, lambda: log.read_text().splitlines(), tmp_path / "cache"


def age(cache, ms):
    f = next(cache.glob("*.json"))
    entry = json.loads(f.read_text())
    entry["at"] -= ms
    f.write_text(json.dumps(entry))


@needs_bun
def test_no_pr_lookup_for_the_default_branch_or_a_branch_without_commits(lookup):
    run, git, _, calls, _ = lookup
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    assert run() is None  # feat has no commit beyond origin/main
    git("commit", "-q", "--allow-empty", "-m", "two")
    git("checkout", "-q", "-b", "main")
    assert run() is None  # the default branch itself
    assert calls() == []
    git("checkout", "-q", "feat")
    assert run() == {"number": 7}  # unpushed work still looks up
    assert len(calls()) == 1


@needs_bun
def test_a_missing_pr_is_looked_up_again_within_a_minute(lookup):
    run, _, _, calls, cache = lookup
    (cache.parent / "gh.mode").write_text("empty")
    assert run() is None and run() is None
    assert len(calls()) == 1
    (cache.parent / "gh.mode").write_text("")
    age(cache, 61 * 1000)  # the PR was created; HEAD did not move
    assert run() == {"number": 7}
    assert len(calls()) == 2


@needs_bun
def test_a_failed_lookup_is_not_retried_for_five_minutes(lookup):
    run, _, _, calls, cache = lookup
    (cache.parent / "gh.mode").write_text("fail")
    assert run() is None and run() is None
    assert len(calls()) == 1
    age(cache, 4 * 60 * 1000)
    assert run() is None
    assert len(calls()) == 1
    age(cache, 2 * 60 * 1000)
    assert run() is None
    assert len(calls()) == 2


@needs_bun
def test_pr_lookup_is_shared_and_rare(lookup):
    run, git, push, calls, cache = lookup
    push()
    assert run() == {"number": 7}
    # Other processes on the same branch and HEAD reuse the cache.
    assert run() == {"number": 7} and run() == {"number": 7}
    assert len(calls()) == 1
    # A new local HEAD looks again, with the ETag; the 304 keeps the PR.
    git("commit", "-q", "--allow-empty", "-m", "two")
    assert run() == {"number": 7}
    assert len(calls()) == 2 and "If-None-Match" in calls()[1]
    # Same HEAD, entry older than 10 minutes: looks again.
    age(cache, 11 * 60 * 1000)
    assert run() == {"number": 7}
    assert len(calls()) == 3


def write(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".git").mkdir(parents=True)
    (home / "data").mkdir()
    write(home / "state/fix-login.meta", "kind=ship\n")
    write(home / "state/fix-docs.meta", "kind=ship\n")
    write(home / "state/old.meta", "kind=ship\n")
    # The stub fold lists each status log's own lines as its open decisions.
    # w1, labelled firstmate, is the primary Space: its worker has one fresh
    # decision and one parked hold, which never counts.
    write(
        home / "state/fix-login.status",
        "ask\tneeds-decision\tx\ncaptain-hold-deploy\tneeds-decision\ty\n",
    )
    # Second-level homes: one with a live Space (w4) and one without (w9).
    write(home / "state/api-mate-a1.meta", "kind=secondmate\nherdr_workspace_id=w4\n")
    write(home / "state/gone-mate-g1.meta", "kind=secondmate\nherdr_workspace_id=w9\n")
    write(home / "state/api-mate-a1.status", "a\tneeds-decision\tx\nb\tblocked\ty\n")
    write(
        home / "state/gone-mate-g1.status",
        "c\tneeds-decision\tx\nd\tneeds-decision\ty\ne\tblocked\tz\n",
    )
    write(home / "bin/fm-classify-lib.sh", 'status_open_decisions() { cat "$1"; }\n')
    write(home / "bin/fm-tasks-axi.sh", "#!/bin/sh\n[ \"$1\" = ready ] && echo 'count: 4'\n", 0o755)
    write(home / "bin/fm-supervision-lib.sh", "fm_supervision_unhealthy() { return 0; }\n")

    stub = tmp_path / "stub"
    write(
        stub / "omp",
        "#!/bin/sh\nprintf '%s\\n' '{\"reports\":[],\"accountsWithoutUsage\":[]}'\n",
        0o755,
    )
    log = tmp_path / "reports.jsonl"
    workspaces = tmp_path / "workspaces.json"
    workspaces.write_text(
        json.dumps(
            [
                {"workspace_id": "w1", "label": "firstmate"},
                {"workspace_id": "w2", "label": "firstmate-afk-daemon-1-2-3"},
                {"workspace_id": "w3", "label": "scratch"},
                {"workspace_id": "w4", "label": "2ndmate-api-mate-a1"},
            ]
        )
    )
    panes = [
        {"workspace_id": "w1", "cwd": str(home / "projects/app")},
        {"workspace_id": "w2", "cwd": str(home)},
        {"workspace_id": "w4", "cwd": str(home / "projects/api")},
        # Agent panes, for the mobile layout: the primary home's own omp, one
        # of its workers (Firstmate set its display agent), a pane with
        # nothing to show, one whose labels went stale and one up to date.
        {
            "workspace_id": "w1",
            "pane_id": "w1:p2",
            "agent": "omp",
            "terminal_title": "Planning the release",
            "tokens": {
                "who": "firstmate",
                "pr": "⎇ 1561",
                "add": "+84",
                "del": "−12",
                "files": "✎ 3",
            },
        },
        {
            "workspace_id": "w1",
            "pane_id": "w1:p3",
            "agent": "omp",
            "display_agent": "└ fix-login",
            "tokens": {"pr": BLANK * 4 + "⎇ 1537", "add": "+5"},
        },
        {"workspace_id": "w3", "pane_id": "w3:p1", "agent": "claude"},
        {"workspace_id": "w3", "pane_id": "w3:p2", "agent": "omp", "state_labels": {"idle": "old"}},
        # Herdr stores a display agent trimmed and capped at 80 characters.
        # These sit in the helper space, which has no counts or shares.
        {
            "workspace_id": "w2",
            "pane_id": "w2:p3",
            "agent": "omp",
            "terminal_title": f"  {'t' * 100}  ",
            "display_agent": "t" * 80,
            "tokens": {"who": "firstmate"},
        },
        {
            "workspace_id": "w2",
            "pane_id": "w2:p4",
            "agent": "omp",
            "terminal_title": f"  {'u' * 100}  ",
            "tokens": {"who": "firstmate"},
        },
        {
            "workspace_id": "w2",
            "pane_id": "w2:p5",
            "agent": "omp",
            "terminal_title": "word " * 20 + "tail",
            "display_agent": "word " * 15 + "word",
            "tokens": {"who": "firstmate"},
        },
        {
            "workspace_id": "w2",
            "pane_id": "w2:p6",
            "agent": "omp",
            "terminal_title": "fix\x1b login",
            "display_agent": "fix login",
            "tokens": {"who": "firstmate"},
        },
        {
            "workspace_id": "w2",
            "pane_id": "w2:p7",
            "agent": "omp",
            "terminal_title": " \x00\x07 ",
            "tokens": {"who": "firstmate"},
        },
        {
            "workspace_id": "w2",
            "pane_id": "w2:p8",
            "agent": "omp",
            "terminal_title": "plan\x07 it",
            "tokens": {"who": "firstmate"},
        },
        {
            "workspace_id": "w4",
            "pane_id": "w4:p2",
            "agent": "omp",
            "tokens": {"add": "+1"},
            "state_labels": dict.fromkeys(spaces.STATES, "+1"),
        },
    ]
    state = tmp_path / "panes.json"
    tabs_file = tmp_path / "tabs.json"
    machine_tabs = [
        {
            "agent_status": "unknown",
            "focused": False,
            "label": "1",
            "number": 1,
            "pane_count": 1,
            "tab_id": "w0:t1",
            "workspace_id": "w0",
        },
        {
            "agent_status": "unknown",
            "focused": True,
            "label": "2",
            "number": 2,
            "pane_count": 1,
            "tab_id": "w0:t2",
            "workspace_id": "w0",
        },
    ]
    write(
        stub / "herdr",
        f"""#!/usr/bin/env python3
import json, os, sys
a = sys.argv[1:]
state = {str(state)!r}
tabs_file = {str(tabs_file)!r}

def panes():
    return json.load(open(state)) if os.path.exists(state) else {json.dumps(panes)}

def tabs():
    return json.load(open(tabs_file)) if os.path.exists(tabs_file) else {machine_tabs!r}

if a[:2] == ["workspace", "list"]:
    print(json.dumps({{"result": {{"workspaces": json.load(open({str(workspaces)!r}))}}}}))
elif a[:2] == ["pane", "list"]:
    print(json.dumps({{"result": {{"panes": panes()}}}}))
elif a[:2] == ["tab", "list"]:
    print(json.dumps({{"result": {{"tabs": [t for t in tabs() if t["workspace_id"] == a[3]]}}}}))
elif a[:2] == ["workspace", "report-metadata"]:
    with open({str(log)!r}, "a") as f:
        f.write(json.dumps(a[2:]) + "\\n")
else:
    with open({str(tmp_path / "mobile.jsonl")!r}, "a") as f:
        f.write(json.dumps(a) + "\\n")
    if a[:2] == ["pane", "report-metadata"]:
        # Herdr replaces the reporter's pane record unless the report has a --clear-*
        # flag. A worker's display agent is Firstmate's own record, so it stays.
        every = panes()
        pane = next(p for p in every if p.get("pane_id") == a[2])
        flags = a[5:]
        if not any(f.startswith("--clear-") for f in flags):
            pane.pop("state_labels", None)
            if (pane.get("tokens") or {{}}).get("who"):
                pane.pop("display_agent", None)
        for flag, value in zip(flags, flags[1:]):
            if flag == "--display-agent":
                pane["display_agent"] = value
            if flag == "--state-label":
                key, _, text = value.partition("=")
                pane.setdefault("state_labels", {{}})[key] = text
        if "--clear-state-labels" in flags:
            pane.pop("state_labels", None)
        with open(state, "w") as f:
            json.dump(every, f)
    if a[:2] == ["tab", "rename"]:
        every = tabs()
        next(t for t in every if t["tab_id"] == a[2])["label"] = a[3]
        with open(tabs_file, "w") as f:
            json.dump(every, f)
""",
        0o755,
    )
    monkeypatch.setenv("PATH", f"{stub}:{os.environ['PATH']}")
    monkeypatch.setenv("HERDR_BIN_PATH", str(stub / "herdr"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(spaces, "HERDR", str(stub / "herdr"))
    monkeypatch.setattr(spaces, "CACHE", tmp_path / "cache/crewship")

    def run(
        reporter=lambda: subprocess.run(["python3", str(REPORTER)], check=True, timeout=120),
    ) -> dict[str, dict[str, str | None]]:
        log.unlink(missing_ok=True)
        reporter()
        reported = {}
        for line in log.read_text().splitlines():
            args = json.loads(line)
            tokens = reported.setdefault(args[0], {})
            for flag, value in zip(args[3::2], args[4::2]):
                key, _, text = value.partition("=")
                tokens[key] = text if flag == "--token" else None
        return reported

    return home, run


def test_reporter_counts_from_a_fixture_home(fixture):
    home, run = fixture
    reported = run()
    docs = reported["w1"]
    res = docs.pop("res")
    host = docs.pop("host")
    assert docs == {
        "short": "firstmate",
        # Its own worker's fresh decision only: not the parked hold, not the
        # second-level homes' decisions.
        "decisions": "⚑ 1",
        "crew": "▶ 0/2",
        "queue": "◷ 4",
        "alert": "⚠ watcher silent",
        # No machine workspace: the machine line is its host row instead.
        "machine": None,
        "usage": "7d left \uec82 ░░?░   ?%  \uec81 ░░?░   ?%",
    }
    # Shares of the machine; CPU needs a baseline, so it waits for run two.
    # Herdr's own continuation indent puts it under the name: no padding.
    assert re.fullmatch(r"▤ \d+%  ⛁ \d+%", res)
    # The primary carries the whole-machine line with the agent count. Its
    # width can pass the 40 columns Herdr shows on a continuation row at width 46.
    size = r"[\d.]+/[\d.]+[GT] \d+%"
    assert re.fullmatch(rf"⌂ ▤ {size} ⛁ {size} ◉ \d+/\d+", host)
    # A helper space shows its short name only; everything else is cleared.
    assert reported["w2"] == {"short": "☾ afk"} | dict.fromkeys(spaces.TOKENS[1:])
    # A space with no home is not the primary: CPU and RAM only.
    assert reported["w3"]["res"].startswith("▤ ") and reported["w3"]["host"] is None
    # A second-level home with a live Space counts its own log there; the one
    # without a live Space is counted nowhere.
    assert reported["w4"]["decisions"] == "⚑ 2"

    # Second run: CPU has a baseline now, a zero count is cleared, and a failed
    # source keeps its previous value.
    write(home / "bin/fm-classify-lib.sh", "status_open_decisions() { return 1; }\n")
    (home / "state/fix-login.status").write_text("new\tneeds-decision\tz\n")
    write(home / "bin/fm-supervision-lib.sh", "fm_supervision_unhealthy() { return 1; }\n")
    docs = run()["w1"]
    assert docs["decisions"] == "⚑ 1"
    assert docs["alert"] is None
    assert re.fullmatch(r"⚙ \d+%  ▤ \d+%  ⛁ \d+%", docs["res"])
    assert re.fullmatch(r"⌂ ⚙ \d+% ▤ .+", docs["host"])


def test_host_line_counts_working_agent_panes(fixture, tmp_path):
    home, run = fixture
    panes = [
        {
            "workspace_id": "w1",
            "pane_id": "w1:p1",
            "cwd": str(home),
            "agent": "omp",
            "agent_status": "working",
        },
        {
            "workspace_id": "w1",
            "pane_id": "w1:p2",
            "cwd": str(home),
            "agent": "omp",
            "agent_status": "idle",
        },
        {"workspace_id": "w1", "pane_id": "w1:p3", "cwd": str(home)},
    ]
    (tmp_path / "panes.json").write_text(json.dumps(panes))
    # Agent panes only: the plain shell pane is left out of both counts.
    assert run()["w1"]["host"].endswith(" ◉ 1/2")
    assert run()["w1"]["crew"] == "▶ 1/2"


def test_reporter_forgets_status_logs_it_no_longer_reads(fixture):
    home, run = fixture
    cache_file = home.parent / "cache/crewship/herdr-spaces.json"
    run()
    assert str(home / "state/fix-login.status") in json.loads(cache_file.read_text())["folds"]
    (home / "state/fix-login.meta").unlink()
    run()
    assert set(json.loads(cache_file.read_text())["folds"]) == {
        str(home / "state/api-mate-a1.status")
    }


def test_reporter_counts_no_decisions_without_a_firstmate_space(fixture, tmp_path):
    _, run = fixture
    workspaces = tmp_path / "workspaces.json"
    listed = json.loads(workspaces.read_text())
    listed[0]["label"] = "2ndmate-docs-mate-d1"
    workspaces.write_text(json.dumps(listed))
    reported = run()
    assert {wid: tokens["decisions"] for wid, tokens in reported.items()} == dict.fromkeys(reported)
    # The first listed still carries the machine line.
    assert reported["w1"]["host"].startswith("⌂ ")


def test_a_machine_workspace_carries_the_machine_line_alone(fixture, tmp_path):
    _, run = fixture
    workspaces = tmp_path / "workspaces.json"
    listed = json.loads(workspaces.read_text())
    machine_ws = {"workspace_id": "w0", "label": "machine", "active_tab_id": "w0:t2"}
    workspaces.write_text(json.dumps([machine_ws, *listed]))
    reported = run()
    machine = reported["w0"]
    assert machine.pop("machine").startswith("⌂ ")
    assert machine.pop("usage") == "7d left \uec82 ░░?░   ?%  \uec81 ░░?░   ?%"
    assert machine == dict.fromkeys(k for k in spaces.TOKENS if k not in ("machine", "usage"))
    # Never both: no Space carries the host row under its resource line.
    assert all(tokens["host"] is None for tokens in reported.values())
    assert all(tokens["machine"] is None for wid, tokens in reported.items() if wid != "w0")
    # The mobile layout shows no sidebar rows; the machine's first tab carries
    # the shares instead, though the second is the focused one.
    calls = (tmp_path / "mobile.jsonl").read_text().splitlines()
    renames = [json.loads(c) for c in calls if c.startswith('["tab"')]
    assert len(renames) == 1 and renames[0][:3] == ["tab", "rename", "w0:t1"]
    assert re.fullmatch(r"▤\d+% ⛁\d+%", renames[0][3])


def test_the_machine_tab_is_pinned_throttled_and_never_takes_over_a_name(fixture, tmp_path):
    _, run = fixture
    workspaces = tmp_path / "workspaces.json"
    listed = json.loads(workspaces.read_text())
    machine_ws = {"workspace_id": "w0", "label": "machine", "active_tab_id": "w0:t2"}
    workspaces.write_text(json.dumps([machine_ws, *listed]))
    tabs_file = tmp_path / "tabs.json"
    cache_file = tmp_path / "cache/crewship/herdr-spaces.json"
    calls = tmp_path / "mobile.jsonl"

    def renames():
        lines = calls.read_text().splitlines() if calls.exists() else []
        calls.unlink(missing_ok=True)
        return [c for c in map(json.loads, lines) if c[:2] == ["tab", "rename"]]

    def labels():
        return {t["tab_id"]: t["label"] for t in json.loads(tabs_file.read_text())}

    def set_label(tab_id, label):
        tabs = json.loads(tabs_file.read_text())
        next(t for t in tabs if t["tab_id"] == tab_id)["label"] = label
        tabs_file.write_text(json.dumps(tabs))

    def elapse():
        cache = json.loads(cache_file.read_text())
        cache["machine_tab"]["at"] -= spaces.TAB_TTL
        cache_file.write_text(json.dumps(cache))

    # The first tab, though the second is the focused one; Herdr's own number
    # on it is the reporter's to replace.
    run()
    [rename] = renames()
    assert rename[:3] == ["tab", "rename", "w0:t1"]
    assert re.fullmatch(r"▤\d+% ⛁\d+%", rename[3])
    assert labels() == {"w0:t1": rename[3], "w0:t2": "2"}

    # The shares move every second; the tab waits out the throttle.
    run()
    assert renames() == []

    # Then it follows them, on the same tab whatever the tab order.
    tabs_file.write_text(json.dumps(json.loads(tabs_file.read_text())[::-1]))
    elapse()
    run()
    [rename] = renames()
    assert rename[2] == "w0:t1" and re.fullmatch(r"⚙\d+% ▤\d+% ⛁\d+%", rename[3])

    # A name an operator chose is left alone, however long it has been.
    set_label("w0:t1", "htop")
    elapse()
    run()
    assert renames() == [] and labels()["w0:t1"] == "htop"

    # Back to Herdr's own number, the tab is the reporter's again.
    set_label("w0:t1", "1")
    elapse()
    run()
    assert [r[2] for r in renames()] == ["w0:t1"]
    assert labels()["w0:t2"] == "2"


def test_mobile_layout_carries_the_same_data(fixture, tmp_path):
    _, run = fixture
    run()
    calls = [json.loads(c) for c in (tmp_path / "mobile.jsonl").read_text().splitlines()]
    reports = {c[2]: c[3:] for c in calls if c[:2] == ["pane", "report-metadata"]}

    def labels(text):
        return [a for s in spaces.STATES for a in ("--state-label", f"{s}={text}")]

    home = reports.pop("w1:p2")
    assert home[:6] == [
        "--source",
        "crewship:spaces",
        "--agent",
        "omp",
        "--display-agent",
        "Planning the release",
    ]
    # The home's shares sit between its counts and its alert; CPU waits for
    # the second run's baseline.
    sent = home[6:]
    assert sent[::2] == ["--state-label"] * len(spaces.STATES)
    states, texts = zip(*(s.split("=", 1) for s in sent[1::2]))
    assert list(states) == list(spaces.STATES) and len(set(texts)) == 1
    assert re.fullmatch(r"⚑1 ▶0/2 ◷4 ▤\d+% ⛁\d+% ⚠watcher ⎇1561 \+84 −12 ✎3", texts[0])
    # A worker keeps Firstmate's display agent and shows its size only.
    source = ["--source", "crewship:spaces", "--agent", "omp"]
    assert reports == {
        "w1:p3": source + labels("⎇1537 +5"),
        "w3:p2": source + ["--clear-state-labels"],
        "w2:p4": source + ["--display-agent", "u" * 80],
        "w2:p8": source + ["--display-agent", "plan it"],
    }


def test_mobile_reports_settle_and_follow_a_changed_pane(fixture, tmp_path, monkeypatch):
    _, report = fixture
    calls = tmp_path / "mobile.jsonl"
    state = tmp_path / "panes.json"
    # Live processes can share the fixture's workspace IDs and change its CPU labels.
    monkeypatch.setattr(spaces, "processes", lambda: {})

    def run():
        return report(spaces.main)

    def reports():
        lines = calls.read_text().splitlines() if calls.exists() else []
        calls.unlink(missing_ok=True)
        return {c[2]: c[3:] for c in map(json.loads, lines) if c[:2] == ["pane", "report-metadata"]}

    run()
    assert reports()
    # CPU joins the shares on the second run; after that nothing moves.
    run()
    assert set(reports()) == {"w1:p2"}
    run()
    assert reports() == {}

    # The pane's pull request size changes; its topic stays.
    panes = json.loads(state.read_text())
    next(p for p in panes if p.get("pane_id") == "w1:p2")["tokens"]["add"] = "+90"
    state.write_text(json.dumps(panes))
    run()
    sent = reports()
    assert list(sent) == ["w1:p2"]
    assert sent["w1:p2"][:6] == [
        "--source",
        "crewship:spaces",
        "--agent",
        "omp",
        "--display-agent",
        "Planning the release",
    ]
    texts = {s.partition("=")[2] for s in sent["w1:p2"][7::2]}
    assert len(texts) == 1
    assert re.fullmatch(r"⚑1 ▶0/2 ◷4 ⚙\d+% ▤\d+% ⛁\d+% ⚠watcher ⎇1561 \+90 −12 ✎3", texts.pop())
    run()
    assert reports() == {}


@pytest.mark.parametrize(
    "line, short",
    [
        ("⌂ ⚙ 41% ▤ 18.2/31.0G 59% ⛁ 402/937G 43%", "⚙41% ▤59% ⛁43%"),
        ("⌂ ▤ 1.4/1.9T 100% ⛁ 12/20T 60%", "▤100% ⛁60%"),
    ],
)
def test_machine_tab_shares(line, short):
    assert spaces.shares(line) == short


def test_queue_count_is_cached_until_the_backlog_changes_or_a_minute_passes(tmp_path):
    home = tmp_path / "home"
    calls = tmp_path / "calls"
    write(
        home / "bin/fm-tasks-axi.sh",
        f'#!/bin/sh\necho x >> {calls}\necho "count: $(cat {tmp_path / "ready"})"\n',
        0o755,
    )
    (tmp_path / "ready").write_text("4")
    backlog = home / "data/backlog.md"
    write(backlog, "- [ ] a\n")
    saved = {}

    def calls_made() -> int:
        return len(calls.read_text().splitlines())

    assert spaces.queue(home, saved) == 4 and calls_made() == 1
    # Hit: the ready set moved, but the backlog did not and the minute is not up.
    (tmp_path / "ready").write_text("5")
    assert spaces.queue(home, saved) == 4 and calls_made() == 1
    # The backlog changed: recount.
    os.utime(backlog, ns=(0, backlog.stat().st_mtime_ns + 10**9))
    assert spaces.queue(home, saved) == 5 and calls_made() == 2
    # A minute passed with the backlog unchanged: recount.
    (tmp_path / "ready").write_text("6")
    saved[str(home)][1] -= spaces.QUEUE_TTL + 1
    assert spaces.queue(home, saved) == 6 and calls_made() == 3


def test_space_cpu_leaves_out_a_reaped_child(fixture):
    # A worker in the docs space runs a 6-second build on one core. The reporter
    # samples the build mid-way, then the worker reaps it: the next run counts
    # only live processes' own time, never the build's lifetime again through
    # the worker's child time.
    _, run = fixture
    busy = "import time\nt = time.time()\nwhile time.time() - t < 6: pass"
    worker = subprocess.Popen(
        [
            "python3",
            "-c",
            f"import subprocess, sys, time; subprocess.run([sys.executable, '-c', {busy!r}]); print(flush=True); time.sleep(30)",
        ],
        env={**os.environ, "HERDR_WORKSPACE_ID": "w1"},
        stdout=subprocess.PIPE,
    )
    try:
        time.sleep(5)
        run()
        worker.stdout.readline()
        res = run()["w1"]["res"]
    finally:
        worker.kill()
        worker.wait()
    assert int(re.search(r"⚙ (\d+)%", res)[1]) / 100 * os.cpu_count() < 1.5


@pytest.mark.parametrize(("before", "share"), [(-(10**12), "100%"), (10**12, "0%")])
def test_space_cpu_share_stays_within_0_and_100(fixture, tmp_path, before, share):
    _, run = fixture
    worker = subprocess.Popen(["sleep", "30"], env={**os.environ, "HERDR_WORKSPACE_ID": "w1"})
    try:
        cache = tmp_path / "cache/crewship/herdr-spaces.json"
        write(
            cache,
            json.dumps({"cpu": {"w1": {str(worker.pid): before}}, "cpu_at": time.time() - 10}),
        )
        res = run()["w1"]["res"]
    finally:
        worker.kill()
        worker.wait()
    assert re.search(r"⚙ (\d+%)", res)[1] == share


@pytest.mark.parametrize(
    ("used", "total", "fine", "text"),
    [
        (7.1, 7.8, True, "7.1/7.8G"),
        (18.2, 31.0, True, "18.2/31.0G"),
        (99.9, 99.9, True, "99.9/99.9G"),
        (45.0, 93.1, False, "45/93G"),
        (402, 937, False, "402/937G"),
        (402, 937, True, "402/937G"),
        (1433.6, 1945.6, False, "1.4/1.9T"),
        (12288, 20480, True, "12/20T"),
    ],
)
def test_machine_sizes_stay_short(used, total, fine, text):
    assert spaces.used_of(used * 2**30, total * 2**30, fine) == text


@pytest.mark.parametrize("ram", [9.96, 15.6, 31.0, 99.9, 999.6, 9.96 * 1024])
@pytest.mark.parametrize("disk", [9.96, 93.1, 100.0, 999.0, 9.96 * 1024, 99 * 1024])
def test_machine_line_fits_a_continuation_spaces_row(ram, disk):
    # The 40 columns Herdr shows on a continuation row of a Spaces entry at
    # sidebar width 46, with CPU at 100% and memory and disk at 99%.
    mem = spaces.used_of(ram * 2**30, ram * 2**30, fine=True)
    root = spaces.used_of(disk * 2**30, disk * 2**30)
    assert len(f"⌂ ⚙ 100% ▤ {mem} 99% ⛁ {root} 99%") <= 40


def test_reporter_waits_out_a_failed_disk_measurement(fixture, tmp_path):
    _, run = fixture
    calls = tmp_path / "du-calls"
    write(tmp_path / "stub/du", f"#!/bin/sh\necho x >> {calls}\nexit 1\n", 0o755)
    assert " ⛁ " not in run()["w1"]["res"]
    assert " ⛁ " not in run()["w1"]["res"]
    assert len(calls.read_text().splitlines()) == 1


@pytest.mark.parametrize("slow_command", ["treehouse", "du"])
def test_disk_refresh_budget_keeps_last_good_values_and_reports_later_homes(
    fixture, tmp_path, monkeypatch, slow_command
):
    home, run = fixture
    before = run()
    other = tmp_path / "other"
    shutil.copytree(home, other)
    panes_file = tmp_path / "panes.json"
    panes = json.loads(panes_file.read_text())
    for pane in panes:
        if pane["workspace_id"] == "w4":
            pane["cwd"] = str(other)
    panes_file.write_text(json.dumps(panes))
    for directory in (home, other):
        (directory / "projects/pool").mkdir(parents=True, exist_ok=True)

    cache_file = spaces.CACHE / "herdr-spaces.json"
    cache = json.loads(cache_file.read_text())
    saved_bytes = cache["disk"][str(home)]["bytes"]
    cache["disk"] = {str(h): {"at": 0, "bytes": saved_bytes} for h in (home, other)}
    cache_file.write_text(json.dumps(cache))
    clock = [0]
    monkeypatch.setattr(spaces.time, "monotonic", lambda: clock[0])
    real_run = subprocess.run

    def slow_run(args, **kwargs):
        if args[0] == slow_command:
            clock[0] += kwargs["timeout"]
            raise subprocess.TimeoutExpired(args, kwargs["timeout"])
        return real_run(args, **kwargs)

    monkeypatch.setattr(spaces.subprocess, "run", slow_run)
    reported = run(spaces.main)
    assert clock[0] <= 30
    assert reported["w1"]["res"].split("⛁")[-1] == before["w1"]["res"].split("⛁")[-1]
    assert reported["w4"]["decisions"] == "⚑ 2"
    assert reported["w4"]["queue"] == "◷ 4"
    saved = json.loads(cache_file.read_text())
    assert all(hit["bytes"] == saved_bytes for hit in saved["disk"].values())
    assert saved["disk"][str(other)]["at"] == 0
    run(spaces.main)
    retried = json.loads(cache_file.read_text())
    assert retried["disk"][str(other)]["at"] > 0


def test_deferred_cold_disk_refresh_runs_on_the_next_tick(fixture, monkeypatch):
    _, run = fixture
    monkeypatch.setattr(spaces, "DISK_BUDGET", 0)
    deferred = run(spaces.main)
    assert "⛁" not in deferred["w1"]["res"]
    assert deferred["w4"]["decisions"] == "⚑ 2"

    monkeypatch.setattr(spaces, "DISK_BUDGET", 30)
    refreshed = run(spaces.main)
    assert "⛁" in refreshed["w1"]["res"]
    assert refreshed["w4"]["decisions"] == "⚑ 2"


def worker_log(tmp_path, origin_head=True, commit=True, setup=None, live=""):
    """A worker pane with no pull request: its `report-metadata` calls in order,
    and the `--- <name>` lines that `live` marks. `live` is JS run after session
    start, with the checkout `work`, `tick()` for the 30-second refresh timer (it first moves the clock past the throttle),
    `settled()` to wait out the reports, `mark(name)`, and `fail`, a file whose
    presence makes the stub herdr exit 1."""
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }
    origin, work = tmp_path / "origin", tmp_path / "work"

    def git(*args, cwd=work):
        subprocess.run(["git", *args], cwd=cwd, env=git_env, check=True, capture_output=True)

    origin.mkdir()
    git("init", "-q", "-b", "main", cwd=origin)
    (origin / "base").write_text("a\nb\n")
    git("add", "base", cwd=origin)
    git("commit", "-q", "-m", "base", cwd=origin)
    git("clone", "-q", str(origin), str(work), cwd=tmp_path)
    if not origin_head:
        git("remote", "set-head", "origin", "-d")
    git("checkout", "-q", "-b", "task")
    if commit:
        (work / "f").write_text("x\n")
        git("add", "f")
        git("commit", "-q", "-m", "work")
    if setup:
        setup(work, git)
    log, fail = tmp_path / "herdr.log", tmp_path / "fail"
    log.write_text("")
    write(
        tmp_path / "stub/herdr",
        f'#!/bin/sh\necho "$@" >> {log}\n[ -e {fail} ] && exit 1\necho "{{}}"\n',
        0o755,
    )
    write(tmp_path / "stub/gh", "#!/bin/sh\necho '[]'\n", 0o755)
    ctx = "{hasUI: true, cwd: work, ui: {setTitle() {}}}"
    code = f"""
import ext from {json.dumps(str(ROOT / "blueprint/config/herdr-sidebar.ts"))};
import {{ appendFileSync, readFileSync, rmSync, writeFileSync }} from "node:fs";
const work = {json.dumps(str(work))};
const fail = {json.dumps(str(fail))};
const reports = () => readFileSync({json.dumps(str(log))}, "utf8").split("\\n")
  .filter(line => line.includes("report-metadata")).length;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// Startup sends an empty report and then a populated one. A slow git lookup
// can leave the log quiet between them. Each subsequent tick sends one.
let expected = 2;
const settled = async () => {{
  while (reports() < expected) await sleep(25);
  await sleep(50); // Let the stub exit and the extension release its refresh lock.
  expected++;
}};
const mark = (name) => appendFileSync({json.dumps(str(log))}, `--- ${{name}}\\n`);
const ticks = [];
const setInterval0 = globalThis.setInterval;
globalThis.setInterval = (f, ms) => (ms === 30000 ? (ticks.push(f), {{ unref() {{}} }}) : setInterval0(f, ms));
const realNow = Date.now;
let skew = 0;
Date.now = () => realNow() + skew;
const tick = () => {{ skew += 31000; ticks.forEach((f) => f()); }};
const on = {{}};
ext({{ on: (e, f) => (on[e] = f) }});
on.session_start({{}}, {ctx});
{live}
"""
    env = {k: v for k, v in os.environ.items() if k != "OMPCODE"}
    env.update(
        HERDR_ENV="1",
        HERDR_PANE_ID="p1",
        HERDR_WORKSPACE_ID="w1",
        FM_TASK_ID="t1",
        HERDR_BIN_PATH=str(tmp_path / "stub/herdr"),
        PATH=f"{tmp_path / 'stub'}:{os.environ['PATH']}",
    )
    subprocess.run(["bun", "-e", code], env=env, check=True, timeout=60)
    return [
        line
        for line in log.read_text().splitlines()
        if "report-metadata" in line or line.startswith("---")
    ]


def worker_report(tmp_path, **kwargs):
    """The last report of a worker's pane with no pull request."""
    return worker_log(tmp_path, **kwargs)[-1]


@needs_bun
def test_worker_shows_its_size_before_a_pull_request(tmp_path):
    report = worker_report(tmp_path)
    assert f"add={BLANK * 2}+1" in report
    assert "del=−0" in report
    assert "files=✎ 1" in report
    assert "--clear-token pr" in report


@needs_bun
def test_worker_without_origin_head_falls_back_to_origin_main(tmp_path):
    report = worker_report(tmp_path, origin_head=False)
    assert "files=✎ 1" in report


@needs_bun
def test_worker_without_any_base_ref_shows_no_size(tmp_path):
    def drop_main(work, git):
        git("update-ref", "-d", "refs/remotes/origin/main")

    report = worker_report(tmp_path, origin_head=False, setup=drop_main)
    for part in ("add", "del", "files"):
        assert f"--clear-token {part}" in report


@needs_bun
def test_worker_with_an_empty_diff_shows_no_size(tmp_path):
    report = worker_report(tmp_path, commit=False)
    for part in ("add", "del", "files"):
        assert f"--clear-token {part}" in report


@needs_bun
def test_worker_size_counts_uncommitted_staged_and_untracked_work(tmp_path):
    def edit(work, git):
        (work / "base").write_text("a\nc\nd\n")  # unstaged: +2 −1
        (work / "staged").write_text("s\n")
        git("add", "staged")  # staged: +1
        (work / "new").write_text("n1\nn2")  # untracked, no final newline: +2
        (work / ".gitignore").write_text("ignored\n")  # untracked: +1
        (work / "ignored").write_text("skip\n")
        (work / "binary").write_bytes(b"\0\n")  # untracked binary: a file, no lines
        (work / "link").symlink_to("new")  # untracked symlink: one line

    report = worker_report(tmp_path, setup=edit)
    # f (committed), base, staged, new, .gitignore, binary, link
    assert f"add={BLANK * 2}+8" in report
    assert "del=−1" in report
    assert "files=✎ 7" in report


@needs_bun
def test_worker_size_never_rewrites_the_index(tmp_path):
    before = []

    def touch(work, git):
        os.utime(
            work / "base", (1, 1)
        )  # stale stat info: a plain `git diff` would refresh the index
        before.append((work / ".git/index").read_bytes())

    worker_report(tmp_path, setup=touch)
    assert (tmp_path / "work/.git/index").read_bytes() == before[0]


@needs_bun
def test_worker_size_follows_edits_without_a_turn_end(tmp_path):
    live = """
await settled();
writeFileSync(`${work}/live`, "l1\\nl2\\n");
mark("edited");
tick();
await settled();
mark("idle");
tick();
await settled();
"""
    log = worker_log(tmp_path, live=live)
    edited, idle = log.index("--- edited"), log.index("--- idle")
    assert "files=✎ 1" in log[edited - 1]
    assert len(log[edited + 1 : idle]) == 1
    assert f"add={BLANK * 2}+3" in log[edited + 1]
    assert "files=✎ 2" in log[edited + 1]
    assert log[idle + 1 :] == [log[edited + 1]]  # unchanged size is re-reported


@needs_bun
def test_worker_retries_a_size_report_that_failed(tmp_path):
    live = """
await settled();
writeFileSync(`${work}/live`, "l\\n");
writeFileSync(fail, "");
mark("failing");
tick();
await settled();
rmSync(fail);
mark("recovered");
tick();
await settled();
"""
    log = worker_log(tmp_path, live=live)
    failing, recovered = log.index("--- failing"), log.index("--- recovered")
    assert len(log[failing + 1 : recovered]) == 1
    assert len(log[recovered + 1 :]) == 1
    assert "files=✎ 2" in log[recovered + 1]


client_spec = importlib.util.spec_from_file_location(
    "sidebar_to_client", ROOT / "blueprint/maintenance/herdr-sidebar-to-client.py"
)
to_client = importlib.util.module_from_spec(client_spec)
client_spec.loader.exec_module(to_client)

HOST_CONFIG = """[ui]
sidebar_width = 46
sidebar_max_width = 56

[ui.sidebar.agents]
rows = [
  [
    { token = "$who", fg = "#cba6f7" },
  ],
]

[ui.sidebar.spaces]
rows = [
  [
    { token = "$short", bold = true },
  ],
]

[theme.custom]
sidebar_bg = "reset"
"""


@pytest.mark.parametrize(
    "local",
    [
        "",
        'onboarding = false\n\n[ui]\nsidebar_width = 30\nagent_panel_sort = "spaces"\n\n'
        '[ui.sidebar.agents]\nrows = [["state_icon"]]\n\n[theme.custom]\naccent = "#ffffff"\n\n[keys]\nprefix = "ctrl+b"\n',
    ],
)
def test_client_gets_the_host_sidebar_layout_and_keeps_its_own_settings(local):
    merged = to_client.merge(local, HOST_CONFIG)
    assert to_client.merge(merged, HOST_CONFIG) == merged
    got, host = tomllib.loads(merged), tomllib.loads(HOST_CONFIG)
    assert got["ui"]["sidebar"] == host["ui"]["sidebar"]
    assert got["ui"]["sidebar_width"] == 46
    assert got["ui"]["sidebar_max_width"] == 56
    assert got["theme"]["custom"]["sidebar_bg"] == "reset"
    if local:
        assert got["onboarding"] is False
        assert got["ui"]["agent_panel_sort"] == "spaces"
        assert got["theme"]["custom"]["accent"] == "#ffffff"
        assert got["keys"] == {"prefix": "ctrl+b"}


def test_client_script_creates_the_config_dir_and_surfaces_ssh_errors(tmp_path):
    stub = tmp_path / "bin"
    stub.mkdir()
    (tmp_path / "host.toml").write_text(HOST_CONFIG)
    ssh = stub / "ssh"
    env = {**os.environ, "PATH": f"{stub}:{os.environ['PATH']}"}
    target = tmp_path / "fresh" / "herdr" / "config.toml"
    script = [
        "python3",
        str(ROOT / "blueprint/maintenance/herdr-sidebar-to-client.py"),
        "host",
        str(target),
    ]

    ssh.write_text(f"#!/bin/sh\ncat {tmp_path / 'host.toml'}\n")
    ssh.chmod(0o755)
    subprocess.run(script, env=env, check=True, capture_output=True)
    assert tomllib.loads(target.read_text())["ui"]["sidebar_width"] == 46

    ssh.write_text("#!/bin/sh\necho 'ssh: Could not resolve hostname host' >&2\nexit 255\n")
    failed = subprocess.run(script, env=env, capture_output=True, text=True)
    assert failed.returncode == 1
    assert failed.stderr == "ssh: Could not resolve hostname host\n"


def limit(fraction, window="7d", tier=None):
    scope = {"windowId": window, **({"tier": tier} if tier else {})}
    return {"scope": scope, "amount": {"usedFraction": fraction}, "status": "ok"}


def usage_account(provider, *fractions):
    return {"provider": provider, "limits": [limit(f) for f in fractions]}


def test_provider_shows_the_shared_weekly_window_left_as_the_account_mean():
    # omp's real shape: a nearly full five-hour window and an exhausted model
    # tier must not hide the shared weekly window that gates every model.
    a = usage_account("anthropic", 0.6)
    a["limits"] += [limit(0.99, "5h"), limit(1, tier="fable")]
    b = usage_account("anthropic", 0.3)
    assert spaces.usage_left([a, b]) == 55
    assert spaces.usage_left([usage_account("anthropic", 1), b]) == 35


def test_aliases_count_once_and_organizations_stay_separate():
    a, alias = usage_account("anthropic", 0.8), usage_account("anthropic", 0.9)
    b, c = usage_account("anthropic", 0.2), usage_account("anthropic", 0.2)
    a["metadata"] = alias["metadata"] = {"accountId": "work"}
    b["metadata"], c["metadata"] = (
        {"accountId": "x", "orgId": "1"},
        {"accountId": "x", "orgId": "2"},
    )
    assert spaces.usage_left([a, alias, b, c]) == 57


@pytest.mark.parametrize("fraction", [None, -0.1, 1.01, True, "0.4", float("nan")])
def test_unmeasured_account_never_becomes_a_percentage(fraction):
    assert spaces.usage_left([usage_account("anthropic", fraction)]) is None


def test_unknown_or_missing_weekly_window_withholds_the_provider():
    a, b = usage_account("openai-codex", 0.8), usage_account("openai-codex", 0.2)
    b["limits"][0]["status"] = "unknown"
    assert spaces.usage_left([a, b]) is None
    short_only = {"provider": "anthropic", "limits": [limit(0.1, "5h")]}
    assert spaces.usage_left([usage_account("anthropic", 0.2), short_only]) is None


@pytest.mark.parametrize("age", [200, 3600, 3601])
@pytest.mark.parametrize(
    "error",
    [subprocess.TimeoutExpired("omp", 60), subprocess.CalledProcessError(1, "omp")],
)
def test_failed_usage_refresh_keeps_last_good_percentages(monkeypatch, age, error):
    now = 1000 + age
    monkeypatch.setattr(spaces.time, "time", lambda: now)
    cache = {"usage": {"at": 1000, "pct": {"anthropic": 15, "openai-codex": 0}}}
    calls = []

    def fail(*args, **kwargs):
        calls.append(args)
        raise error

    monkeypatch.setattr(spaces, "run", fail)
    expected = f"7d left {spaces.CLAUDE} ▰▱▱▱  15%  {spaces.OPENAI} ▱▱▱▱   0%"
    if age > 3600:
        expected = expected.replace("7d left ", "7d stale ").replace("%  ", "% ")
    assert spaces.usage_row(cache) == expected
    assert cache["usage"]["at"] == 1000
    spaces.usage_row(cache)
    assert len(calls) == 1

    now += spaces.USAGE_TTL
    report = {"reports": [usage_account("anthropic", 0.5), usage_account("openai-codex", 0.2)]}
    monkeypatch.setattr(spaces, "run", lambda *a, **kw: json.dumps(report))
    assert spaces.usage_row(cache) == (
        f"7d left {spaces.CLAUDE} ▰▰▱▱  50%  {spaces.OPENAI} ▰▰▰▱  80%"
    )


@pytest.mark.parametrize("section", ["reports", "accountsWithoutUsage"])
def test_usage_row_ignores_unknown_providers(monkeypatch, section):
    report = {"reports": [usage_account("anthropic", 0.85), usage_account("openai-codex", 1)]}
    monkeypatch.setattr(spaces, "run", lambda *a, **kw: json.dumps(report))
    expected = spaces.usage_row({})
    report.setdefault(section, []).append({"provider": "inception"})
    assert spaces.usage_row({}) == expected


def test_workspace_counts_exclude_idle_blocked_shells_and_other_workspaces(fixture, tmp_path):
    home, run = fixture
    panes = [
        {"workspace_id": "w1", "agent": "omp", "agent_status": state, "cwd": str(home)}
        for state in ("working", "idle", "blocked", "unknown")
    ]
    panes += [
        {"workspace_id": "w1", "cwd": str(home), "agent_status": "working"},
        {"workspace_id": "w4", "agent": "omp", "agent_status": "working", "cwd": str(home)},
    ]
    for n, pane in enumerate(panes):
        pane["pane_id"] = f"p{n}"
    (tmp_path / "panes.json").write_text(json.dumps(panes))
    reported = run()
    assert reported["w1"]["crew"] == "▶ 1/4"
    assert reported["w4"]["crew"] == "▶ 1/1"
    assert reported["w1"]["host"].endswith("◉ 2/5")


def test_usage_refresh_is_bounded_and_failure_keeps_old_percentages(fixture, tmp_path):
    _, run = fixture
    rows = [
        usage_account("anthropic", 0.25),
        usage_account("openai-codex", 0.2),
        usage_account("openai-codex", 0.8),
    ]
    write(
        tmp_path / "stub/omp",
        f"#!/bin/sh\nprintf '%s\\n' '{json.dumps({'reports': rows})}'\n",
        0o755,
    )
    expected = "7d left \uec82 ▰▰▰▱  75%  \uec81 ▰▰▱▱  50%"
    assert run()["w1"]["usage"] == expected
    write(tmp_path / "stub/omp", "#!/bin/sh\nexit 2\n", 0o755)
    assert run()["w1"]["usage"] == expected
    path = tmp_path / "cache/crewship/herdr-spaces.json"
    cache = json.loads(path.read_text())
    cache["usage"]["checked_at"] -= spaces.USAGE_TTL
    path.write_text(json.dumps(cache))
    assert run()["w1"]["usage"] == expected


def test_unreported_account_preserves_unknown_provider_usage(fixture, tmp_path):
    _, run = fixture
    report = {
        "reports": [usage_account("anthropic", 0.1), usage_account("openai-codex", 0)],
        "accountsWithoutUsage": [{"provider": "anthropic", "accountId": "missing"}],
    }
    write(
        tmp_path / "stub/omp",
        f"#!/bin/sh\nprintf '%s\\n' '{json.dumps(report)}'\n",
        0o755,
    )
    assert run()["w1"]["usage"] == "7d left \uec82 ░░?░   ?%  \uec81 ▰▰▰▰ 100%"


@pytest.mark.parametrize("width", [46, 38])
@pytest.mark.parametrize("fraction", [0, 0.5, 1, None])
def test_emitted_provider_halves_fit_sidebar_content_width(fixture, tmp_path, width, fraction):
    _, run = fixture
    report = {
        "reports": [
            usage_account("anthropic", fraction),
            usage_account("openai-codex", fraction),
        ]
    }
    write(
        tmp_path / "stub/omp",
        f"#!/bin/sh\nprintf '%s\\n' '{json.dumps(report)}'\n",
        0o755,
    )
    row = run()["w1"]["usage"]
    halves = row[8:19], row[21:]
    assert len(row) <= width - 6
    assert row[:8] == "7d left " and [len(h) for h in halves] == [11, 11]
    assert [h[0] for h in halves] == ["\uec82", "\uec81"]
    assert all(h[1] == h[6] == " " and h[-1] == "%" for h in halves)
    if fraction is None:
        assert [h[2:6] for h in halves] == ["░░?░"] * 2
        assert [h[7:] for h in halves] == ["  ?%"] * 2
    else:
        filled = round((1 - fraction) * 4)
        assert [h[2:6] for h in halves] == ["▰" * filled + "▱" * (4 - filled)] * 2
        percent = f"{(1 - fraction) * 100:.0f}%".rjust(4)
        assert [h[7:] for h in halves] == [percent] * 2
