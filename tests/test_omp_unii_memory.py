"""blueprint/config/omp-unii-memory.ts with apps/imessage/memory.ts beside it, run under bun: the view returns after a compaction."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]

pytestmark = pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")


def test_view_returns_after_compaction(tmp_path):
    ext = tmp_path / "fm-unii-memory.ts"
    ext.write_text((ROOT / "blueprint/config/omp-unii-memory.ts").read_text())
    (tmp_path / "fm-unii-memory").mkdir()
    shutil.copy(ROOT / "apps/imessage/memory.ts", tmp_path / "fm-unii-memory/memory.ts")
    shutil.copy(ROOT / "apps/imessage/ste.ts", tmp_path / "fm-unii-memory/ste.ts")
    code = f"""
import ext from {json.dumps(str(ext))};
const h = {{}};
ext({{ on: (n, f) => (h[n] = f), registerTool: () => {{}}, zod: {{ object: () => ({{}}), number: () => ({{ int: () => ({{}}) }}) }} }});
const ctx = {{ hasUI: true, agent: {{ kind: "main" }}, sessionManager: {{ getBranch: () => [], getSessionId: () => "s1" }} }};
h.session_start({{}}, ctx);
h.message_end({{ message: {{ role: "user", content: "the vault code is PLUM-4471" }} }}, ctx);
const before = await h.before_agent_start({{}}, ctx);
h.session_compact();
const after = await h.before_agent_start({{}}, ctx);
console.log(JSON.stringify({{ before: before ?? null, view: after?.message?.content ?? "" }}));
"""
    out = subprocess.run(
        ["bun", "-e", code],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": str(Path(shutil.which("bun")).parent), "FM_HOME": str(tmp_path / "home")},
    )
    got = json.loads(out.stdout)
    assert got["before"] is None
    assert "PLUM-4471" in got["view"]
    assert any((tmp_path / "home/state/unii/s1").glob("**/*.jsonl")), (
        "the log must sit in a per-session directory"
    )


def test_print_mode_logs_nothing(tmp_path):
    ext = tmp_path / "fm-unii-memory.ts"
    ext.write_text((ROOT / "blueprint/config/omp-unii-memory.ts").read_text())
    (tmp_path / "fm-unii-memory").mkdir()
    shutil.copy(ROOT / "apps/imessage/memory.ts", tmp_path / "fm-unii-memory/memory.ts")
    shutil.copy(ROOT / "apps/imessage/ste.ts", tmp_path / "fm-unii-memory/ste.ts")
    code = f"""
import ext from {json.dumps(str(ext))};
const h = {{}};
ext({{ on: (n, f) => (h[n] = f), registerTool: () => {{}}, zod: {{ object: () => ({{}}), number: () => ({{ int: () => ({{}}) }}) }} }});
const ctx = {{ hasUI: false, agent: {{ kind: "main" }}, sessionManager: {{ getBranch: () => [], getSessionId: () => "s1" }} }};
h.session_start({{}}, ctx);
h.message_end({{ message: {{ role: "user", content: "hello" }} }}, ctx);
"""
    subprocess.run(
        ["bun", "-e", code],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": str(Path(shutil.which("bun")).parent), "FM_HOME": str(tmp_path / "home")},
    )
    assert not list((tmp_path / "home").glob("**/*.jsonl"))


def test_view_stays_capped_when_summaries_fall_behind(tmp_path):
    """Without built summaries memory.ts cannot merge lines, so the injected view must cap itself."""
    ext = tmp_path / "fm-unii-memory.ts"
    ext.write_text((ROOT / "blueprint/config/omp-unii-memory.ts").read_text())
    (tmp_path / "fm-unii-memory").mkdir()
    shutil.copy(ROOT / "apps/imessage/memory.ts", tmp_path / "fm-unii-memory/memory.ts")
    shutil.copy(ROOT / "apps/imessage/ste.ts", tmp_path / "fm-unii-memory/ste.ts")
    # 600 stored messages, each with its own line but no merged parents, then 50 with no summary yet.
    session = tmp_path / "home/state/unii/s1"
    (session / "main").mkdir(parents=True)
    (session / "tree").mkdir()
    texts = [f"note {i} " + "x" * 400 for i in range(600)] + ["y" * 900] * 50
    (session / "main/2026-01-01.jsonl").write_text(
        "".join(
            json.dumps({"i": i, "kind": "owner", "text": t, "size": len(t), "date": ""}) + "\n"
            for i, t in enumerate(texts)
        )
    )
    (session / "tree/2026-01-01.jsonl").write_text(
        "".join(
            json.dumps({"l": 0, "i": i, "text": t, "size": len(t)}) + "\n"
            for i, t in enumerate(texts[:600])
        )
    )
    # The summarizer is down until 2100.
    (session / "retry.json").write_text(json.dumps({"failures": 1, "nextAllowed": 4102444800000}))
    code = f"""
import ext from {json.dumps(str(ext))};
const h = {{}};
ext({{ on: (n, f) => (h[n] = f), registerTool: () => {{}}, zod: {{ object: () => ({{}}), number: () => ({{ int: () => ({{}}) }}) }} }});
const ctx = {{ hasUI: true, agent: {{ kind: "main" }}, sessionManager: {{ getBranch: () => [], getSessionId: () => "s1" }} }};
h.session_start({{}}, ctx);
h.session_compact();
const after = await h.before_agent_start({{}}, ctx);
console.log(JSON.stringify(after.message.content));
process.exit(0);
"""
    out = subprocess.run(
        ["bun", "-e", code],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": str(Path(shutil.which("bun")).parent), "FM_HOME": str(tmp_path / "home")},
    )
    view = json.loads(out.stdout)
    assert len(view) <= 64_000
    assert "0+1|note 0 " in view, "the oldest lines stay"
    assert "599+1|note 599 " in view, "the newest summaries stay"
    assert "lines left out" in view
    assert view.count("not summarized yet") == 1, "a run of unbuilt lines folds into one"
    assert "messages 600 to 649 are not summarized yet" in view


def test_healthy_view_merges_old_lines_and_drops_none(tmp_path):
    """With every summary built, memory.ts merges old lines to fit, so the cap leaves nothing out."""
    ext = tmp_path / "fm-unii-memory.ts"
    ext.write_text((ROOT / "blueprint/config/omp-unii-memory.ts").read_text())
    (tmp_path / "fm-unii-memory").mkdir()
    shutil.copy(ROOT / "apps/imessage/memory.ts", tmp_path / "fm-unii-memory/memory.ts")
    shutil.copy(ROOT / "apps/imessage/ste.ts", tmp_path / "fm-unii-memory/ste.ts")
    session = tmp_path / "home/state/unii/s1"
    (session / "main").mkdir(parents=True)
    (session / "tree").mkdir()
    # 180 lines take about 88 KB: over the cap, but under the 96 KB where memory.ts merges by default.
    text = "z" * 480
    (session / "main/2026-01-01.jsonl").write_text(
        "".join(
            json.dumps({"i": i, "kind": "owner", "text": text, "size": 480, "date": ""}) + "\n"
            for i in range(180)
        )
    )
    (session / "tree/2026-01-01.jsonl").write_text(
        "".join(
            json.dumps({"l": level, "i": i, "text": text, "size": 480}) + "\n"
            for level in range(8)
            for i in range(180 >> level)
        )
    )
    code = f"""
import ext from {json.dumps(str(ext))};
const h = {{}};
ext({{ on: (n, f) => (h[n] = f), registerTool: () => {{}}, zod: {{ object: () => ({{}}), number: () => ({{ int: () => ({{}}) }}) }} }});
const ctx = {{ hasUI: true, agent: {{ kind: "main" }}, sessionManager: {{ getBranch: () => [], getSessionId: () => "s1" }} }};
h.session_start({{}}, ctx);
h.message_end({{ message: {{ role: "user", content: "newest" }} }}, ctx);
h.session_compact();
const after = await h.before_agent_start({{}}, ctx);
console.log(JSON.stringify(after.message.content));
process.exit(0);
"""
    out = subprocess.run(
        ["bun", "-e", code],
        capture_output=True,
        text=True,
        check=True,
        env={"PATH": str(Path(shutil.which("bun")).parent), "FM_HOME": str(tmp_path / "home")},
    )
    view = json.loads(out.stdout)
    assert len(view) <= 64_000
    assert "lines left out" not in view
    spans = [line.split("|")[0].split("+") for line in view.splitlines()[1:]]
    assert sum(int(n) for _, n in spans) == 181, "every message is covered"
