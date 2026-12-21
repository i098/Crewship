"""The iMessage bridge (docs/imessage.md): the send command's options and the service's pure decisions.

No test talks to Photon: curl is a stand-in that records its arguments, apps/imessage/desk.ts holds
the decisions bridge.ts makes, free of spectrum-ts, and the outage test runs bridge.ts against a
fake spectrum-ts whose upstream returns UNAVAILABLE.
"""

import functools
import hashlib
import importlib.util
import itertools
import json
import os
import re
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import tempfile
import time
import zlib
from http.client import HTTPConnection
from pathlib import Path

import pytest
import yaml
from jinja2 import Environment

ROOT = Path(__file__).parents[1]
SEND = ROOT / "apps/imessage/fm-imessage"


@pytest.mark.parametrize("backend", ["instagrapi", "graph"])
@pytest.mark.parametrize("desk_v2", [None, False, True])
@pytest.mark.parametrize("desk_session", [None, False, True])
@pytest.mark.parametrize("rex_alerts", [None, False, True])
@pytest.mark.parametrize("unit,binary,args", [
    ("fm-imessage@", "bun", ["bridge.ts"]),
    ("fm-cards-tunnel", "cloudflared", [
        "tunnel", "--config", "/dev/null", "--no-autoupdate", "--metrics", "127.0.0.1:20242", "run",
    ]),
])
def test_service_loads_shell_secrets_without_systemd_parsing(tmp_path, unit, binary, args, backend, desk_v2, desk_session,
                                                             rex_alerts):
    home = tmp_path / "home with spaces"
    local_bin = home / ".local/bin"
    local_bin.mkdir(parents=True)
    (home / "super.env").write_text("export EXPORTED_SECRET='fake export value'\nCARD_TOKEN='fake token value'\n")
    executable = local_bin / binary
    executable.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        "print(json.dumps([os.environ.get('EXPORTED_SECRET'), os.environ.get('CARD_TOKEN'), "
        "os.environ.get('TUNNEL_TOKEN'), sys.argv[1:]]))\n"
    )
    executable.chmod(0o755)
    env = Environment()
    env.filters["comment"] = lambda text: "# " + text
    env.filters["dirname"] = os.path.dirname
    env.filters["ternary"] = lambda value, yes, no: yes if value else no
    rendered = env.from_string(
        (ROOT / f"blueprint/ansible/templates/{unit}.service.j2").read_text()
    ).render(
        ansible_managed="test",
        crewship_cfg={"imessage": {"owner": "", "cards": {"url": "https://cards.example.com"},
                                   **({} if desk_v2 is None else {"desk_v2": desk_v2}),
                                   **({} if desk_session is None else {"desk_session": desk_session}),
                                   **({} if rex_alerts is None else {"rex_alerts": rex_alerts})}},
        crewship_local_bin=str(local_bin), crewship_imessage_dir=str(home),
        crewship_firstmate_dir=str(home), crewship_imessage_desk_provider="omp",
        crewship_imessage_desk_model="test", crewship_imessage_desk_reasoning="off",
        crewship_imessage_supervisor_model="", crewship_imessage_owner_name="the owner",
        crewship_instagram_dm_backend=backend, crewship_imessage_card_port=8767,
        crewship_instagram_dm_session="/example/instagram/session.json",
        crewship_instagram_dm_operator="test",
        crewship_instagram_dm_log="/example/instagram/dm.log",
        crewship_instagram_dm_notify="",
        crewship_imessage_card_tunnel_token_env="CARD_TOKEN",
        crewship_imessage_card_metrics="127.0.0.1:20242",
    )
    environment_files = []
    for line in rendered.splitlines():
        directive, separator, value = line.partition("=")
        if separator and directive.strip() == "EnvironmentFile":
            environment_files.extend(
                Path(path.removeprefix("-")) for path in shlex.split(value)
            )
    assert all(path.name != "super.env" for path in environment_files)
    assert environment_files == (
        [Path("/example/instagram/dm.env")]
        if unit == "fm-imessage@" and backend == "graph" else []
    )
    command = next(line.removeprefix("ExecStart=") for line in rendered.splitlines()
                   if line.startswith("ExecStart="))
    result = subprocess.run(
        shlex.split(command.replace("$$", "$")), env={**os.environ, "HOME": str(home)},
        capture_output=True, text=True, check=True,
    )
    assert json.loads(result.stdout) == [
        "fake export value", "fake token value",
        "fake token value" if binary == "cloudflared" else None, args,
    ]
    assert result.stderr == ""
    if unit == "fm-imessage@":
        assert f'Environment="FM_IMESSAGE_DESK_V2={str(bool(desk_v2)).lower()}"' in rendered
        expected_session = "true" if desk_session is None else str(desk_session).lower()
        assert f'Environment="FM_IMESSAGE_DESK_SESSION={expected_session}"' in rendered
        assert f'Environment="FM_IMESSAGE_REX_ALERTS={str(bool(rex_alerts)).lower()}"' in rendered
        assert 'Environment="FM_IMESSAGE_LOCATION_FEATURES=false"' in rendered
        assert "Environment=FM_IMESSAGE_DESK_SANDBOX=1" in rendered
        assert f'Environment="FM_IMESSAGE_DIR={home}"' in rendered
        assert f'Environment="FM_IMESSAGE_DEPLOY_TOOL={local_bin}/imessage-deploy.ts"' in rendered


def send(tmp_path, *args):
    """Run fm-imessage with a curl stand-in; return the result and the recorded curl calls."""
    calls = tmp_path / "curl-calls"
    (tmp_path / "curl").write_text(f'#!/bin/bash\necho "$*" >> {calls}\ncat >/dev/null\n')
    (tmp_path / "curl").chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "FM_IMESSAGE_WAIT_S": "0"}
    result = subprocess.run(
        [str(SEND), *args], input="", capture_output=True, text=True, env=env, timeout=10
    )
    return result, calls.read_text().splitlines() if calls.exists() else []


def test_text_goes_to_send(tmp_path):
    result, calls = send(tmp_path, "hello")
    assert result.returncode == 0
    assert len(calls) == 1 and calls[0].endswith("http://127.0.0.1:8765/send")


def retrying_send(tmp_path, answers, *args, wait="20"):
    """Run fm-imessage against a curl stand-in that answers each call as listed: "refused" (exit 7), "stopping" (503 body, exit 22), "muted" (503 other body, exit 22), "broken" (500 body, exit 22), "ok"."""
    (tmp_path / "answers").write_text("\n".join(answers))
    (tmp_path / "curl").write_text(
        f'#!/bin/bash\nn=$(($(cat {tmp_path}/n 2>/dev/null || echo 0) + 1)); echo $n > {tmp_path}/n\n'
        f'cat >> {tmp_path}/bodies; echo >> {tmp_path}/bodies\n'
        f'case $(sed -n "${{n}}p" {tmp_path}/answers) in refused) exit 7 ;; stopping) printf stopping; exit 22 ;; muted) printf "nothing queued: muted"; exit 22 ;; broken) printf "internal error"; exit 22 ;; *) echo queued; exit 0 ;; esac\n')
    (tmp_path / "curl").chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "FM_IMESSAGE_WAIT_S": wait}
    result = subprocess.run([str(SEND), *args], input="", capture_output=True, text=True, env=env, timeout=60)
    return result, int((tmp_path / "n").read_text()), (tmp_path / "bodies").read_text().splitlines()


@pytest.mark.parametrize("args", [("--", "hello"), ("--react", "x"), ("--typing",)])
def test_a_send_during_a_handover_is_retried_and_queued_once(tmp_path, args):
    result, calls, bodies = retrying_send(tmp_path, ["refused", "stopping", "ok"], *args)
    assert result.returncode == 0 and "queued" in result.stdout
    assert calls == 3 and len(set(bodies)) == 1  # the same bytes each time, and the third answer ended it


def test_a_real_refusal_is_not_retried_and_a_handover_that_outlasts_the_wait_fails(tmp_path):
    (tmp_path / "bad").mkdir()
    result, calls, _ = retrying_send(tmp_path / "bad", ["stopping"] * 5, "--", "hello", wait="0")
    assert result.returncode != 0 and calls == 1
    (tmp_path / "other").mkdir()
    result, calls, _ = retrying_send(tmp_path / "other", ["refused"] * 3 + ["ok"], "--", "hello", wait="2")
    assert result.returncode != 0 and 1 < calls < 4


@pytest.mark.parametrize("answer", ["muted", "broken"])
def test_a_refusal_that_is_not_a_handover_returns_at_once(tmp_path, answer):
    result, calls, _ = retrying_send(tmp_path, [answer, "ok"], "--", "hello", wait="20")
    assert result.returncode != 0 and calls == 1


@pytest.mark.parametrize("option", ["--bogus", "-x", "--typo=1"])
@pytest.mark.parametrize("options", [[], ["--reply", "1"], ["--no-thread"]])
def test_unknown_option_sends_nothing(tmp_path, option, options):
    result, calls = send(tmp_path, *options, option, "--", "hello")
    assert result.returncode == 2
    assert "nothing sent" in result.stderr
    assert calls == []


def test_reply_threads_to_an_earlier_text(tmp_path):
    result, calls = send(tmp_path, "--reply", "3", "that one")
    assert result.returncode == 0
    assert len(calls) == 1 and calls[0].endswith("http://127.0.0.1:8765/send?reply=3")


@pytest.mark.parametrize("n", [None, "", "0", "11", "-1", "2x", "03"])
def test_reply_needs_a_kept_text_number(tmp_path, n):
    result, calls = send(tmp_path, "--reply", *([n] if n is not None else []))
    assert result.returncode == 2
    assert "nothing sent" in result.stderr
    assert calls == []


@pytest.mark.parametrize("option", ["--help", "-h"])
def test_help_sends_nothing(tmp_path, option):
    result, calls = send(tmp_path, option)
    assert result.returncode == 0
    assert "Usage: fm-imessage" in result.stdout
    assert calls == []


def png(width, height):
    """A black grayscale PNG of that size, built by hand so no image tool is needed."""

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    rows = (b"\0" * (width + 1)) * height
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def test_image_goes_to_image_with_its_caption_and_thread_options(tmp_path):
    photo = tmp_path / "my \"shot\".PNG"
    photo.write_bytes(png(2, 2))
    result, calls = send(tmp_path, "--reply", "2", "--image", str(photo), "look", "here")
    assert result.returncode == 0
    assert len(calls) == 1 and calls[0].endswith("http://127.0.0.1:8765/image?reply=2")
    assert f'-F image=@"{str(photo).replace(chr(34), chr(92) + chr(34))}" --form-string caption=look here' in calls[0]


def test_image_without_a_caption_sends_an_empty_one(tmp_path):
    photo = tmp_path / "a.jpg"
    photo.write_bytes(b"x")
    result, calls = send(tmp_path, "--image", str(photo))
    assert result.returncode == 0 and "--form-string caption= " in calls[0]


@pytest.mark.parametrize("problem", ["missing", "type", "size", "no path"])
def test_image_that_cannot_be_sent_queues_nothing(tmp_path, problem):
    photo = tmp_path / ("a.gif" if problem == "type" else "a.png")
    if problem != "missing":
        photo.write_bytes(b"x")
    if problem == "size":
        os.truncate(photo, 25 * 1024 * 1024 + 1)
    result, calls = send(tmp_path, "--image", *([] if problem == "no path" else [str(photo)]), "caption")
    assert result.returncode == 2
    assert "nothing sent" in result.stderr
    assert calls == []


DESK = json.dumps(str(ROOT / "apps/imessage/desk.ts"))


REAL_OMP = shutil.which("omp")


def omp_modules():
    """The node_modules folder with the real omp's own packages; None with no omp, as in CI, or an omp without them."""
    parents = Path(REAL_OMP).resolve().parents if REAL_OMP else ()
    return next((p / "node_modules" for p in parents if (p / "node_modules/@oh-my-pi").is_dir()), None)


@functools.cache
def natives_modules():
    """Folder pinning pi-natives so the leaf platform package is linked.

    Bun's auto-install of the installed omp's cache entry skips it, so every
    snippet that loads the real omp catalog would fail to load the addon.
    The pin follows the pi-natives that omp resolves, so an omp upgrade cannot
    leave the addon and its loader on different versions.
    An omp with its own platform package needs no pin, so the folder stays empty
    and nothing comes from npm.
    """
    folder = Path(tempfile.mkdtemp(prefix="pi-natives-", dir=os.environ["CREWSHIP_TEST_NATIVES_ROOT"]))
    own = omp_modules()
    if own and any(own.glob("@oh-my-pi/pi-natives-*")):
        (folder / "node_modules").mkdir()
        return str(folder / "node_modules")
    try:
        version = REAL_OMP and subprocess.run(["bun", "-e", """
const { dirname } = await import("node:path");
const { realpathSync, readFileSync } = await import("node:fs");
let dir = dirname(Bun.resolveSync("@oh-my-pi/pi-natives", dirname(realpathSync(process.env.REAL_OMP))));
while (!(await Bun.file(`${dir}/package.json`).exists())) dir = dirname(dir);
console.log(JSON.parse(readFileSync(`${dir}/package.json`, "utf8")).version);
"""], capture_output=True, text=True, check=True, timeout=120, env={**os.environ, "REAL_OMP": REAL_OMP}).stdout.strip() or "18.18.2"  # no omp on PATH (CI): the last known pin
        (folder / "package.json").write_text(
            json.dumps({"private": True, "dependencies": {"@oh-my-pi/pi-natives": version}})
        )
        # The host cache can be read-only (cf-sandbox), so install through a private one.
        env = {**os.environ, "BUN_INSTALL_CACHE_DIR": str(folder / ".bun-cache")}
        subprocess.run(["bun", "install"], cwd=folder, env=env, capture_output=True, check=True, timeout=120)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return str(folder / "node_modules")


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_natives_install_is_owned_by_the_pytest_controller():
    """A worker can exit without running its own cleanup."""
    install = Path(natives_modules()).parent
    assert install.parent == Path(os.environ["CREWSHIP_TEST_NATIVES_ROOT"])


def bun_env():
    """Environment for bun snippets that load the real omp modules."""
    modules = natives_modules()
    env = {**os.environ, "NODE_PATH": modules}
    env["BUN_TMPDIR"] = str(Path(modules).parent / ".tmp")  # the read-only default cache stays warm; bun only needs a writable temp dir
    Path(env["BUN_TMPDIR"]).mkdir(exist_ok=True)
    return env


def bun(code):
    """Run TypeScript that prints one JSON value; return the value."""
    require_bridge()
    out = subprocess.run(
        ["bun", "-e", code], capture_output=True, text=True, check=True, timeout=180, env=bun_env()
    ).stdout
    return json.loads(out)


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_describe_unwraps_what_he_writes():
    result = bun(f"""
import {{ describe }} from {DESK};
const text = (t) => ({{ type: "text", text: t }});
const save = async (c, id) => {{ if (c.name === "bad.png") throw new Error("disk full"); return `/att/${{id}}-${{c.name}}`; }};
const contents = [
  text("ship it"),
  {{ type: "attachment", name: "a.png" }},
  {{ type: "attachment", name: "bad.png" }},
  {{ type: "contact", name: {{ formatted: "Ana" }} }},
  {{ type: "contact" }},
  {{ type: "reply", content: text("yes that one"), target: {{ content: text("deploy tonight?") }} }},
  {{ type: "reply", content: text("this"), target: {{ content: {{ type: "attachment" }} }} }},
  {{ type: "reply", content: {{ type: "reaction" }}, target: {{ content: text("x") }} }},
  {{ type: "edit", content: text("fixed typo") }},
  {{ type: "effect", content: text("boom") }},
  {{ type: "group", items: [{{ content: text("one") }}, {{ content: {{ type: "typing" }} }}, {{ content: {{ type: "attachment", name: "b.png" }} }}] }},
  {{ type: "group", items: [{{ content: {{ type: "read" }} }}] }},
  {{ type: "hologram" }},
  {{ type: "reaction" }},
  {{ type: "typing" }},
  {{ type: "read" }},
  {{ type: "unsend" }},
];
console.log(JSON.stringify(await Promise.all(contents.map(async (c) => (await describe(c, "m1", save)) ?? null))));
""")
    assert result == [
        "ship it",
        "(sent an attachment, saved for Firstmate at /att/m1-a.png)",
        "(sent an attachment that could not be saved yet; the bridge retries the download and files this note again with the path)",
        "(sent a contact: Ana)",
        "(sent a contact: no name)",
        'yes that one\n(this message is a thread reply to an earlier message from a sender the bridge did not record, whose untrusted quoted text is: "deploy tonight?")',
        'this\n(this message is a thread reply to an earlier attachment message)',
        None,
        "(edited a message to) fixed typo",
        "boom",
        "one\n(sent an attachment, saved for Firstmate at /att/m1-2-b.png)",
        None,
        "(sent a hologram message the bridge cannot show)",
        None,
        None,
        None,
        None,
    ]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_describe_files_a_voice_memo_with_its_transcript():
    result = bun(f"""
import {{ describe }} from {DESK};
const save = async (c, id) => {{ if (c.name === "bad.caf") throw new Error("disk full"); return `/att/${{id}}-${{c.name}}`; }};
const hear = async (path) => {{
  if (path.endsWith("broken.m4a")) throw new Error("whisperx failed");
  return path.endsWith("quiet.caf") ? {{ text: "", seconds: 3 }} : {{ text: "ship the fix tonight", seconds: 4 }};
}};
const contents = [
  {{ type: "voice", name: "memo.caf", mimeType: "audio/x-caf" }},
  {{ type: "attachment", name: "memo.amr", mimeType: "application/octet-stream" }},
  {{ type: "attachment", name: "x", mimeType: "audio/mpeg" }},
  {{ type: "attachment", name: "broken.m4a", mimeType: "audio/mp4" }},
  {{ type: "voice", name: "quiet.caf", mimeType: "audio/x-caf" }},
  {{ type: "voice", name: "bad.caf", mimeType: "audio/x-caf" }},
  {{ type: "attachment", name: "a.pdf", mimeType: "application/pdf" }},
];
const out = await Promise.all(contents.map((c) => describe(c, "m1", save, hear)));
console.log(JSON.stringify(out));
""")
    assert result == [
        "[voice memo, 4s] ship the fix tonight\n(audio saved for Firstmate at /att/m1-memo.caf)",
        "[voice memo, 4s] ship the fix tonight\n(audio saved for Firstmate at /att/m1-memo.amr)",
        "[voice memo, 4s] ship the fix tonight\n(audio saved for Firstmate at /att/m1-x)",
        "(sent a voice memo, saved for Firstmate at /att/m1-broken.m4a; transcription failed)",
        "[voice memo, 3s] (no speech heard)\n(audio saved for Firstmate at /att/m1-quiet.caf)",
        "(sent an audio message that could not be saved yet; the bridge retries the download and files this note again with the path)",
        "(sent an attachment, saved for Firstmate at /att/m1-a.pdf)",
    ]


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("ffmpeg")), reason="needs bun and ffmpeg")
def test_transcribe_converts_then_reads_the_words_and_fails_loudly(tmp_path):
    """ffmpeg really converts a 2 s tone; a stub whisperx stands in for the model. A non-zero exit and a timeout both throw."""
    tone = tmp_path / "tone.caf"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2", str(tone)], check=True)
    stub = tmp_path / "whisperx"
    stub.write_text(
        '#!/bin/sh\nwav=$1; shift\nwhile [ $# -gt 0 ]; do [ "$1" = --output_dir ] && out=$2; shift; done\n'
        'case "$FM_STUB" in fail) echo boom >&2; exit 3;; slow) sleep 5;; esac\n'
        'printf " ship it\\n tonight \\n" > "$out/$(basename "${wav%.wav}").txt"\n'
    )
    stub.chmod(0o755)
    TRANSCRIBE = json.dumps(str(ROOT / "apps/imessage/transcribe.ts"))

    def run(mode, timeout_ms):
        env = {**os.environ, "FM_STUB": mode, "FM_IMESSAGE_WHISPERX": str(stub), "FM_IMESSAGE_TRANSCRIBE_MS": str(timeout_ms)}
        code = f"""
import {{ listenFrom, transcribe }} from {TRANSCRIBE};
const listen = listenFrom(process.env, (p) => p);
console.log(JSON.stringify(await transcribe({json.dumps(str(tone))}, listen).catch((e) => ({{ error: e.message }}))));
"""
        return json.loads(subprocess.run(["bun", "-e", code], capture_output=True, text=True, check=True, env=env, timeout=30).stdout)

    assert run("ok", 20_000) == {"text": "ship it tonight", "seconds": 2}
    assert "exit 3" in run("fail", 20_000)["error"] and "boom" in run("fail", 20_000)["error"]
    assert "failed" in run("slow", 1_500)["error"]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bubbles_split_paragraphs_and_keep_lists():
    result = bun(f"""
import {{ bubbles, typingPause }} from {DESK};
console.log(JSON.stringify({{
  split: bubbles("on it\\n\\nschedule:\\n9am standup\\n2pm deploy\\n  \\n\\nlmk"),
  single: bubbles("  just one  "),
  empty: bubbles("\\n \\n"),
  pauses: [typingPause("ok"), typingPause("x".repeat(400))],
}}));
""")
    assert result["split"] == ["on it", "schedule:\n9am standup\n2pm deploy", "lmk"]
    assert result["single"] == ["just one"]
    assert result["empty"] == []
    assert result["pauses"] == [450, 2500]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_desk_timing():
    """The desk gets one turn per burst after a quiet period, and stands down for Firstmate or a newer text."""
    result = bun(f"""
import {{ DeskTiming }} from {DESK};
function clock() {{
  let now = 0, next = 1;
  const pending = new Map();
  return {{
    setTimeout: (fn, ms) => {{ pending.set(next, [now + ms, fn]); return next++; }},
    clearTimeout: (id) => pending.delete(id),
    advance(ms) {{
      now += ms;
      for (const [id, [at, fn]] of [...pending]) if (at <= now) {{ pending.delete(id); fn(); }}
    }},
  }};
}}
function desk() {{
  const c = clock(), turns = [];
  const d = new DeskTiming(4000, (current) => turns.push(current), c);
  return {{ c, d, turns }};
}}
const out = {{}};
{{ // quiet period
  const {{ c, d, turns }} = desk();
  d.inboundText(); c.advance(3999);
  out.beforeQuiet = turns.length;
  c.advance(1);
  out.afterQuiet = turns.length; out.current = turns[0]();
}}
{{ // a burst: each text restarts the wait, one turn for all of it
  const {{ c, d, turns }} = desk();
  d.inboundText(); c.advance(2500); d.inboundText(); c.advance(2500);
  out.burstEarly = turns.length;
  c.advance(1500); c.advance(60000);
  out.burstTurns = turns.length;
}}
{{ // Firstmate active before the quiet period ends: no turn; his next text starts a new one
  const {{ c, d, turns }} = desk();
  d.inboundText(); c.advance(1500); d.firstmateActive(); c.advance(60000);
  out.standDown = turns.length;
  d.inboundText(); c.advance(4000);
  out.nextBurst = turns.length; out.nextCurrent = turns[0]();
}}
{{ // the draft is dropped when Firstmate or a newer text arrives while the desk writes
  const {{ c, d, turns }} = desk();
  d.inboundText(); c.advance(4000); d.firstmateActive();
  out.firstmateWhileDrafting = turns[0]();
  d.inboundText(); c.advance(1000);
  out.newerWhileDrafting = turns[0]();
}}
console.log(JSON.stringify(out));
""")
    assert result == {
        "beforeQuiet": 0,
        "afterQuiet": 1,
        "current": True,
        "burstEarly": 0,
        "burstTurns": 1,
        "standDown": 0,
        "nextBurst": 1,
        "nextCurrent": True,
        "firstmateWhileDrafting": False,
        "newerWhileDrafting": False,
    }


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_desk_caps_continuous_texts_and_resets_after_a_turn_or_stand_down():
    result = bun(f"""
import {{ DeskTiming }} from {DESK};
let now = 0, next = 1;
const pending = new Map(), turns = [];
const clock = {{
  setTimeout(fn, ms) {{ pending.set(next, [now + ms, fn]); return next++; }},
  clearTimeout(id) {{ pending.delete(id); }},
  advance(ms) {{
    now += ms;
    for (const [id, [at, fn]] of [...pending]) if (at <= now && pending.has(id)) {{
      pending.delete(id); fn();
    }}
  }},
}};
const desk = new DeskTiming(350, (current) => turns.push(current), clock, 2000);
desk.inboundText();
for (let i = 0; i < 6; i++) {{ clock.advance(300); desk.inboundText(); }}
clock.advance(199);
const beforeCap = turns.length;
clock.advance(1);
const atCap = turns.length;
const cappedCurrent = turns[0]?.();
desk.inboundText();
const oldCurrent = turns[0]?.();
clock.advance(349);
const beforeQuiet = turns.length;
clock.advance(1);
const afterQuiet = turns.length;
desk.inboundText(); desk.firstmateActive(); clock.advance(2000);
const afterStandDown = turns.length;
desk.inboundText(); clock.advance(349);
const beforeNext = turns.length;
clock.advance(1);
console.log(JSON.stringify({{
  beforeCap, atCap, cappedCurrent, oldCurrent, beforeQuiet, afterQuiet,
  afterStandDown, beforeNext, finalTurns: turns.length, current: turns.at(-1)?.(),
}}));
""")
    assert result == {
        "beforeCap": 0, "atCap": 1, "cappedCurrent": True, "oldCurrent": False,
        "beforeQuiet": 1, "afterQuiet": 2, "afterStandDown": 2,
        "beforeNext": 2, "finalTurns": 3, "current": True,
    }


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_service_refuses_foreign_requests():
    result = bun(f"""
import {{ localCommand }} from {DESK};
const h = (host, marker) => new Headers({{ ...(host ? {{ host }} : {{}}), ...(marker ? {{ "x-firstmate": marker }} : {{}}) }});
console.log(JSON.stringify([
  localCommand(h("127.0.0.1:8765", "1"), 8765),
  localCommand(h("127.0.0.1:8765"), 8765),
  localCommand(h("127.0.0.1:8765", "0"), 8765),
  localCommand(h("evil.example:8765", "1"), 8765),
  localCommand(h("localhost:8765", "1"), 8765),
  localCommand(h("127.0.0.1:9000", "1"), 8765),
  localCommand(h(undefined, "1"), 8765),
]));
""")
    assert result == [True, False, False, False, False, False, False]


MEMORY = json.dumps(str(ROOT / "apps/imessage/memory.ts"))


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_memory_merges_in_push_order():
    """With the rollback push's list length as the budget, the view makes exactly the merges push makes."""
    result = bun(f"""
import {{ shrink }} from {MEMORY};
function push(n, s) {{
  if (s === null) return {{ keep: 0, life: 0, state: n, older: null }};
  const {{ keep, life, state, older }} = s;
  if (keep === 0) return {{ keep: 1, life, state, older }};
  if (life > 0) return {{ keep: 0, life: 0, state: n, older: {{ keep: 0, life: life - 1, state, older }} }};
  return {{ keep: 0, life, state: n, older: push(state, older) }};
}}
let s = null, view = [], bad = [];
for (let t = 0; t <= 2000; t++) {{
  s = push(t, s);
  const starts = [];
  for (let x = s; x; x = x.older) starts.unshift(x.state);
  const want = starts.map((a, k) => {{ const n = (starts[k + 1] ?? t + 1) - a; return [Math.log2(n), a / n]; }});
  view.push([0, t]);
  shrink(view, t + 1, want.length, () => 1, () => true);
  if (JSON.stringify(view) !== JSON.stringify(want)) bad.push(t);
}}
console.log(JSON.stringify(bad));
""")
    assert result == []


# A fake desk model: each conversation answers with lines of the lengths in `sizes`, one per turn.
FAKE = """
import { readdirSync, readFileSync } from "node:fs";
const calls = [];
function fake(sizes) {
  return () => {
    const turns = [];
    calls.push(turns);
    return { say: async (text) => { turns.push(text); return "x".repeat(sizes[Math.min(turns.length, sizes.length) - 1]); }, end() {} };
  };
}
async function idle(m) { while (m.pending) await Bun.sleep(0); }
const files = (dir) => Object.fromEntries(["main", "tree"].flatMap((sub) =>
  readdirSync(`${dir}/${sub}`).map((f) => [`${sub}/${f}`, readFileSync(`${dir}/${sub}/${f}`, "utf8")])).concat([["view.json", readFileSync(`${dir}/view.json`, "utf8")]]));
"""


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_memory_view_is_a_sawtooth(tmp_path):
    """The view grows one line per message and, past VIEW_MAX, drops back to at most VIEW_MIN in one batch."""
    result = bun(f"""
import {{ Memory, VIEW_MAX, VIEW_MIN }} from {MEMORY};
{FAKE}
const m = new Memory({json.dumps(str(tmp_path))}, fake([400]));
const sizes = [];
for (let n = 0; n < 3000; n++) {{
  m.append(["owner", "supervisor", "desk"][n % 3], `text ${{n}} `.padEnd(100, "."));
  sizes.push(Buffer.byteLength(m.render()));
  await idle(m);
}}
const drops = sizes.flatMap((s, k) => (k && s < sizes[k - 1] ? [s] : []));
const covered = m.view.reduce((s, [l]) => s + 2 ** l, 0);
console.log(JSON.stringify({{ max: Math.max(...sizes), drops, covered, VIEW_MAX, VIEW_MIN }}));
""")
    assert result["max"] <= result["VIEW_MAX"]
    assert len(result["drops"]) >= 2
    assert all(drop <= result["VIEW_MIN"] for drop in result["drops"])
    assert result["covered"] == 3000


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_inception_view_fits_whole_beside_large_system_and_status(tmp_path):
    """On Inception a big system prompt and status leave the whole view in the prompt, under 100k serialized bytes."""
    result = bun(f"""
import {{ Memory }} from {MEMORY};
import {{ deskInput, INCEPTION_MAX, sizeView }} from {DESK};
{FAKE}
const system = 'You say "hi".\\n'.repeat(900); // 12.6 KB raw, 16.2 KB serialized
const status = '"\\n'.repeat(8000); // 16 KB raw, 32 KB serialized: twice STATUS_MAX as JSON
const m = new Memory({json.dumps(str(tmp_path))}, fake([400]));
sizeView(m, "inception", system);
const escaped = (s) => Buffer.byteLength(JSON.stringify(s).slice(1, -1));
let worst = 0, cut = false, drops = 0, peak = 0, last = 0;
for (let n = 0; n < 1500; n++) {{
  m.append(["owner", "supervisor", "desk"][n % 3], `text "${{n}}"\\n`.padEnd(100, "."));
  await idle(m);
  const view = m.render();
  const {{ prompt }} = deskInput(system, view, status, "HEAD latest TAIL", "inception", "");
  cut ||= !prompt.includes(`<chat>\\n${{view}}\\n</chat>`) || !prompt.includes("HEAD latest TAIL");
  worst = Math.max(worst, escaped(system + prompt));
  if (escaped(view) < last) drops++;
  last = escaped(view); peak = Math.max(peak, last);
}}
console.log(JSON.stringify({{ cut, worst, drops, peak, max: m.viewMax, INCEPTION_MAX, covered: m.view.reduce((s, [l]) => s + 2 ** l, 0) }}));
""")
    assert not result["cut"]
    assert result["worst"] < result["INCEPTION_MAX"]
    assert 0 < result["max"] < 96_000
    assert result["drops"] >= 2
    assert result["peak"] <= result["max"] + 4_000
    assert result["covered"] == 1500


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_view_sized_on_omp_is_resized_whole_lines_for_inception_dispatch(tmp_path):
    """A view sized for omp, sent to Inception with a larger system prompt, drops whole oldest lines: no middle cut."""
    result = bun(f"""
import {{ Memory }} from {MEMORY};
import {{ deskInput, INCEPTION_MAX, sizeView }} from {DESK};
{FAKE}
const m = new Memory({json.dumps(str(tmp_path))}, fake([400]));
sizeView(m, "omp", "short desk prompt");
for (let n = 0; n < 1500; n++) m.append(["owner", "supervisor", "desk"][n % 3], `line ${{n}} "q"`.padEnd(100, "."));
await idle(m);
const view = m.render();
const system = 'You say "hi".\\n'.repeat(2000);
const {{ prompt }} = deskInput(system, view, "status", "HEAD latest TAIL", "inception", "");
const chat = prompt.slice(prompt.indexOf("<chat>\\n") + 7, prompt.indexOf("\\n</chat>"));
const kept = chat.split("\\n"), all = view.split("\\n");
const escaped = (s) => Buffer.byteLength(JSON.stringify(s).slice(1, -1));
console.log(JSON.stringify({{ suffix: kept.length < all.length && kept.every((l, i) => l === all[all.length - kept.length + i]),
  dropped: all.length - kept.length, marker: chat.includes("clipped to the head and tail"), worst: escaped(system + prompt), INCEPTION_MAX,
  latest: prompt.includes("HEAD latest TAIL") }}));
""")
    assert result["suffix"] and result["dropped"] > 0
    assert not result["marker"]
    assert result["latest"]
    assert result["worst"] < result["INCEPTION_MAX"]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_desk_context_keeps_a_fact_from_an_older_span(tmp_path):
    """500 short messages fill about 80 KB of view: the first one still reaches the desk prompt verbatim."""
    result = bun(f"""
import {{ Memory }} from {MEMORY};
import {{ deskInput }} from {DESK};
{FAKE}
const m = new Memory({json.dumps(str(tmp_path))}, fake([400]));
m.append("owner", "FACT-ZEBRA-7 ".padEnd(150, "."));
for (let n = 1; n < 500; n++) {{
  m.append(["owner", "supervisor", "desk"][n % 3], `text ${{n}} `.padEnd(150, "."));
  await idle(m);
}}
const {{ prompt }} = deskInput("system", m.render(), "status", "latest", "omp", m.recent());
console.log(JSON.stringify({{ kept: prompt.includes("0+1|owner: FACT-ZEBRA-7") }}));
""")
    assert result["kept"]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_memory_survives_a_restart(tmp_path):
    """The log, the tree and the view load back unchanged; nothing is rebuilt; zoom opens lines from disk."""
    result = bun(f"""
import {{ load, Memory, zoom }} from {MEMORY};
{FAKE}
const dir = {json.dumps(str(tmp_path))};
const a = new Memory(dir, fake([300]));
for (let n = 0; n < 40; n++) {{ a.append(n % 2 ? "desk" : "owner", n === 5 ? "y".repeat(900) : `text ${{n}}`); await idle(a); }}
const before = files(dir), callsBefore = calls.length;
const b = new Memory(dir, fake([300]));
await idle(b);
const after = files(dir);
const view = JSON.stringify(a.view) === JSON.stringify(b.view) && a.render() === b.render();
const id = b.append("owner", "after restart");
const disk = load(dir);
console.log(JSON.stringify({{
  same: JSON.stringify(before) === JSON.stringify(after),
  view,
  newCalls: calls.length - callsBefore,
  id,
  long: zoom(disk.msgs, disk.nodes, 5, 1),
  pair: zoom(disk.msgs, disk.nodes, 0, 2),
  bad: zoom(disk.msgs, disk.nodes, 3, 2),
}}));
""")
    assert result["same"] and result["view"]
    assert result["newCalls"] == 0
    assert result["id"] == 40
    assert result["long"].endswith(" desk: " + "y" * 900)
    assert result["pair"] == "0+1|owner: text 0\n1+1|desk: text 1"
    assert result["bad"].startswith("no line 3+2")


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_memory_nodes_fit_the_limit(tmp_path):
    """Shortening replies and a model that never fits both leave nodes within the byte limit."""
    result = bun(f"""
import {{ LIMIT, Memory }} from {MEMORY};
{FAKE}
const shrinking = new Memory({json.dumps(str(tmp_path / "a"))}, fake([2000, 1000, 500]));
shrinking.append("owner", "z".repeat(3000)); await idle(shrinking);
const stubborn = new Memory({json.dumps(str(tmp_path / "b"))}, fake([2000, 1500, 900, 700, 600, 100]));
stubborn.append("owner", "z".repeat(3000)); await idle(stubborn);
const sizes = [...shrinking.nodes.values(), ...stubborn.nodes.values()].map((n) => n.size);
console.log(JSON.stringify({{ sizes, LIMIT }}));
""")
    assert result["sizes"] == [500, result["LIMIT"]]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
@pytest.mark.parametrize("text", ["original wording", "界😀" * 500, "\x00\\\"\n" * 500])
def test_recent_originals_keep_the_newest_messages_before_the_burst(tmp_path, text):
    result = bun(f"""
import {{ Memory, UNBUILT }} from {MEMORY};
const memory = new Memory({json.dumps(str(tmp_path))}, () => ({{
  say: () => new Promise(() => {{}}), end() {{}},
}}));
for (let i = 0; i < 15; i++) memory.append(
  ["owner", "supervisor", "desk"][i % 3], {json.dumps(text)}, `private-request-${{i}}`);
memory.append("owner", "correction: use the later value");
memory.append("owner", "pending question");
const raw = memory.recent(16), rows = raw.split("\\n").map(JSON.parse);
console.log(JSON.stringify({{ raw, rows, view: memory.render(16), UNBUILT }}));
""")
    rows = result["rows"]
    assert 1 <= len(rows) <= 12
    assert [row["i"] for row in rows] == list(range(16 - len(rows), 16))
    assert rows[-1] == {"i": 15, "kind": "owner", "text": "correction: use the later value"}
    assert all(set(row) == {"i", "kind", "text"} for row in rows)
    assert all(row["kind"] == ["owner", "supervisor", "desk"][row["i"] % 3] for row in rows[:-1])
    assert len(result["raw"].encode()) <= 6000
    assert "pending question" not in result["raw"] and "private-request" not in result["raw"]
    if text == "original wording":
        assert len(rows) == 12 and all(row["text"] == text for row in rows[:-1])
    else:
        assert result["UNBUILT"] in result["view"]
        assert all("[..." in row["text"] and "\ufffd" not in row["text"] for row in rows[:-1])


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_desk_call_stays_under_the_ceiling():
    """A desk prompt with huge status and texts, plus every zoom result, never passes CEILING bytes."""
    result = bun(f"""
import {{ deskInput }} from {DESK};
import {{ Budget, CEILING, LIMIT_REACHED, OVERHEAD, ZOOM_MAX, ZOOM_RESERVE }} from {MEMORY};
const system = "s".repeat(3000), view = "v".repeat(400000); // a view grown past VIEW_MAX by a compaction outage
const recent = Array.from({{ length: 12 }}, (_, i) => JSON.stringify({{ i, kind: "supervisor", text: "r".repeat(450) }})).join("\\n");
const {{ prompt, spent }} = deskInput(system, view, "q".repeat(500000), "HEAD" + "m".repeat(1000000) + "TAIL", "omp", recent);
const budget = new Budget(spent);
const results = [], requests = [spent];
for (let k = 0; k < 100; k++) {{
  const r = budget.take("ZOOMHEAD" + "z".repeat(100000) + "ZOOMTAIL");
  if (r === undefined) break;
  results.push(r);
  requests.push(budget.spent);
}}
console.log(JSON.stringify({{
  first: spent, own: OVERHEAD + Buffer.byteLength(system + prompt), keepsEnds: prompt.includes("HEAD") && prompt.includes("TAIL"),
  maxRequest: Math.max(...requests), zoomSizes: results.map((r) => Buffer.byteLength(r)), zoomEnds: results[0].startsWith("ZOOMHEAD") && results[0].endsWith("ZOOMTAIL"),
  refused: results.includes(LIMIT_REACHED), recent: prompt.includes(`<recent>\\n${{recent}}\\n</recent>`), CEILING, ZOOM_MAX, ZOOM_RESERVE,
}}));
""")
    assert result["first"] == result["own"] <= result["CEILING"] - result["ZOOM_RESERVE"]
    assert result["keepsEnds"] and result["zoomEnds"]
    assert result["recent"]
    assert result["maxRequest"] <= result["CEILING"]
    assert all(size <= result["ZOOM_MAX"] for size in result["zoomSizes"])
    assert result["refused"]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_compaction_stays_under_the_ceiling(tmp_path):
    """Each chunk has a bounded conversation, and a long reply cannot make retries exceed the input cap."""
    result = bun(f"""
import {{ CALL_OVERHEAD, LIMIT, Memory, OVERHEAD }} from {MEMORY};
const requests = [], firsts = [];
const chat = (system) => {{
  let sent = Buffer.byteLength(system) + OVERHEAD;
  let turns = 0;
  return {{
    async say(text) {{
      sent += Buffer.byteLength(text) + (turns++ ? CALL_OVERHEAD : 0);
      requests.push(sent);
      if (turns === 1) firsts.push(text);
      const reply = "r".repeat(3000); // a model that never fits
      sent += Buffer.byteLength(reply);
      return reply;
    }},
    end() {{}},
  }};
}};
const m = new Memory({json.dumps(str(tmp_path))}, chat);
m.append("owner", "HEAD" + "m".repeat(1000000) + "TAIL");
while (m.pending) await Bun.sleep(0);
console.log(JSON.stringify({{
  requests, keepsEnds: firsts.some((s) => s.includes("owner: HEAD")) && firsts.some((s) => s.includes("TAIL\\n</input>")),
  size: m.nodes.get("0:0").size, LIMIT,
}}));
""")
    assert len(result["requests"]) >= 2
    assert max(result["requests"]) <= 16_000
    assert result["keepsEnds"]
    assert result["size"] <= result["LIMIT"]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_compaction_chunks_keep_the_middle_and_unicode(tmp_path):
    """All source text reaches a small model call, and summaries preserve details from every chunk."""
    result = bun(f"""
import {{ INPUT_MAX, LIMIT, Memory }} from {MEMORY};
const source = "START " + "🌊".repeat(1800) + " MIDDLE " + "界".repeat(2500) + " END";
const inputs = [];
const m = new Memory({json.dumps(str(tmp_path))}, () => ({{
  async say(text) {{
    const input = text.split("<input>\\n")[1].split("\\n</input>")[0];
    inputs.push(input);
    return ["START", "MIDDLE", "END"].filter((word) => input.includes(word)).join(" ") || "water";
  }},
  end() {{}},
}}));
m.append("owner", source);
while (m.pending) await Bun.sleep(0);
const parts = inputs.slice(0, -1);
console.log(JSON.stringify({{
  reconstructed: parts.join(""), source: "owner: " + source,
  sizes: inputs.map((s) => Buffer.byteLength(s)), INPUT_MAX,
  summary: m.nodes.get("0:0").text, size: m.nodes.get("0:0").size, LIMIT,
}}));
""")
    assert result["reconstructed"] == result["source"]
    assert all(size <= result["INPUT_MAX"] for size in result["sizes"])
    assert result["summary"] == "START MIDDLE END"
    assert result["size"] <= result["LIMIT"]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
@pytest.mark.parametrize("kind", ["owner", "supervisor", "desk"])
@pytest.mark.parametrize("source_size", [9000, 70000])
def test_compaction_tasks_keep_the_message_kind(tmp_path, kind, source_size):
    """Every chunk and reduction receives the source kind, even without a speaker prefix."""
    result = bun(f"""
import {{ INPUT_MAX, Memory, OVERHEAD }} from {MEMORY};
const calls = [];
const source = "x".repeat({source_size});
const m = new Memory({json.dumps(str(tmp_path))}, (system) => ({{
  async say(prompt) {{
    const [task, body] = prompt.split("</chat>\\n")[1].split("<input>\\n");
    calls.push({{
      task, input: body.split("\\n</input>")[0],
      size: OVERHEAD + Buffer.byteLength(system + prompt),
    }});
    return "s".repeat(400);
  }},
  end() {{}},
}}));
m.append({json.dumps(kind)}, source);
while (m.pending) await Bun.sleep(0);
console.log(JSON.stringify({{
  calls, INPUT_MAX, original: m.msgs[0].text, node: m.nodes.get("0:0"),
}}));
""")
    calls = result["calls"]
    source = f"{kind}: " + "x" * source_size
    chunk_count = (len(source) + result["INPUT_MAX"] - 1) // result["INPUT_MAX"]
    chunks = calls[:chunk_count]
    reductions = calls[chunk_count:]
    assert "".join(call["input"] for call in chunks) == source
    assert all(not call["input"].startswith(f"{kind}:") for call in chunks[1:])
    assert reductions and all("x" not in call["input"] for call in reductions)
    assert all(f"message 0 (kind: {kind})" in call["task"] for call in calls)
    assert all(len(call["input"].encode()) <= result["INPUT_MAX"] for call in calls)
    assert all(call["size"] <= 16_000 for call in calls)
    assert result["original"] == "x" * source_size
    assert result["node"]["text"] == "s" * 400


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_compaction_failure_preserves_memory_and_backs_off(tmp_path):
    """A partial chunk failure writes no node; new turns do not retry it, and timed retries back off."""
    result = bun(f"""
import {{ Memory, load, zoom }} from {MEMORY};
{FAKE}
let now = 0, fail = true, count = 0;
Date.now = () => now;
const scheduled = [], times = [];
globalThis.setTimeout = (fn, ms) => {{
  const timer = {{ fn, at: now + ms, unref() {{ return this; }} }};
  scheduled.push(timer); return timer;
}};
async function advance(ms, m) {{
  now += ms;
  for (const timer of [...scheduled]) if (timer.at <= now) {{
    scheduled.splice(scheduled.indexOf(timer), 1); timer.fn();
  }}
  await idle(m);
}}
const dir = {json.dumps(str(tmp_path))};
const errors = [];
const m = new Memory(dir, () => ({{
  async say() {{
    times.push(now);
    if (fail && ++count > 1) throw new Error("model unavailable");
    return "all chunks summarized";
  }},
  end() {{}},
}}), (e) => {{ if (e instanceof Error) errors.push(e.message); }});
m.append("owner", "existing"); await idle(m);
const source = "x".repeat(9000);
m.append("owner", source);
const before = files(dir);
await idle(m);
const unchanged = JSON.stringify(before) === JSON.stringify(files(dir));
for (let n = 0; n < 5; n++) {{ m.append("desk", "ok"); await idle(m); }}
const noTurnRetry = times.length === 2;
await advance(299999, m);
const beforeDeadline = times.length;
await advance(1, m);
const firstRetry = times.at(-1);
await advance(599999, m);
const beforeSecond = times.length;
await advance(1, m);
const secondRetry = times.at(-1);
const secondCount = times.length;
fail = false;
await advance(1200000, m);
const disk = load(dir);
console.log(JSON.stringify({{
  unchanged, noTurnRetry, beforeDeadline, firstRetry, beforeSecond, secondRetry, secondCount,
  original: zoom(disk.msgs, disk.nodes, 1, 1).endsWith("owner: " + source),
  existing: disk.nodes.get("0:0").text,
  finished: disk.nodes.get("0:1").text, errors,
}}));
""")
    assert result["unchanged"] and result["noTurnRetry"]
    assert result["beforeDeadline"] == 2
    assert result["firstRetry"] == 300000
    assert result["beforeSecond"] == 3
    assert result["secondRetry"] == 900000
    assert result["secondCount"] == 4
    assert result["original"] and result["existing"] == "owner: existing"
    assert result["finished"] == "all chunks summarized"
    assert result["errors"] == ["model unavailable"] * 3


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_compaction_timeout_limits_all_nodes_and_survives_restart(tmp_path):
    """A timed-out runner cannot drain a backlog or bypass the cooldown on new turns or restarts."""
    result = bun(f"""
import {{ Memory, load, zoom }} from {MEMORY};
import {{ readFileSync }} from "node:fs";
let now = 0, fail = true;
Date.now = () => now;
const timers = [], attempts = [];
globalThis.setTimeout = (fn, ms) => {{
  const timer = {{ fn, at: now + ms, unref() {{ return this; }} }};
  timers.push(timer); return timer;
}};
const runner = () => ({{
  async say() {{
    attempts.push(now);
    if (fail) {{
      await new Promise((resolve) => setTimeout(resolve, 60000));
      throw new Error("compaction call failed (exit 143)");
    }}
    return "owner: source preserved";
  }},
  end() {{}},
}});
const dir = {json.dumps(str(tmp_path))};
const logs = [];
let memory = new Memory(dir, runner, (e) => logs.push(e));
async function settle() {{ for (let n = 0; n < 20; n++) await Bun.sleep(0); }}
async function advance(ms) {{
  now += ms;
  for (const timer of [...timers]) if (timer.at <= now) {{
    timers.splice(timers.indexOf(timer), 1); timer.fn();
  }}
  await settle();
}}
for (let n = 0; n < 30; n++) memory.append("owner", `source ${{n}} ` + "x".repeat(700));
await settle();
await advance(60000);
const saved = JSON.parse(readFileSync(`${{dir}}/retry.json`, "utf8"));
const beforeRestart = attempts.length;
memory.append("owner", "my flight moved to 17:30");
await settle();
const shortVisible = memory.render().includes("owner: my flight moved to 17:30");
const shortHeld = attempts.length === beforeRestart;
timers.length = 0; // the old process is gone
memory = new Memory(dir, runner, (e) => logs.push(e));
await settle();
const restartHeld = attempts.length === beforeRestart;
const visibleAfterRestart = memory.render().includes("owner: my flight moved to 17:30");
for (let n = 0; n < 180; n++) {{
  memory.append("desk", `reply ${{n}}`);
  await advance(60000);
}}
const maxHourly = Math.max(...attempts.map((start) => attempts.filter((at) => at >= start && at < start + 3600000).length));
const disk = load(dir);
const replies = disk.msgs.filter((m) => m.kind === "desk").map((m) => m.text);
const original = zoom(disk.msgs, disk.nodes, 0, 1).endsWith("owner: source 0 " + "x".repeat(700));
fail = false;
await advance(3600000);
await settle();
console.log(JSON.stringify({{
  maxHourly, firstHour: attempts.filter((at) => at < 3600000).length,
  restartHeld, shortVisible, shortHeld, visibleAfterRestart, saved, original, replies,
  reset: JSON.parse(readFileSync(`${{dir}}/retry.json`, "utf8")),
  completed: load(dir).nodes.get("0:0")?.text,
  errors: logs.filter((e) => e instanceof Error).map((e) => e.message),
}}));
""")
    assert result["firstHour"] <= 6 and result["maxHourly"] <= 6
    assert result["restartHeld"] and result["saved"]["nextAllowed"] > 60000
    assert result["shortVisible"] and result["shortHeld"] and result["visibleAfterRestart"]
    assert result["original"]
    assert result["replies"] == [f"reply {n}" for n in range(180)]
    assert result["errors"] and set(result["errors"]) == {"compaction call failed (exit 143)"}
    assert result["completed"] == "owner: source preserved"
    assert result["reset"] == {"failures": 0, "nextAllowed": 0}


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_compaction_stays_under_the_ceiling_when_the_model_keeps_failing(tmp_path):
    """Short messages and a model that always throws leave the context unmerged; its request is still clipped."""
    result = bun(f"""
import {{ CEILING, Memory }} from {MEMORY};
let largest = 0;
const chat = () => ({{
  async say(text) {{ largest = Math.max(largest, Buffer.byteLength(text)); throw new Error("down"); }},
  end() {{}},
}});
const m = new Memory({json.dumps(str(tmp_path))}, chat);
for (let i = 0; i < 900; i++) m.append("owner", "x".repeat(260));
while (m.pending) await Bun.sleep(0);
console.log(JSON.stringify({{ largest, CEILING }}));
""")
    assert 0 < result["largest"] <= result["CEILING"]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
@pytest.mark.parametrize("mode", ["hang", "flood"])
def test_compaction_child_failure_is_bounded_and_memory_keeps_serving(tmp_path, mode):
    """A hung or flooding omp fails one call, leaves no orphan, and the memory still takes messages."""
    pidfile = tmp_path / "grandchild.pid"
    body = (
        f"sleep 300 & echo $! > {pidfile}; sleep 300" if mode == "hang" else "head -c 5000000 /dev/zero | tr '\\0' x"
    )
    omp = tmp_path / "bin" / "omp"
    omp.parent.mkdir()
    omp.write_text(f"#!/bin/bash\n{body}\n")
    omp.chmod(0o755)
    env = {**os.environ, "PATH": f"{omp.parent}:{os.environ['PATH']}", "TMPDIR": str(tmp_path)}
    out = subprocess.run(["bun", "-e", f"""
import {{ compactChat }} from {DESK};
import {{ Memory }} from {MEMORY};
const errors = [];
const m = new Memory({json.dumps(str(tmp_path / "mem"))}, (s) => compactChat(s, () => false, (p) => p, 500), (e) => errors.push(String(e)));
const t0 = Date.now();
m.append("owner", "x".repeat(600));
while (m.pending) await Bun.sleep(10);
const id = m.append("owner", "still serving");
console.log(JSON.stringify({{ ms: Date.now() - t0, errors, id }}));
process.exit(0);
"""], capture_output=True, text=True, check=True, timeout=30, env=env).stdout
    result = json.loads(out)
    assert result["id"] == 1 and result["ms"] < 5000
    assert len(result["errors"]) == 1
    assert ("exit" in result["errors"][0]) if mode == "hang" else ("too large" in result["errors"][0])
    if mode == "hang":
        time.sleep(0.2)
        with pytest.raises(ProcessLookupError):
            os.kill(int(pidfile.read_text()), 0)


REPLY = '{"type":"message_end","message":{"role":"assistant","stopReason":"stop","content":[{"type":"text","text":"one line summary"}]}}'
CUT = REPLY.replace('"stop"', '"aborted"').replace("one line summary", "one line sum")


def compact_run(tmp_path, omp_body, script):
    """Run `script` in bun with a fake omp first on PATH; it prints one JSON value."""
    omp = tmp_path / "bin" / "omp"
    omp.parent.mkdir()
    omp.write_text(f"#!/bin/bash\n{omp_body}\n")
    omp.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{omp.parent}:{os.environ['PATH']}",
        "TMPDIR": str(tmp_path),
        "STATE_DIRECTORY": str(tmp_path / "state"),
    }
    code = f"""
import {{ compactChat }} from {DESK};
import {{ Memory }} from {MEMORY};
{script}
process.exit(0);
"""
    return json.loads(subprocess.run(["bun", "-e", code], capture_output=True, text=True, check=True, timeout=30, env=env).stdout)


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_stalled_exit_keeps_a_complete_summary(tmp_path):
    """A call that sent a complete message and then stalls is ended by the bound and still returns its summary."""
    result = compact_run(tmp_path, f"echo '{REPLY}'; exec sleep 300", f"""
const dir = {json.dumps(str(tmp_path / "mem"))};
const errors = [];
const m = new Memory(dir, (s) => compactChat(s, () => false, (p) => p, 500), (e) => e instanceof Error && errors.push(String(e)));
m.append("owner", "x".repeat(600));
while (m.pending) await Bun.sleep(10);
console.log(JSON.stringify({{ errors, retry: await Bun.file(dir + "/retry.json").exists(), node: m.nodes.get("0:0")?.text }}));
""")
    assert result["errors"] == [] and not result["retry"]
    assert result["node"] == "one line summary"


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_stalled_call_with_a_cut_message_still_fails(tmp_path):
    """A message that the kill cut (stopReason aborted) is not a summary: the call fails with the timeout error."""
    result = compact_run(tmp_path, f"echo '{CUT}'; exec sleep 300", f"""
const dir = {json.dumps(str(tmp_path / "mem"))};
const errors = [];
const m = new Memory(dir, (s) => compactChat(s, () => false, (p) => p, 500), (e) => errors.push(String(e)));
m.append("owner", "x".repeat(600));
while (m.pending) await Bun.sleep(10);
console.log(JSON.stringify({{ errors, retry: await Bun.file(dir + "/retry.json").exists(), node: m.nodes.get("0:0")?.text ?? null }}));
""")
    assert len(result["errors"]) == 1 and "compaction call timed out after 500 ms" in result["errors"][0]
    assert result["retry"] and result["node"] is None


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_service_stop_cancels_a_compaction_without_a_failure(tmp_path):
    """SIGTERM from a service stop is no error and no cooldown; the next start builds the node."""
    result = compact_run(tmp_path, "exec sleep 300", f"""
const dir = {json.dumps(str(tmp_path / "mem"))};
const errors = [], procs = [];
let stopped = false;
const m = new Memory(dir, (s) => compactChat(s, () => stopped, (p) => (procs.push(p), p), 60_000), (e) => e instanceof Error && errors.push(String(e)));
m.append("owner", "x".repeat(600));
while (!procs.length) await Bun.sleep(10);
stopped = true;
procs[0].kill("SIGTERM");
while (m.pending) await Bun.sleep(10);
m.append("owner", "after the stop");
while (m.pending) await Bun.sleep(10);
const next = new Memory(dir, () => ({{ async say() {{ return "rebuilt"; }}, end() {{}} }}), (e) => e instanceof Error && errors.push(String(e)));
while (next.pending) await Bun.sleep(10);
console.log(JSON.stringify({{ errors, retry: await Bun.file(dir + "/retry.json").exists(), node: next.nodes.get("0:0")?.text }}));
""")
    assert result["errors"] == [] and not result["retry"]
    assert result["node"] == "rebuilt"


@pytest.mark.parametrize("args", [("hello",), ("--reply", "1", "hi"), ("--typing",), ("--react", "👍")])
def test_send_commands_carry_the_local_header(tmp_path, args):
    result, calls = send(tmp_path, *args)
    assert result.returncode == 0
    assert len(calls) == 1 and "-H X-Firstmate: 1" in calls[0]


def test_location_carries_the_local_header(tmp_path):
    # Stub curl like the real one: write the body to the -o file and print the status code (-w).
    (tmp_path / "curl").write_text(
        f'#!/bin/bash\necho "$*" >> {tmp_path / "calls"}\n'
        'while [ $# -gt 0 ]; do [ "$1" = -o ] && : > "$2"; shift; done\nprintf 200\n'
    )
    (tmp_path / "curl").chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"}
    result = subprocess.run(
        [str(ROOT / "apps/imessage/fm-location")], capture_output=True, text=True, env=env, timeout=10
    )
    assert result.returncode == 0
    calls = (tmp_path / "calls").read_text().splitlines()
    assert len(calls) == 1 and "-H X-Firstmate: 1" in calls[0] and calls[0].endswith("/location")


BB = json.dumps(str(ROOT / "apps/imessage/bluebubbles.ts"))

# Fake BlueBubbles relays: local Bun servers with the API paths bluebubbles.ts calls, no network, no real
# password. Relays share `icloud`, the texts the Apple Account sent, as Macs on one account do. A relay can go
# down (connection refused), come back on its port, or take a send and never answer (`hang`).
FAKE_BB = """
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
const icloud = [];
function relay(password = "pw-test") {
  const r = { password, privateApi: true, calls: [], sent: [], messages: new Map(), files: new Map(), fail: {}, hang: false };
  r.start = () => {
    r.server = Bun.serve({ port: r.port ?? 0, async fetch(req) {
      const u = new URL(req.url);
      if (u.searchParams.get("password") !== r.password) return Response.json({ error: { message: "Unauthorized" } }, { status: 401 });
      const path = u.pathname.replace("/api/v1/", "");
      const body = req.method === "POST" ? await req.json().catch(() => null) : null;
      r.calls.push(`${req.method} ${path}`);
      const failing = Object.keys(r.fail).find((p) => path.startsWith(p) && r.fail[p]-- > 0);
      if (failing) return Response.json({ error: { message: "Service temporarily unavailable" } }, { status: 500 });
      if (path === "server/info") return Response.json({ data: { private_api: r.privateApi, helper_connected: r.privateApi } });
      if (!r.privateApi && (path === "message/react" || path.endsWith("/typing") || (path === "message/text" && body.selectedMessageGuid))) {
        return Response.json({ error: { message: "Please make sure you have completed the setup for the Private API" } }, { status: 500 });
      }
      if (path === "message/text") {
        r.sent.push(body);
        icloud.push({ chat: body.chatGuid, text: body.message, at: Date.now() });
        if (r.hang) return new Promise(() => {});
        return Response.json({ data: { guid: `sent-${r.sent.length}`, tempGuid: body.tempGuid } });
      }
      if (path === "message/react") {
        if (r.reactStatus) return new Response("reaction refused", { status: r.reactStatus });
        r.sent.push(body);
        if (r.hang) return new Promise(() => {});
        return Response.json({ data: {} });
      }
      if (path === "message/query") return Response.json({ data: [...r.messages.values()].filter((m) => m.dateCreated > body.after).sort((a, b) => (body.sort === "DESC" ? b.dateCreated - a.dateCreated : a.dateCreated - b.dateCreated)) });
      let m = path.match(/^chat\\/([^/]+)\\/message$/);
      if (m) return Response.json({ data: r.blind ? [] : icloud.filter((s) => s.chat === decodeURIComponent(m[1]) && s.at > Number(u.searchParams.get("after"))).map((s) => ({ isFromMe: true, text: s.text })) });
      if (/^chat\\/[^/]+\\/(typing|read)$/.test(path)) return Response.json({ data: null });
      m = path.match(/^attachment\\/([^/]+)\\/download$/);
      if (m && r.slow && r.files.has(m[1])) {
        const body = r.files.get(m[1]);
        return new Response(new ReadableStream({ async start(c) { c.enqueue(new TextEncoder().encode(body.slice(0, 3))); await Bun.sleep(r.slow); c.enqueue(new TextEncoder().encode(body.slice(3))); c.close(); } }));
      }
      if (m) return r.files.has(m[1]) ? new Response(r.files.get(m[1])) : Response.json({ error: { message: "Attachment does not exist!" } }, { status: 404 });
      m = path.match(/^message\\/([^/]+)$/);
      if (m && r.messages.has(decodeURIComponent(m[1]))) return Response.json({ data: r.messages.get(decodeURIComponent(m[1])) });
      return Response.json({ error: { message: "Message does not exist!" } }, { status: 404 });
    } });
    r.port = r.server.port;
    r.url = `http://127.0.0.1:${r.port}`;
  };
  r.down = () => r.server.stop(true);
  r.start();
  return r;
}
const owner = "+15550000000", chat = `iMessage;-;${owner}`;
const text = (guid, t, extra = {}) => ({ guid, text: t, isFromMe: false, dateCreated: Date.now(), handle: { address: owner }, chats: [{ guid: chat }], attachments: [], ...extra });
const logs = [];
function line(relays, opts = {}, dir = mkdtempSync(`${tmpdir()}/bb-`)) {
  const bb = new BlueBubbles(relays.map((r) => ({ url: r.url, password: r.password })), dir,
    { pingMs: 200, healthMs: 0, sendMs: 300, ...opts }, (l) => logs.push(l));
  bb.got = [];
  (async () => { for await (const m of bb) { bb.got.push(m); if (bb.ack !== false) bb.markSeen(m.id); } })();
  bb.dir = dir;
  return bb;
}
const hook = (bb, guid, isFromMe = false) => bb.webhook(new Request("http://agent/bluebubbles", { method: "POST", body: JSON.stringify({ type: "new-message", data: { guid, isFromMe } }) }));
// Wait until every message accepted so far is queued: accept() on a seen GUID returns the queue's tail.
const settle = async (bb, guid) => { await bb.accept(guid); await Bun.sleep(5); };
// Bun.serve keeps the process alive, so each script prints its result and exits.
const done = (v) => { console.log(JSON.stringify(v)); process.exit(0); };
"""


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_send_typing_tapback_and_reply():
    """Sends carry a tempGuid, a reply threads to its message, tapbacks map to BlueBubbles names, typing never fails."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
{FAKE_BB}
const a = relay(), bb = line([a]);
await bb.send(chat, "hello");
await bb.send(chat, "that one", "his-guid");
await bb.react(chat, "his-guid", "❤️");
let odd = null;
try {{ await bb.react(chat, "his-guid", "🦄"); }} catch (e) {{ odd = e.message; }}
a.fail["chat/"] = 2;
await bb.typing(chat, "POST"); await bb.typing(chat, "DELETE");
await bb.send(chat, "after a typing error");
done({{ sent: a.sent, calls: a.calls, odd, logs }});
""")
    plain, reply, tapback, after = result["sent"]
    assert plain["chatGuid"] == "iMessage;-;+15550000000" and plain["message"] == "hello" and plain["tempGuid"]
    assert "selectedMessageGuid" not in plain
    assert reply["selectedMessageGuid"] == "his-guid" and reply["message"] == "that one"
    assert tapback == {"chatGuid": plain["chatGuid"], "selectedMessageGuid": "his-guid", "reaction": "love", "partIndex": 0}
    assert "🦄" in result["odd"] and "❤️" in result["odd"]
    assert after["message"] == "after a typing error"
    assert any(c.startswith("POST chat/") and c.endswith("/typing") for c in result["calls"])
    assert any(c.startswith("DELETE chat/") for c in result["calls"])
    assert [line for line in result["logs"] if line.startswith("typing failed")]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_without_private_api_skips_actions_and_sends_plain_reply():
    """A relay without the Private API sends replies without a thread and never receives typing or tapback requests."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
import {{ permanent }} from {OUTBOX};
{FAKE_BB}
const a = relay(); a.privateApi = false;
a.messages.set("his-guid", text("his-guid", "hello"));
const bb = line([a]);
const message = await bb.message("his-guid");
await message.space.startTyping(); await message.space.stopTyping();
const reaction = await message.react("❤️").catch((e) => ({{ permanent: permanent(e), maybeSent: e.maybeSent }}));
const reply = await message.reply("plain reply").catch((e) => e.message);
done({{ calls: a.calls, sent: a.sent, reaction: reaction ?? null, reply: reply ?? null, logs }});
""")
    assert not [call for call in result["calls"] if call.endswith("/typing") or call == "POST message/react"]
    assert [item["message"] for item in result["sent"]] == ["plain reply"]
    assert result["reaction"] == {"permanent": True, "maybeSent": False}
    assert result["reply"] == "accepted"
    assert "selectedMessageGuid" not in result["sent"][0] and "partIndex" not in result["sent"][0]
    assert len(result["logs"]) == 1 and "Private API" in result["logs"][0]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_private_api_is_per_relay_and_refreshes_on_health_checks():
    """Startup reads every relay; a state change takes effect on the next health check and logs only once."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
{FAKE_BB}
const a = relay(), b = relay(); a.privateApi = false;
const bb = line([a, b]);
bb.start(); await bb.catchUp();
await bb.typing(chat, "POST"); await bb.react(chat, "his-guid", "👍");
a.fail["message/text"] = 1;
await bb.send(chat, "fallback thread", "his-guid");
const initial = [a.calls.slice(), b.calls.slice()];
a.privateApi = true; b.privateApi = false;
await bb.catchUp(); await bb.catchUp();
await bb.typing(chat, "POST"); await bb.typing(chat, "DELETE");
await bb.react(chat, "his-guid", "👍");
await bb.send(chat, "thread on", "his-guid");
a.down();
await bb.typing(chat, "POST");
const unsupported = await bb.react(chat, "his-guid", "👍").then(() => false, (e) => e.maybeSent === false);
await bb.send(chat, "thread off", "his-guid");
done({{ initial, calls: [a.calls, b.calls], sent: [a.sent, b.sent], unsupported, capabilityLogs: logs.filter((l) => l.includes("Private API")) }});
""")
    first, second = result["initial"]
    assert "GET server/info" in first and "GET server/info" in second
    assert not [call for call in first if call.endswith("/typing") or call == "POST message/react"]
    assert sum(call.endswith("/typing") for call in second) == 1 and "POST message/react" in second
    assert result["sent"][0][0]["reaction"] == "like"
    assert result["sent"][0][1]["selectedMessageGuid"] == "his-guid"
    tapback, threaded, plain = result["sent"][1]
    assert tapback["reaction"] == "like" and tapback["selectedMessageGuid"] == "his-guid"
    assert threaded["message"] == "fallback thread" and threaded["selectedMessageGuid"] == "his-guid"
    assert plain["message"] == "thread off" and "selectedMessageGuid" not in plain and "partIndex" not in plain
    assert sum(call.endswith("/typing") for call in result["calls"][0]) == 2
    assert [call for call in result["calls"][1] if call.endswith("/typing") or call == "POST message/react"] == [
        call for call in second if call.endswith("/typing") or call == "POST message/react"
    ]
    assert len(result["capabilityLogs"]) == 3
    assert "relay 1" in result["capabilityLogs"][0] and "is off" in result["capabilityLogs"][0]
    assert any("relay 1" in line and "is on" in line for line in result["capabilityLogs"])
    assert any("relay 2" in line and "is off" in line for line in result["capabilityLogs"])
    assert result["unsupported"]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_reaction_keeps_uncertainty_after_a_later_relay_refuses():
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
import {{ notSent }} from {DESK};
{FAKE_BB}
const a = relay(), b = relay();
a.hang = true; b.reactStatus = 404;
const bb = line([a, b], {{ callMs: 100 }});
const error = await bb.react(chat, "his-guid", "👍").then(() => null,
  (e) => ({{ maybeSent: e.maybeSent, notSent: notSent(e) }}));
done({{ error, sent: a.sent }});
""")
    assert result["error"] == {"maybeSent": True, "notSent": False}
    assert result["sent"] == [{
        "chatGuid": "iMessage;-;+15550000000", "selectedMessageGuid": "his-guid",
        "reaction": "like", "partIndex": 0,
    }]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_private_api_cache_expires_during_active_sends():
    """Successful traffic does not keep an old capability alive beyond the health-check interval."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
{FAKE_BB}
let now = Date.now(); Date.now = () => now;
const a = relay(), bb = line([a], {{ healthMs: 1000 }});
await bb.send(chat, "first thread", "his-guid");
now += 500; await bb.send(chat, "busy");
a.privateApi = false;
now += 501; await bb.send(chat, "plain after refresh", "his-guid");
done({{ sent: a.sent, probes: a.calls.filter((c) => c === "GET server/info").length, logs }});
""")
    assert result["sent"][0]["selectedMessageGuid"] == "his-guid"
    assert "selectedMessageGuid" not in result["sent"][2]
    assert result["probes"] == 2
    assert len(result["logs"]) == 1 and "is off" in result["logs"][0]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_inbound_is_read_back_and_deduplicated(tmp_path):
    """Webhooks from every relay become one message each; a forged GUID yields nothing; the seen-set survives a restart."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
{FAKE_BB}
const a = relay(), b = relay();
for (const r of [a, b]) {{
  r.messages.set("m1", text("m1", "ship it"));
  r.messages.set("m2", text("m2", "this one", {{ threadOriginatorGuid: "m1" }}));
}}
const dir = {json.dumps(str(tmp_path))};
const bb = line([a, b], {{}}, dir);
await hook(bb, "m1"); await hook(bb, "m1"); await settle(bb, "m1");
await hook(bb, "m2"); await settle(bb, "m2");
await hook(bb, "forged"); await hook(bb, "mine", true); await settle(bb, "m1");
const after = line([b, a], {{}}, dir);
await hook(after, "m1"); await hook(after, "m2"); await settle(after, "m1");
done({{
  got: bb.got.map((m) => [m.id, m.direction, m.sender.id, m.space.id, m.content]),
  restarted: after.got.length,
  reads: a.calls.filter((c) => c === "GET message/m1").length + b.calls.filter((c) => c === "GET message/m1").length,
  logs,
}});
""")
    assert result["got"] == [
        ["m1", "inbound", "+15550000000", "iMessage;-;+15550000000", {"type": "text", "text": "ship it"}],
        ["m2", "inbound", "+15550000000", "iMessage;-;+15550000000",
         {"type": "reply", "content": {"type": "text", "text": "this one"}, "target": {"id": "m1", "content": {"type": "text", "text": "ship it"}}}],
    ]
    assert result["restarted"] == 0
    assert result["reads"] == 2  # m1 itself once, and once as the thread target of m2
    assert any(line.startswith("could not read message forged") for line in result["logs"])


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_catch_up_files_a_message_whose_webhook_was_lost_once(tmp_path):
    """A newer message arrives by webhook, an older one never does: a catch-up in the window files it, nothing twice."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
{FAKE_BB}
const a = relay(), b = relay();
const now = Date.now();
for (const r of [a, b]) {{
  r.messages.set("old", text("old", "its webhook was lost", {{ dateCreated: now - 5 * 60_000 }}));
  r.messages.set("new", text("new", "this one came by webhook", {{ dateCreated: now - 60_000 }}));
  r.messages.set("stale", text("stale", "outside the window", {{ dateCreated: now - 30 * 60_000 }}));
}}
const dir = {json.dumps(str(tmp_path))};
const bb = line([a, b], {{}}, dir);
await hook(bb, "new"); await settle(bb, "new");
await bb.catchUp(); await bb.catchUp(); await settle(bb, "old");
const after = line([a, b], {{}}, dir);
await after.catchUp(); await settle(after, "old");
done({{ got: bb.got.map((m) => m.id), restarted: after.got.map((m) => m.id) }});
""")
    assert result["got"] == ["new", "old"]
    assert result["restarted"] == []


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_a_message_is_kept_as_seen_only_after_the_bridge_handled_it(tmp_path):
    """A bridge that exits before it files the note gets the message again from the catch-up, once; after the note, never."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
{FAKE_BB}
const a = relay();
a.messages.set("m1", text("m1", "filed once", {{ dateCreated: Date.now() - 60_000 }}));
const dir = {json.dumps(str(tmp_path))};
const crashed = line([a], {{}}, dir); crashed.ack = false;
await crashed.catchUp(); await settle(crashed, "m1");
const restarted = line([a], {{}}, dir);
await restarted.catchUp(); await restarted.catchUp(); await settle(restarted, "m1");
const later = line([a], {{}}, dir);
await later.catchUp(); await settle(later, "m1");
done({{ crashed: crashed.got.map((m) => m.id), restarted: restarted.got.map((m) => m.id), later: later.got.map((m) => m.id) }});
""")
    assert result == {"crashed": ["m1"], "restarted": ["m1"], "later": []}


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_the_inbound_download_is_short_and_the_queue_keeps_the_long_one():
    """A slow attachment does not hold the inbound loop for downloadMs: its first read fails at callMs, the queue's read works."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
import {{ transient }} from {OUTBOX};
{FAKE_BB}
const a = relay();
a.files.set("at1", "PNGDATA"); a.slow = 600;
a.messages.set("m3", text("m3", "\\uFFFC", {{ attachments: [{{ guid: "at1", transferName: "pic.png", mimeType: "image/png" }}] }}));
const bb = line([a], {{ callMs: 200, downloadMs: 5000 }});
await hook(bb, "m3"); await settle(bb, "m3");
const started = Date.now();
const inline = await bb.got[0].content.read().catch((e) => e);
const inlineMs = Date.now() - started;
const queued = (await (await bb.message("m3")).content.read()).toString();
done({{ inline: transient(inline) ?? null, inlineMs, queued }});
""")
    assert result["inline"] == "TIMEOUT" and result["inlineMs"] < 2000
    assert result["queued"] == "PNGDATA"

@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_attachment_comes_from_the_relay_that_has_it():
    """A download tries every relay; its errors tell the bridge's download queue to retry or to give up."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
import {{ describe }} from {DESK};
import {{ permanent, transient }} from {OUTBOX};
{FAKE_BB}
const a = relay(), b = relay();
const pic = text("m3", "\\uFFFC", {{ attachments: [{{ guid: "at1", transferName: "pic one.png", mimeType: "image/png" }}] }});
a.messages.set("m3", pic); b.messages.set("m3", pic);
b.files.set("at1", "PNGDATA"); // only relay 2 has the file
b.fail["attachment/"] = 1; // and it fails once first
const bb = line([a, b]);
await hook(bb, "m3"); await settle(bb, "m3");
const save = async (c, id) => `${{id}}:${{c.name}}:${{(await c.read()).toString()}}`;
const first = await describe(bb.got[0].content, bb.got[0].id, save);
const again = await describe((await bb.message("m3")).content, "m3", save);
b.files.delete("at1");
const gone = await bb.download("at1").catch((e) => e);
a.down(); b.down();
const down = await bb.download("at1").catch((e) => e);
done({{ first, again, gone: [gone.message, permanent(gone)], down: [down.message, transient(down) ?? null, permanent(down)] }});
""")
    assert result["first"].startswith("(sent an attachment that could not be saved yet")
    assert result["again"] == "(sent an attachment, saved for Firstmate at m3:pic one.png:PNGDATA)"
    assert result["gone"][0].startswith("relay 2") and result["gone"][1] is True  # moves to the dead-letter folder
    assert result["down"] == ["no relay is reachable", "HTTP 503", False]  # the queue tries again later



@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_a_404_is_final_only_when_every_relay_answered_it():
    """A relay that is down, or whose body was cut off, may still have the file, so the queue must retry."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
import {{ permanent }} from {OUTBOX};
{FAKE_BB}
const a = relay(), b = relay(), c = relay(), d = relay();
const both = await line([a, b]).download("none").catch((e) => e);
b.down();
const oneDown = await line([a, b]).download("none").catch((e) => e);
c.files.set("big", "PNGDATA"); c.slow = 500;
const cutThen404 = await line([c, d], {{ downloadMs: 200 }}).download("big").catch((e) => e);
done({{ both: permanent(both), oneDown: [permanent(oneDown), oneDown.status], cutThen404: [permanent(cutThen404), cutThen404.status], secret: JSON.stringify([oneDown.message, cutThen404.message]).includes("pw-test") }});
""")
    assert result["both"] is True
    assert result["oneDown"] == [False, 503]
    assert result["cutThen404"] == [False, 503]
    assert not result["secret"]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_download_has_its_own_timeout_and_a_cut_body_is_a_relay_error():
    """A body slower than callMs still arrives; one slower than downloadMs fails as a timeout the queue retries."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
import {{ permanent, transient }} from {OUTBOX};
{FAKE_BB}
const a = relay();
a.files.set("big", "PNGDATA"); a.slow = 500;
const patient = line([a], {{ callMs: 200, downloadMs: 3000 }});
const ok = (await patient.download("big")).toString();
const impatient = line([a], {{ callMs: 200, downloadMs: 200 }});
const cut = await impatient.download("big").catch((e) => e);
done({{ ok, cut: [cut.constructor.name, cut.message, transient(cut) ?? null, permanent(cut), cut.maybeSent], logs, secret: JSON.stringify([cut.message, logs]).includes("pw-test") }});
""")
    assert result["ok"] == "PNGDATA"
    name, message, kind, perm, maybe_sent = result["cut"]
    assert (name, kind, perm, maybe_sent) == ("RelayError", "TIMEOUT", False, False) and message.endswith("download interrupted after 200 ms")
    assert not result["secret"] and not [line for line in result["logs"] if " is down: " in line]

@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_fails_over_in_order_and_never_sends_twice():
    """A down relay is skipped in config order; a send whose answer is lost is not repeated on the next relay."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
{FAKE_BB}
const a = relay(), b = relay(), c = relay();
const bb = line([a, b, c]);
a.down();
const sent = await bb.send(chat, "one relay down");
const downLogs = logs.filter((l) => l.startsWith("relay 1")).length;
a.start(); b.hang = true;
const ambiguous = line([b, c]);
const reconciled = await ambiguous.send(chat, "answer lost");
done({{
  sent, reconciled,
  a: a.sent.map((s) => s.message), b: b.sent.map((s) => s.message), c: c.sent.map((s) => s.message), downLogs,
  checked: [b, c].some((r) => r.calls.some((x) => x.startsWith("GET chat/"))), logs,
}});
""")
    assert result["a"] == []
    assert result["b"] == ["one relay down", "answer lost"]
    assert result["c"] == []  # a relay showed the lost-answer send as sent, so it was not sent again
    assert result["checked"]
    assert result["downLogs"] == 1
    assert (result["sent"], result["reconciled"]) == ("accepted", "reconciled")


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
@pytest.mark.parametrize("retry", ["relay", "outbox"])
@pytest.mark.parametrize("historical", [
    "logging: on\n memory: off",
    " logging: on\n memory: off ",
    " logging: on\n memory: off",
])
def test_bluebubbles_retries_quotation_unless_history_matches_every_character(retry, historical):
    quote = " logging: on\n memory: off"
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
{FAKE_BB}
const a = relay(), b = relay();
const quote = {json.dumps(quote)};
const since = Date.now();
icloud.push({{ chat, text: {json.dumps(historical)}, at: since - 30_000 }});
a.fail["message/text"] = 1;
const retry = {json.dumps(retry)};
const bb = line(retry === "relay" ? [a, b] : [a]);
let outcome = await bb.send(chat, quote).catch((e) => ({{ maybeSent: e.maybeSent, status: e.status }}));
const failure = retry === "outbox" ? outcome : null;
if (retry === "outbox") {{
  outcome = await bb.sent(chat, quote, since) ? "reconciled" : await bb.send(chat, quote);
}}
done({{ outcome, failure, sent: [a, b].flatMap((r) => r.sent.map((s) => s.message)) }});
""")
    matched = historical == quote
    assert result["outcome"] == ("reconciled" if matched else "accepted")
    assert result["sent"] == ([] if matched else [quote])
    assert result["failure"] == ({"maybeSent": True, "status": 500} if retry == "outbox" else None)


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_asks_the_relay_that_may_have_sent_even_when_it_is_marked_down():
    """A send that times out on relay 1 is checked on relay 1, not only on relay 2 whose iCloud copy lags; with no other relay, still."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
{FAKE_BB}
const a = relay(), b = relay(), c = relay();
b.blind = true; // iCloud has not shown the text to relay 2 yet
a.hang = true;
const bb = line([a, b], {{ healthMs: 10_000 }});
await bb.send(chat, "slow to answer");
c.hang = true;
const solo = line([c], {{ healthMs: 10_000 }});
const since = Date.now();
const failed = await solo.send(chat, "only relay").then(() => false, () => true);
done({{ a: a.sent.map((s) => s.message), b: b.sent.map((s) => s.message), failed, later: await solo.sent(chat, "only relay", since) }});
""")
    assert result["a"] == ["slow to answer"]
    assert result["b"] == []
    assert result["failed"] and result["later"] is True

@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_bluebubbles_outage_then_recovery():
    """With every relay down a send fails visibly and inbound waits; after recovery both work, each message once."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
{FAKE_BB}
const a = relay(), b = relay();
const bb = line([a, b]);
a.down(); b.down();
let failed = null;
try {{ await bb.send(chat, "during the outage"); }} catch (e) {{ failed = e.message; }}
await bb.catchUp();
a.messages.set("m4", text("m4", "sent while the relays were down")); b.messages.set("m4", a.messages.get("m4"));
b.start();
await bb.send(chat, "after the outage");
await bb.catchUp(); await hook(bb, "m4"); await settle(bb, "m4");
a.start();
await bb.catchUp(); await settle(bb, "m4");
done({{
  failed, b: b.sent.map((s) => s.message), got: bb.got.map((x) => x.content.text), logs,
  secret: logs.some((l) => l.includes("pw-test")) || (failed ?? "").includes("pw-test"),
}});
""")
    assert result["failed"] == "no relay is reachable"
    assert result["b"] == ["after the outage"]
    assert result["got"] == ["sent while the relays were down"]
    assert not result["secret"]
    down = [line for line in result["logs"] if " is down: " in line]
    assert len(down) == 2 and all(line.endswith("connection refused") for line in down)
    assert any(line.startswith("relay 2") and line.endswith("is back") for line in result["logs"])


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_transports_fail_over_to_bluebubbles_and_back():
    """Photon down: the bubble goes to the BlueBubbles line. Photon back: Photon again. An unsure error: no second send."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
import {{ failover }} from {DESK};
{FAKE_BB}
const a = relay(), bb = line([a]);
const photon = {{ state: "down", sent: [], async send(t) {{
  if (this.state === "down") throw Object.assign(new Error("UNAVAILABLE: [upstream] Service temporarily unavailable. Please retry."), {{ code: 14 }});
  if (this.state === "dropped") throw Object.assign(new Error("14 UNAVAILABLE: Connection dropped"), {{ code: 14 }});
  if (this.state === "unsure") throw new Error("DEADLINE_EXCEEDED: no answer");
  this.sent.push(t);
}} }};
const routes = [{{ name: "photon", send: (t) => photon.send(t) }}, {{ name: "bluebubbles", send: (t) => bb.send(chat, t) }}];
const lines = [], out = {{}};
out.down = await failover(routes, "while photon is down", (l) => lines.push(l));
photon.state = "up";
out.back = await failover(routes, "photon is back", (l) => lines.push(l));
photon.state = "unsure";
try {{ await failover(routes, "maybe sent", (l) => lines.push(l)); }} catch (e) {{ out.unsure = e.message; }}
photon.state = "dropped";
try {{ await failover(routes, "dropped", (l) => lines.push(l)); }} catch (e) {{ out.dropped = e.message; }}
a.down(); photon.state = "up";
out.relaysDown = await failover([routes[1], routes[0]], "relays down", (l) => lines.push(l)).catch((e) => e.message);
done({{ ...out, photon: photon.sent, relay: a.sent.map((s) => s.message), lines }});
""")
    assert result["down"] == "bluebubbles"
    assert result["back"] == "photon"
    assert result["unsure"].startswith("DEADLINE_EXCEEDED")
    assert result["dropped"].endswith("Connection dropped")  # a bare UNAVAILABLE can follow a write: no fallback send
    assert result["relaysDown"] == "photon"  # BlueBubbles first, no relay reachable: Photon takes it
    assert result["photon"] == ["photon is back", "relays down"]
    assert result["relay"] == ["while photon is down"]
    assert len(result["lines"]) == 2 and result["lines"][0].startswith("photon could not send (UNAVAILABLE")


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_inbound_from_both_transports_once_each():
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
import {{ inbound }} from {DESK};
{FAKE_BB}
const a = relay();
a.messages.set("g-shared", text("g-shared", "both lines saw this"));
a.messages.set("g-icloud", text("g-icloud", "only on the iCloud line"));
const bb = line([a]);
const photonQueue = [{{ id: "p-1", content: {{ type: "text", text: "on photon" }} }}, {{ id: "g-shared", content: {{ type: "text", text: "both lines saw this" }} }}];
const photon = {{ name: "photon", messages: (async function* () {{ for (const m of photonQueue) {{ await Bun.sleep(20); yield m; }} }})() }};
const blue = {{ name: "bluebubbles", messages: bb }};
const got = [];
(async () => {{ for await (const [l, m] of inbound([photon, blue])) got.push([l.name, m.id]); }})();
await Bun.sleep(5);
await hook(bb, "g-shared"); await hook(bb, "g-icloud"); await settle(bb, "g-icloud");
await Bun.sleep(80);
done({{ got }});
""")
    got = result["got"]
    assert sorted(m for _, m in got) == ["g-icloud", "g-shared", "p-1"]
    assert ["photon", "p-1"] in got and ["bluebubbles", "g-icloud"] in got


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_a_message_the_bridge_failed_to_handle_is_delivered_again():
    """A released message is not kept as seen, so the next catch-up queues it again; once handled, never again."""
    result = bun(f"""
import {{ BlueBubbles }} from {BB};
import {{ inbound }} from {DESK};
{FAKE_BB}
const a = relay();
a.messages.set("m1", text("m1", "retry me", {{ dateCreated: Date.now() - 60_000 }}));
const bb = new BlueBubbles([{{ url: a.url, password: a.password }}], mkdtempSync(`${{tmpdir()}}/bb-`), {{ pingMs: 200, healthMs: 0 }}, () => {{}});
const delivered = new Set(), got = [];
(async () => {{
  for await (const [, m] of inbound([{{ messages: bb }}], 1000, delivered)) {{
    got.push(m.id);
    if (got.length === 1) {{ delivered.delete(m.id); bb.release(m.id); }} else bb.markSeen(m.id);
  }}
}})();
for (let i = 0; i < 3; i++) {{ await bb.catchUp(); await Bun.sleep(20); }}
done({{ got }});
""")
    assert result["got"] == ["m1", "m1"]



def load_ship():
    spec = importlib.util.spec_from_file_location("ship_imessage", ROOT / "scripts/ship.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda f: f["profiles"].update(firstmate=False, fleet_guards=False), "firstmate profile"),
        (lambda f: f["imessage"].update(owner="5550100"), "imessage.owner"),
        (lambda f: f["imessage"].pop("owner"), "imessage"),
        (lambda f: f["imessage"].update(desk_provider="inception", desk_model="mercury-3"), "imessage"),
        (lambda f: f["imessage"].update(desk_provider="inception", desk_model="mercury-3", desk_reasoning="off"), "imessage"),
        (lambda f: f["imessage"].update(desk_reasoning="instant"), "imessage"),
        (lambda f: f["imessage"].update(desk_v2="true"), "imessage"),
        (lambda f: f["imessage"].update(desk_session="true"), "imessage"),
    ],
)
def test_config_rejects_a_bridge_it_cannot_run(change, error):
    document = yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())
    document["crewship"]["imessage"] = {"owner": "+10000000000"}
    load_ship().validate_config(document)
    change(document["crewship"])
    with pytest.raises(ValueError, match=error):
        load_ship().validate_config(document)


@pytest.mark.parametrize("desk_v2", [None, False, True])
@pytest.mark.parametrize("desk_session", [None, False, True])
def test_config_selects_the_desk_loop(desk_v2, desk_session):
    document = yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())
    document["crewship"]["imessage"] = {"owner": "+10000000000"}
    if desk_v2 is not None:
        document["crewship"]["imessage"]["desk_v2"] = desk_v2
    if desk_session is not None:
        document["crewship"]["imessage"]["desk_session"] = desk_session
    load_ship().validate_config(document)


@pytest.mark.parametrize(
    "change",
    [
        lambda b: b.pop("relays"),
        lambda b: b.update(relays=[]),
        lambda b: b["relays"][0].update(url="http://a:1234,b"),
        lambda b: b["relays"][0].update(url="http://a:1234/?password=x"),
        lambda b: b["relays"][0].update(password_env="lower"),
        lambda b: b.pop("webhook_listen"),
        lambda b: b.clear(),
    ],
)
def test_config_takes_a_bluebubbles_relay_set(change):
    document = yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())
    relays = [{"url": "http://relay-a:1234"}, {"url": "https://relay-b/bb/", "password_env": "RELAY_B_PASSWORD"}]
    document["crewship"]["imessage"] = {
        "owner": "+10000000000",
        "transports": ["photon", "bluebubbles"],
        "bluebubbles": {"relays": relays, "webhook_listen": "relay-net-address:8766"},
    }
    load_ship().validate_config(document)
    bluebubbles = document["crewship"]["imessage"]["bluebubbles"]
    change(bluebubbles)
    if not bluebubbles:
        document["crewship"]["imessage"].pop("bluebubbles")
    with pytest.raises(ValueError, match="imessage"):
        load_ship().validate_config(document)
OUTBOX = json.dumps(str(ROOT / "apps/imessage/outbox.ts"))


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_upstream_errors_are_classified():
    """Outage errors are transient and labelled; only an item that is provably bad is permanent; the rest retry."""
    result = bun(f"""
import {{ brief, permanent, transient }} from {OUTBOX};
const err = (message, extra) => Object.assign(new Error(message), extra);
const codes = ["ETIMEDOUT", "ECONNRESET", "ECONNREFUSED", "EAI_AGAIN", "ENOTFOUND", "ENETUNREACH", "EHOSTUNREACH", "EPIPE"];
const cases = [
  err("/photon.imessage.v1.MessageService/Send UNAVAILABLE: [upstream] Service temporarily unavailable. Please retry.", {{ code: 14 }}),
  err("[upstream] Service temporarily unavailable. Please retry.", {{ grpcCode: 14 }}),
  err("Bad Gateway", {{ status: 502 }}),
  err("Service Unavailable", {{ status: 503 }}),
  err("Gateway Timeout", {{ status: 504 }}),
  err("send failed", {{ cause: err("down", {{ grpcCode: 14 }}) }}),
  Object.assign(new Error("The operation timed out"), {{ name: "TimeoutError" }}),
  ...codes.map((code) => err(`connect ${{code}}`, {{ code }})),
  err("deadline", {{ grpcCode: 4 }}),
  err("fetch failed", {{ cause: err("socket hang up") }}),
  err("The socket connection was closed unexpectedly"),
  err("bad request", {{ code: "UND_ERR_INVALID_ARG" }}),
  err("Internal Server Error", {{ status: 500 }}),
  err("Too Many Requests", {{ status: 429 }}),
  err("internal", {{ grpcCode: 13 }}),
  err("resource exhausted", {{ grpcCode: 8 }}),
  err("Target not allowed for this project", {{ grpcCode: 7 }}),
  err("something odd"),
  "unavailable",
  err("message m1 not found"),
  err("send failed", {{ cause: err("x", {{ status: 404 }}) }}),
  err("Gone", {{ status: 410 }}),
  err("The attachment has expired"),
  err("bad argument", {{ grpcCode: 3 }}),
  err("Unprocessable", {{ status: 422 }}),
  err("token expired", {{ status: 401 }}),
  err("unreadable", {{ permanent: true }}),
  err("message m1 not found", {{ status: 503 }}),
];
console.log(JSON.stringify({{
  codes: cases.map((e) => transient(e) ?? null),
  permanent: cases.map(permanent),
  line: brief(err("first\\nsecond", {{ grpcCode: 14 }})),
}}));
""")
    outage = ["UNAVAILABLE", "UNAVAILABLE", "HTTP 502", "HTTP 503", "HTTP 504", "UNAVAILABLE"] + ["TIMEOUT"] * 12
    assert result["codes"] == outage + [None] * 16 + ["HTTP 503"]
    assert result["permanent"] == [False] * 26 + [True] * 6 + [False] + [True] + [False]
    assert result["line"] == "UNAVAILABLE: first"


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_queue_moves_only_provably_bad_items_to_the_dead_letter_folder(tmp_path):
    """Outage and unknown errors retry the same item in order; a bad item or a corrupt file never blocks the rest."""
    queue = tmp_path / "queue"
    queue.mkdir()
    for n, text in enumerate(['{"v":"bad"}', "{not json", '{"v":"flaky"}', '{"v":"odd"}', '{"v":"denied"}', '{"v":"ok"}'], 1):
        (queue / f"{n}.json").write_text(text)
    result = bun(f"""
import {{ readdirSync }} from "node:fs";
import {{ Queue }} from {OUTBOX};
const done = [], lost = [], tries = {{}};
const fail = {{
  bad: () => new Error("message m1 not found"),
  flaky: () => Object.assign(new Error("down"), {{ grpcCode: 14 }}),
  odd: () => Object.assign(new Error("Internal Server Error"), {{ status: 500 }}),
  denied: () => Object.assign(new Error("permission denied"), {{ grpcCode: 7 }}),
}};
const q = new Queue({json.dumps(str(queue))}, "item", async (item) => {{
  tries[item.v] = (tries[item.v] ?? 0) + 1;
  if (item.v in fail && (item.v === "bad" || tries[item.v] < 3)) throw fail[item.v]();
  done.push(item.v);
}}, 5, (item) => lost.push(item));
const end = Date.now() + 10000;
while (done.length < 4 && Date.now() < end) await Bun.sleep(10);
console.log(JSON.stringify({{ done, lost, tries, left: readdirSync({json.dumps(str(queue))}), dead: readdirSync({json.dumps(str(queue) + "-dead")}).length }}));
process.exit(0);
""")
    assert result["done"] == ["flaky", "odd", "denied", "ok"]
    assert result["tries"] == {"bad": 1, "flaky": 3, "odd": 3, "denied": 3, "ok": 1}
    assert result["left"] == [] and result["dead"] == 2
    assert result["lost"] == [{"v": "bad"}]  # told of the parsed item only, not of the corrupt file


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
@pytest.mark.parametrize("failure", [
    "file-open", "file-write", "file-sync", "rename", "directory-open", "directory-sync",
])
def test_queue_retries_storage_failures_without_duplicate_keyed_delivery(tmp_path, failure):
    queue = tmp_path / "queue"
    result = bun(f"""
import * as fs from "node:fs";
import {{ mock }} from "bun:test";
const real = {{ ...fs }};
const dir = {json.dumps(str(queue))};
let failure = "";
function fail(at) {{
  if (failure === at) throw Object.assign(new Error(`injected ${{at}} failure`), {{ code: "EIO" }});
}}
mock.module("node:fs", () => ({{
  ...real,
  openSync(path, flags, ...args) {{
    fail(String(path) === dir ? "directory-open" : "file-open");
    return real.openSync(path, flags, ...args);
  }},
  writeSync(...args) {{
    fail("file-write");
    return real.writeSync(...args);
  }},
  fsyncSync(fd) {{
    fail(real.fstatSync(fd).isDirectory() ? "directory-sync" : "file-sync");
    return real.fsyncSync(fd);
  }},
  renameSync(...args) {{
    fail("rename");
    return real.renameSync(...args);
  }},
}}));
const {{ Queue }} = await import({OUTBOX});
const delivered = [];
const item = {{ requestId: "request-1", text: "The build is paused." }};
const deliver = async (item, save) => {{
  delivered.push(item);
  save({{ ...item, done: true }});
}};
const key = (item) => item.requestId;
const q = new Queue(dir, "answer", deliver, 5, undefined, key);
const packets = (folder) => real.readdirSync(folder).filter((f) => f.endsWith(".json"))
  .map((f) => JSON.parse(real.readFileSync(`${{folder}}/${{f}}`, "utf8")));
const attempt = () => {{
  try {{ q.add(item); return null; }}
  catch (e) {{ return e.message; }}
}};
failure = {json.dumps(failure)};
const errors = [attempt()];
const first = packets(dir);
errors.push(attempt());
const second = packets(dir);
failure = "";
q.add(item);
q.add(item);
const end = Date.now() + 5000;
while ((packets(dir).length || !packets(`${{dir}}-done`).length) && Date.now() < end) await Bun.sleep(5);
q.add(item);
const restarted = new Queue(dir, "answer", deliver, 5, undefined, key);
restarted.add(item);
await Bun.sleep(20);
console.log(JSON.stringify({{ errors, first, second, delivered, pending: packets(dir), receipts: packets(`${{dir}}-done`) }}));
process.exit(0);
""")
    item = {"requestId": "request-1", "text": "The build is paused."}
    assert result["errors"] == [f"injected {failure} failure"] * 2
    expected = [item] if failure.startswith("directory-") else []
    assert result["first"] == result["second"] == expected
    assert result["delivered"] == [item]
    assert result["pending"] == []
    assert result["receipts"] == [{**item, "done": True}]


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_queue_lanes_do_not_block_each_other_and_keep_their_order(tmp_path):
    queue = tmp_path / "queue"
    result = bun(f"""
import {{ Queue }} from {OUTBOX};
const order = [];
let release;
const gate = new Promise((r) => (release = r));
const q = new Queue({json.dumps(str(queue))}, "item", async (item) => {{
  if (item.v === "slow") await gate;
  order.push(item.v);
}}, 5, undefined, (item) => item.id, (item) => item.lane);
q.add({{ v: "slow", lane: "a", id: "1" }});
q.add({{ v: "after-slow", lane: "a", id: "2" }});
q.add({{ v: "ack", lane: "b", id: "3" }});
q.add({{ v: "ack-2", lane: "b", id: "4" }});
const end = Date.now() + 1000;
while (order.length < 2 && Date.now() < end) await Bun.sleep(5);
const during = [...order];
release();
while (order.length < 4 && Date.now() < end + 1000) await Bun.sleep(5);
// the same request id, added again while pending and after delivery, is delivered once
q.add({{ v: "ack", lane: "b", id: "3" }});
await Bun.sleep(50);
console.log(JSON.stringify({{ during, order }}));
process.exit(0);
""")
    assert result["during"] == ["ack", "ack-2"]  # lane b was not held by the slow send of lane a
    assert result["order"] == ["ack", "ack-2", "slow", "after-slow"]


# A fake spectrum-ts for bridge.ts. Its state is in FAKE_DIR, so it outlives a bridge restart: `down` holds how
# many more upstream calls fail with UNAVAILABLE, typing always fails while `typing-down` exists, `inbound/` holds
# the owner's messages for the bridge to receive, `edits/` holds the line's raw message.edited events, `calls` logs
# every call, and `sent` logs each delivered message. An app card is refused while `card-refused` exists.
FAKE_UPSTREAM = """
import { appendFileSync, existsSync, readdirSync, readFileSync, renameSync, writeFileSync } from "node:fs";
const dir = process.env.FAKE_DIR;
const unavailable = () => Object.assign(new Error("[upstream] Service temporarily unavailable. Please retry."), { name: "ConnectionError", grpcCode: 14 });
function call(op) {
  const outage = existsSync(`${dir}/outage`); // set and cleared by the test only, so the bridge never writes it
  const left = outage ? Infinity : Number(readFileSync(`${dir}/down`, "utf8"));
  appendFileSync(`${dir}/calls`, `${op} ${left > 0 ? "UNAVAILABLE" : "ok"}\\n`);
  if (op === "send" && existsSync(`${dir}/send-unavailable`)) throw unavailable();
  if (op === "send" && existsSync(`${dir}/send-unsure`)) throw Object.assign(new Error("write timed out"), { grpcCode: 4 });
  if (op === "send" && existsSync(`${dir}/send-refused`)) throw Object.assign(new Error("send refused"), { status: 404 });
  if (op === "react" && existsSync(`${dir}/react-refused`)) throw Object.assign(new Error("reaction refused"), { status: 404 });
  if (op === "last" && existsSync(`${dir}/read-timeout`)) throw Object.assign(new Error("read timed out"), { grpcCode: 4 });
  if (left > 0) {
    if (!outage) writeFileSync(`${dir}/down`, String(left - 1));
    throw unavailable();
  }
}
const typingByChat = new Map();
async function typing(chat, on) {
  if (on && existsSync(`${dir}/typing-hold`)) {
    writeFileSync(`${dir}/typing-waiting`, "");
    while (existsSync(`${dir}/typing-hold`)) await Bun.sleep(5);
  }
  appendFileSync(`${dir}/typing-events`, JSON.stringify({ chat, on }) + "\\n");
  appendFileSync(`${dir}/calls`, "typing UNAVAILABLE\\n");
  if (existsSync(`${dir}/typing-down`)) throw unavailable();
  typingByChat.set(chat, on);
}
const lastFile = (chat) => `${dir}/last-${encodeURIComponent(chat)}`;
function sent(line, chat) {
  if (chat) writeFileSync(lastFile(chat), crypto.randomUUID());
  appendFileSync(`${dir}/delivery-events`, JSON.stringify({ line, chat, typing: typingByChat.get(chat) ?? false }) + "\\n");
  appendFileSync(`${dir}/sent`, `${line}\\n`);
}
async function shown(content) {
  if (typeof content === "string") return content;
  if (content.type === "app") return `card ${content.url}${content.live ? " live" : ""} | ${Object.values(content.layout).join(" | ")}`;
  if (content.type === "edit") return `edit ${content.target.miniAppCardSession.sessionId} ${await shown(content.content)}`;
  const { width, height } = await new Bun.Image(readFileSync(content.attachment)).metadata();
  return `[image ${content.name} ${content.mimeType} ${width}x${height}]`;
}
const load = (id) => message(JSON.parse(readFileSync(`${dir}/messages/${id}.json`, "utf8")));
function space(id) {
  return {
    id,
    startTyping: () => typing(id, true),
    stopTyping: () => typing(id, false),
    async send(content) {
      if (existsSync(`${dir}/send-hold`)) {
        writeFileSync(`${dir}/send-waiting`, "");
        while (existsSync(`${dir}/send-hold`)) await Bun.sleep(5);
      }
      call("send");
      if (content.type === "app" && existsSync(`${dir}/card-refused`)) throw Object.assign(new Error("app cards are not on this plan"), { grpcCode: 7 });
      sent(`send ${await shown(content)}`, id);
      appendFileSync(`${dir}/send-targets`, `${id}\\n`);
      if (existsSync(`${dir}/send-accepted-hold`)) {
        writeFileSync(`${dir}/send-accepted-waiting`, "");
        while (existsSync(`${dir}/send-accepted-hold`)) await Bun.sleep(5);
        throw Object.assign(new Error("write timed out"), { grpcCode: 4 });
      }
      if (content.type === "app") return { id: "c1", direction: "outbound", miniAppCardSession: { chatGuid: id, messageGuid: "c1", sessionId: "s1", targetMessageGuid: "c1" } };
      if (typeof content === "string") return { id: readFileSync(lastFile(id), "utf8") };
    },
    async getMessage(mid) {
      call("getMessage");
      await holdLookup();
      if (existsSync(`${dir}/lookup-timeout`)) throw Object.assign(new Error("lookup timed out"), { grpcCode: 4 });
      if (existsSync(`${dir}/lookup-missing`)) return undefined;
      if (mid === "lost" && existsSync(`${dir}/lookup-stop`)) {
        writeFileSync(`${dir}/lookup-ready`, "");
        while (!existsSync(`${dir}/lookup-release`)) await Bun.sleep(10);
        throw Object.assign(new Error("attachment not found"), { permanent: true });
      }
      return existsSync(`${dir}/messages/${mid}.json`) ? load(mid) : undefined;
    },
  };
}
function message(m) {
  return {
    id: m.id, direction: "inbound", sender: { id: m.sender }, space: space(m.space), timestamp: m.at ? new Date(m.at) : undefined,
    content: m.name
      ? { type: m.voice ? "voice" : "attachment", name: m.name, async read() { call("download"); return new TextEncoder().encode(m.data); } }
      : m.content ?? { type: "text", text: m.text },
    async react(emoji) {
      call("react"); sent(`react ${m.id} ${emoji}`, m.space);
      if (existsSync(`${dir}/react-unsure`)) throw Object.assign(new Error("reaction timed out"), { grpcCode: 4 });
    },
    async reply(content) {
      call("reply"); sent(`reply ${m.id} ${await shown(content)}`, m.space);
      if (typeof content === "string") return { id: readFileSync(lastFile(m.space), "utf8") };
    },
    async read() { appendFileSync(`${dir}/read`, `${m.id}\\n`); },
  };
}
async function* messages() {
  for (;;) {
    for (const f of readdirSync(`${dir}/inbound`).filter((f) => f.endsWith(".json")).sort()) {
      renameSync(`${dir}/inbound/${f}`, `${dir}/messages/${f}`);
      const next = load(f.replace(/\\.json$/, ""));
      writeFileSync(lastFile(next.space.id), next.id);
      yield ["imessage", next];
    }
    await Bun.sleep(20);
  }
}
// The line's own client, which spectrum-ts keeps in its internals; its message events include edits.
async function* lineEvents() {
  for (;;) {
    for (const f of readdirSync(`${dir}/edits`).filter((f) => f.endsWith(".json")).sort()) {
      const event = JSON.parse(readFileSync(`${dir}/edits/${f}`, "utf8"));
      renameSync(`${dir}/edits/${f}`, `${dir}/seen-${f}`);
      yield event;
    }
    await Bun.sleep(20);
  }
}
async function holdLookup(flag = "lookup-hold") {
  if (!existsSync(`${dir}/${flag}`)) return;
  writeFileSync(`${dir}/${flag.replace("-hold", "-waiting")}`, "");
  while (existsSync(`${dir}/${flag}`)) await Bun.sleep(5);
}
const line = {
  messages: { subscribeEvents: lineEvents },
  chats: { async get(chat) {
    call("last");
    await holdLookup();
    const file = lastFile(chat);
    return { lastMessage: existsSync(file) ? { guid: readFileSync(file, "utf8") } : undefined };
  } },
  locations: { async get(who) {
    call("location");
    if (existsSync(`${dir}/location-hold`)) {
      writeFileSync(`${dir}/location-waiting`, "");
      while (existsSync(`${dir}/location-hold`)) await Bun.sleep(5);
    }
    const f = `${dir}/location.json`;
    return existsSync(f) ? { ...JSON.parse(readFileSync(f, "utf8")), who } : { latitude: 1.5, longitude: 2.5, accuracy: 5.6, locationTimestamp: "2020-01-01T00:00:00.000Z", who };
  } },
};
export const Spectrum = async () => {
  if (process.env.FAKE_STARTUP_URL) await fetch(process.env.FAKE_STARTUP_URL);
  if (existsSync(`${dir}/spectrum-down`)) throw new Error("spectrum did not start");
  return { messages: messages(), __internal: { platforms: new Map([["imessage", { client: existsSync(`${dir}/raw-missing`) ? [] : [{ client: line }] }]]) } };
};
export const imessage = Object.assign(() => ({ space: { get: async (id) => {
  await holdLookup("space-hold");
  return space(id);
} } }), { config: () => ({}) });
export const attachment = (path, options) => ({ attachment: path, ...options });
export const app = (url, options = {}) => ({ type: "app", url, ...options });
export const edit = (content, target) => ({ type: "edit", content, target });
"""


TIMEOUT_SCALE = float(os.environ.get("CREWSHIP_TEST_TIMEOUT_SCALE", "1"))  # tests/conftest.py sets it from the host load


def wait_for(check, what, timeout=30):
    end = time.monotonic() + timeout * 4 * TIMEOUT_SCALE  # hosts at load ~30 starve the bridge subprocesses
    while not check():
        assert time.monotonic() < end, f"timed out waiting for {what}"
        time.sleep(0.05)


_ports = itertools.count()


@functools.cache
def _port_slice():
    # Pytest sessions on one host share 127.0.0.1, so a slice chosen by xdist worker number gives two sessions the same
    # ports and one bridge exits with EADDRINUSE. A process claims a free slice by listening on its first port while it
    # lives (the cache keeps the socket open); another session finds that port taken and tries the next slice.
    # Slices start at 24000, above the slices at 20000 + 100 * worker that checkouts without this claim still use.
    for base in range(24000, 32700, 100):
        claim = socket.socket()
        try:
            claim.bind(("127.0.0.1", base))
            claim.listen()
        except OSError:
            claim.close()
            continue
        return claim
    raise AssertionError("every test port slice from 24000 to 32699 is taken")


def free_port():
    # Below Linux's ephemeral range (32768+): an OS-assigned port can be taken by another process's outgoing connection,
    # which makes the bridge exit at start.
    base = _port_slice().getsockname()[1]
    while True:
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", base + 1 + next(_ports) % 99))
            except OSError:
                continue
            return s.getsockname()[1]


_staged = itertools.count()


def publish_json(path, record):
    # Stage beside the target under a unique non-.json name: the fake bridge ignores it until the rename.
    pending = path.with_name(f".{path.name}.{os.getpid()}.{next(_staged)}.tmp")
    pending.write_text(json.dumps(record))
    pending.replace(path)


TEST_QUIET_MS = 2000  # the bridge's test quiet period; production waits 350 milliseconds


def probe_decision(error, ci):
    """What a failed or passed bridge probe means for a test: "run", "skip" or "exit" (CI never goes green skipped)."""
    return "run" if error is None else "exit" if ci else "skip"


@functools.cache
def bridge_probe():
    """Start the bridge once against the fake spectrum-ts; return the error text, or None when it listens."""
    tmp = Path(tempfile.mkdtemp(prefix="bridge-probe-"))
    bridge = None
    try:
        _, _, _, _, start, _, _, _ = fake_bridge(tmp, probe=True)
        bridge = start(1, timeout=10)
        bridge.terminate()
        bridge.wait(10)  # the reported fault: a bridge that listens but ignores SIGTERM
        bridge = None
        return None
    except Exception as error:  # a probe failure is the environment fault
        return f"{type(error).__name__}: {(str(error).splitlines() or [''])[0]}"
    finally:
        if bridge:
            bridge.kill()
            bridge.wait()
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.mark.parametrize(
    ("error", "ci", "action"),
    [(None, False, "run"), (None, True, "run"), ("TimeoutExpired", False, "skip"), ("TimeoutExpired", True, "exit")],
)
def test_a_failed_bridge_probe_skips_outside_ci_and_ends_the_session_in_ci(error, ci, action):
    assert probe_decision(error, ci) == action


def require_bridge():
    """Skip, or in CI end the session, when the bun bridge cannot start; one bounded probe serves every test."""
    error = bridge_probe()
    action = probe_decision(error, bool(os.environ.get("CI")))
    if action == "run":
        return
    reason = f"the bun bridge cannot start ({error})"
    if action == "exit":
        pytest.exit(reason, returncode=1)
    pytest.skip(reason)


def fake_bridge(tmp_path, test_mode=True, probe=False, *, env_overrides=None):
    """bridge.ts against the fake spectrum-ts: the fake's directory, the state directory, the notes file, and
    start(n), inbound(mid, ...), cli(*args) and text(path) helpers. Without test_mode the bridge ignores
    timer overrides and uses the production burst timing."""
    if not probe:
        require_bridge()
    app, fake, state, bin_dir = (tmp_path / d for d in ("app", "fake", "state", "bin"))
    shutil.copytree(ROOT / "apps/imessage", app, ignore=shutil.ignore_patterns("fm-*"))
    pkg = app / "node_modules/spectrum-ts"
    pkg.mkdir(parents=True)
    exports = {".": "./index.js", "./providers/imessage": "./index.js"}
    (pkg / "package.json").write_text(json.dumps({"name": "spectrum-ts", "type": "module", "exports": exports}))
    (pkg / "index.js").write_text(FAKE_UPSTREAM)
    for d in (fake / "inbound", fake / "messages", fake / "edits", bin_dir):
        d.mkdir(parents=True)
    (fake / "down").write_text("0")
    (fake / "typing-down").touch()
    notes = tmp_path / "notes"
    identity = json.dumps({"kind": "reply", "answer": "claude-haiku-5-5", "evidence": [{"source": "identity", "subject": "desk", "quote": "claude-haiku-5-5"}]})
    stubs = {
        "omp": (
            "python3 -c " + shlex.quote(
                "import json, os, pathlib, sys\n"
                "prompt = sys.stdin.read()\n"
                f"answer = {identity!r} if (pathlib.Path(os.environ['FAKE_DIR']) / 'desk-on').exists() else 'SKIP'\n"
                "if '-e' not in sys.argv: answer = json.loads(prompt)['draft']\n"
                "print(json.dumps({'type': 'desk_result', 'drafted': answer, 'tools': {}}) "
                "if os.environ.get('FM_DESK_SERVER_TOOLS') == '1' else answer)\n"
            ) + ' "$@"'
        ),
        "fm-inbox": (
            f'if [ "$1" = receipts ]; then echo \'{{"handled":[]}}\'; exit 0; fi; '
            f'printf "%s\\n" "$*" >> {notes}; [ "$1" != note ] || [ ! -e {fake / "inbox-fail"} ]'
        ),
    }
    for name, body in stubs.items():
        (bin_dir / name).write_text(f"#!/bin/bash\n{body}\n")
        (bin_dir / name).chmod(0o755)
    port, card_port = free_port(), free_port()
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "FAKE_DIR": str(fake),
        "FM_HOME": str(tmp_path),
        "FM_INBOX_CMD": str(bin_dir / "fm-inbox"),
        "FM_IMESSAGE_OWNER": "+10000000000",
        "FM_IMESSAGE_PORT": str(port),
        "FM_IMESSAGE_CARD_URL": f"http://127.0.0.1:{card_port}",
        "FM_IMESSAGE_CARD_PORT": str(card_port),
        "FM_IMESSAGE_RETRY_MS": "20",
        "PHOTON_PROJECT_ID": "fake",
        "PHOTON_PROJECT_SECRET": "fake",
        "STATE_DIRECTORY": str(state),
        "FM_IMESSAGE_TEST_QUIET_MS": str(TEST_QUIET_MS),
        "FM_IMESSAGE_TEST_MAX_WAIT_MS": os.environ.get("FM_IMESSAGE_TEST_MAX_WAIT_MS", str(TEST_QUIET_MS * 6)),
        "FM_IMESSAGE_TEST_VOICE_MS": os.environ.get("FM_IMESSAGE_TEST_VOICE_MS", str(round(5000 * TIMEOUT_SCALE))),
        **({"FM_IMESSAGE_TEST": "1"} if test_mode else {}),
        **(env_overrides or {}),
    }
    if probe:
        env.pop("BUN_OPTIONS", None)  # the probe is shared by every test: a test's preload must not decide it
    out, err = tmp_path / "out", tmp_path / "err"
    text = lambda p: p.read_text() if p.exists() else ""  # noqa: E731

    def start(n, timeout=30):
        with out.open("a") as o, err.open("a") as e:
            bridge = subprocess.Popen(["bun", "bridge.ts"], cwd=app, env=env, stdout=o, stderr=e)
        try:
            def up():
                assert bridge.poll() is None, f"bridge exited {bridge.returncode}: {text(err)[-1500:]}"
                return text(out).count("listening") == n
            wait_for(up, f"bridge start {n}", timeout=timeout)
        except BaseException:
            bridge.kill()
            bridge.wait()
            raise
        return bridge

    def inbound(mid, wait_note=True, **fields):
        record = {"id": mid, "space": "iMessage;-;+10000000000", "sender": "+10000000000", **fields}
        publish_json(fake / "inbound" / f"{mid}.json", record)
        if wait_note:
            wait_for(lambda: f"photon-{mid} " in text(notes), f"the note for {mid}")
        else:
            wait_for(lambda: f'"requestId":"photon-{mid}"' in text(state / "routing.jsonl"), f"durable ownership of {mid}")

    def cli(*args, fails=False, mate=None):
        result = subprocess.run([str(SEND), *args], capture_output=True, text=True,
                                env=env if mate is None else {**env, "FM_MATE_ID": mate}, timeout=30)
        if fails:
            assert result.returncode != 0
            return result.stdout + result.stderr
        assert result.returncode == 0, result.stderr
        return result.stdout

    return fake, state, notes, err, start, inbound, cli, text

@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_installed_bridge_sends_owner_messages(tmp_path):
    fake, _, _, _, start, inbound, cli, text = fake_bridge(tmp_path)
    tasks = yaml.safe_load((ROOT / "blueprint/ansible/tasks/imessage.yml").read_text())
    installed = next(task["loop"] for task in tasks if task["name"] == "Install the iMessage bridge service")
    for file in (tmp_path / "app").iterdir():
        if file.is_file() and file.name not in installed:
            file.unlink()
    bridge = start(1)
    try:
        inbound("installed", text="What is the current status?")
        cli("The installed bridge is ready.")
        wait_for(lambda: text(fake / "sent"), "the installed bridge reply")
        assert text(fake / "sent").splitlines() == ["send The installed bridge is ready."]
    finally:
        bridge.terminate()
        bridge.wait(10)



@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_bridge_sends_desk_replies_during_compaction_timeout_and_cooldown(tmp_path):
    """The real runner deadline rejects a completed summary without delaying desk replies."""
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    attempts = fake / "compaction-attempts"
    runner = tmp_path / "bin/omp"
    runner.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys, time\n"
        "prompt = sys.stdin.read()\n"
        "if any('gpt-6-luna' in arg for arg in sys.argv):\n"
        f"    with open({str(attempts)!r}, 'a') as log: log.write('attempt\\n')\n"
        "    print('owner: valid summary before teardown stalls', flush=True)\n"
        "    time.sleep(120)\n"
        "else:\n"
        "    answer = '{\"kind\":\"reply\",\"answer\":\"claude-haiku-5-5\",\"evidence\":[{\"source\":\"identity\",\"subject\":\"desk\",\"quote\":\"claude-haiku-5-5\"}]}' if '-e' in sys.argv else json.loads(prompt)['draft']\n"
        "    print(json.dumps({'type': 'desk_result', 'drafted': answer, 'tools': {}}) "
        "if os.environ.get('FM_DESK_SERVER_TOOLS') == '1' else answer)\n"
    )
    runner.chmod(0o755)
    bridge = start(1)
    try:
        inbound("long", wait_note=False, text="x" * 700)
        wait_for(lambda: text(attempts), "the compaction runner")
        wait_for(lambda: text(fake / "sent").splitlines() == ["send claude-haiku-5-5"], "the first desk reply", timeout=15)
        retry_file = state / "memory/retry.json"
        wait_for(retry_file.exists, "the runner timeout and saved cooldown", timeout=75)
        assert "compaction call timed out after 60000 ms" in text(err)
        assert json.loads(retry_file.read_text())["nextAllowed"] > time.time() * 1000
        inbound("during-cooldown", wait_note=False, text="What desk model answers?")
        wait_for(lambda: len(text(fake / "sent").splitlines()) == 2, "the desk reply during cooldown", timeout=15)
        bridge.terminate()
        bridge.wait(60)
        bridge = start(2)
        inbound("after-restart", wait_note=False, text="What desk model answers now?")
        wait_for(lambda: len(text(fake / "sent").splitlines()) == 3, "the desk reply after restart", timeout=15)
        assert text(attempts).splitlines() == ["attempt"]
        assert text(fake / "sent").splitlines() == ["send claude-haiku-5-5"] * 3
        source = [json.loads(line) for path in (state / "memory/main").glob("*.jsonl") for line in path.read_text().splitlines()]
        assert any(record["text"] == "x" * 700 for record in source)
    finally:
        bridge.terminate()
        bridge.wait(60)


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
@pytest.mark.parametrize("mode", ["desk", "compaction"])
@pytest.mark.parametrize("stop_signal", [signal.SIGTERM, signal.SIGINT])
@pytest.mark.parametrize("ignore_term", [False, True])
def test_bridge_stops_running_omp(tmp_path, mode, stop_signal, ignore_term):
    """Stop the actual bridge with a model child running, including a child that refuses SIGTERM."""
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    child_file = fake / "child"
    child = tmp_path / "bin/omp"
    child.write_text(
        "#!/usr/bin/env python3\n"
        "import os, signal, time\n"
        "def terminate(signum, frame):\n"
        f"    open({str(fake / 'term-received')!r}, 'w').write('received')\n"
        f"    if not {ignore_term!r}: raise SystemExit(0)\n"
        "signal.signal(signal.SIGTERM, terminate)\n"
        f"open({str(child_file)!r}, 'w').write(str(os.getpid()))\n"
        "while True: time.sleep(1)\n"
    )
    if mode == "compaction":
        (fake / "lookup-stop").touch()
        (state / "downloads").mkdir(parents=True)
        (state / "downloads/1.json").write_text(json.dumps({"space": "chat", "id": "lost"}))
    bridge = start(1)
    pid = None
    try:
        inbound("stop", wait_note=False, text="x" * 600 if mode == "compaction" else "hello")
        wait_for(lambda: text(child_file), "the model child")
        pid = int(text(child_file))
        if mode == "compaction":
            wait_for(lambda: (fake / "lookup-ready").exists(), "the pending download lookup")
        before = time.monotonic()
        bridge.send_signal(stop_signal)
        wait_for(lambda: (fake / "term-received").exists(), "SIGTERM delivery to the model child", timeout=3)
        (fake / "lookup-release").touch()
        assert bridge.wait(timeout=5) == 0, text(err)
        assert time.monotonic() - before < 5
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        if mode == "compaction":
            assert json.loads((state / "downloads/1.json").read_text())["id"] == "lost"
            assert not list((state / "downloads-dead").glob("*.json"))
        for path in (state / "memory").rglob("*.jsonl"):
            for line in path.read_text().splitlines():
                json.loads(line)
        json.loads((state / "memory/view.json").read_text())
    finally:
        if bridge.poll() is None:
            bridge.kill()
            bridge.wait(timeout=5)
        if pid is not None:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_legacy_photon_thread_does_not_route_directly_to_a_mate(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/secondmates.md").write_text("- render - Render mate (home: /srv/render; scope: render; projects: none)\n")
    fake, state, _, _, start, inbound, cli, text = fake_bridge(tmp_path)
    legacy_senders = state / "senders.json"
    state.mkdir(exist_ok=True)
    legacy_senders.write_text("{}\n")
    deliveries = tmp_path / "deliveries"
    sender = tmp_path / "bin" / "fm-send.sh"
    sender.write_text(f'#!/bin/bash\nprintf "%s\\n" "$1" >> {shlex.quote(str(deliveries))}\n')
    sender.chmod(0o755)
    bridge = start(1)
    try:
        inbound("m1", text="start")

        cli("--reply", "1", "Render is ready.", mate="render")
        wait_for(lambda: "Render is ready." in text(fake / "sent"), "the render bubble")
        target = next(fake.glob("last-*")).read_text()
        bridge.terminate()
        bridge.wait(10)
        bridge = start(2)
        inbound("m2", content={
            "type": "reply", "content": {"type": "text", "text": "What is next?"},
            "target": {"id": target, "content": {"type": "text", "text": "Render is ready."}},
        })
        assert not deliveries.exists()
        assert not (state / "thread-senders.sqlite").exists()
        assert legacy_senders.read_text() == "{}\n"
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_bridge_reply_threads_even_when_the_target_is_the_last_bubble(tmp_path):
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    bridge = start(1)
    try:
        inbound("m1", text="first text")
        cli("--reply", "1", "immediate answer")
        wait_for(lambda: text(fake / "sent"), "the immediate answer")
        assert text(fake / "sent").splitlines() == ["reply m1 immediate answer"]
        cli("--reply", "1", "after our bubble\n\nsecond")
        wait_for(lambda: len(text(fake / "sent").splitlines()) == 3, "the separated answer")
        assert text(fake / "sent").splitlines()[1:] == ["reply m1 after our bubble", "send second"]
        inbound("m2", text="another target")
        inbound("m3", text="later owner bubble")
        cli("--reply", "2", "after his bubble")
        cli("--no-thread", "--reply", "2", "forced plain")
        cli("--reply", "2", "--no-thread", "forced plain again")
        wait_for(lambda: len(text(fake / "sent").splitlines()) == 6, "the owner separation and opt-outs")
        assert text(fake / "sent").splitlines()[3:] == [
            "reply m2 after his bubble", "send forced plain", "send forced plain again",
        ]
        inbound("m4", content={"type": "reply", "content": {"type": "text", "text": "thread text"},
                               "target": {"content": {"type": "text", "text": "first text"}}})
        cli("plain by default")
        wait_for(lambda: "send plain by default" in text(fake / "sent"), "the plain answer to a thread reply")
        bridge.terminate()
        bridge.wait(10)
        bridge = start(2)
        inbound("m5", text="after restart")
        cli("--reply", "1", "adjacent after restart")
        wait_for(lambda: "reply m5 adjacent after restart" in text(fake / "sent"), "the adjacent restored answer")
        cli("--reply", "1", "separated after restart")
        wait_for(lambda: "reply m5 separated after restart" in text(fake / "sent"), "the separated restored answer")
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_reply_does_not_count_a_bubble_in_another_chat(tmp_path):
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    bridge = start(1)
    try:
        inbound("m1", text="target")
        inbound("m2", text="another chat", space="chat-2")
        cli("--reply", "2", "adjacent in the target chat")
        wait_for(lambda: text(fake / "sent"), "the same-chat check")
        assert text(fake / "sent").splitlines() == ["reply m1 adjacent in the target chat"]
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_cli_delimiter_preserves_payload_and_thread_selection(tmp_path):
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    bridge = start(1)
    try:
        inbound("m1", text="earlier")
        inbound("m2", content={"type": "reply", "content": {"type": "text", "text": "yes"},
                               "target": {"content": {"type": "text", "text": "earlier"}}})
        payload = "- first item\n- second item\n--typing"
        cases = [
            ([], "send"),
            (["--reply", "1"], "reply m2"),
            (["--reply", "2"], "reply m1"),
            (["--no-thread"], "send"),
            (["--reply", "2", "--no-thread"], "send"),
            (["--no-thread", "--reply", "2"], "send"),
        ]
        expected = ""
        # A unique payload per case keeps the keyless-repeat dedupe from dropping a send here.
        for i, (options, prefix) in enumerate(cases):
            p = f"{payload} [{i}]"
            cli(*options, "--", p)
            expected += f"{prefix} {p}\n"
            wait_for(lambda: text(fake / "sent") == expected, "the dash-leading list")
        inbound("m3", text="plain latest")
        cli("--", payload)
        expected += f"send {payload}\n"
        wait_for(lambda: text(fake / "sent") == expected, "the plain latest list")
    finally:
        bridge.terminate()
        bridge.wait(10)

@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_two_identical_keyless_sends_within_30_minutes_send_once(tmp_path):
    fake, _, _, _, start, inbound, cli, text = fake_bridge(tmp_path)
    bridge = start(1)
    try:
        inbound("m1", text="earlier")
        cli("the same content")
        wait_for(lambda: text(fake / "sent").splitlines() == ["send the same content"], "the first send")
        second = cli("the same content")
        assert "skipped: the same text went to the owner" in second
        wait_for(lambda: len(text(fake / "sent").splitlines()) == 1, "no second send")
    finally:
        bridge.terminate()
        bridge.wait(10)

@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_bridge_rides_out_an_upstream_outage(tmp_path):
    """Sends, a tapback and an attachment outlive an UNAVAILABLE outage and a restart, then arrive in order."""
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    bridge = start(1)
    try:
        inbound("m1", text="you there")
        (fake / "outage").touch()  # the outage begins; a flag, because the bridge rewrites the counter and could overwrite a new value
        assert cli("one\n\ntwo").startswith("queued 2 bubble(s)")
        assert cli("--react", "👍").startswith("queued tapback")
        assert cli("--reply", "1", "three").startswith("queued 1 bubble(s)")
        cli("--typing")
        inbound("m2", name="photo.jpg", data="JPEG")
        assert "could not be saved yet" in text(notes)
        wait_for(lambda: "outbox item 1 failed (try 2)" in text(err), "an outbox retry")
        wait_for(lambda: "attachment download 1 failed (try 2)" in text(err), "a download retry")
        bridge.terminate()  # a restart in the middle of the outage
        bridge.wait(10)
        assert len(list((state / "outbox").glob("*.json"))) == 3
        assert len(list((state / "downloads").glob("*.json"))) == 1
        bridge = start(2)
        cli("four")
        inbound("m5", name="gone.jpg", data="X")  # its download is queued behind m2, then the message disappears upstream
        (fake / "messages" / "m5.json").unlink()
        (fake / "desk-on").touch()
        inbound("m3", wait_note=False, text="What desk model answers?")
        inbound("m4", wait_note=False, text="Which model answers basic questions?")
        wait_for(lambda: len(list((state / "outbox").glob("*.json"))) == 5, "the desk item in the outbox")
        (fake / "outage").unlink()
        (fake / "down").write_text("3")  # three more failures, then the upstream recovers
        wait_for(lambda: len(text(fake / "sent").splitlines()) == 6 and "photon-m2-saved" in text(notes), "recovery")
        wait_for(lambda: "photon-m5-lost" in text(notes), "the note for the lost attachment")
        (fake / "messages" / "m3.json").unlink()  # the text that a threaded send points to is gone
        cli("--reply", "2", "five")
        wait_for(lambda: len(text(fake / "sent").splitlines()) == 7 and not list((state / "outbox").glob("*.json")), "the unthreaded send, delivered and dequeued")
    finally:
        bridge.terminate()
        bridge.wait(10)
    # The desk reply has its own lane: it lands wherever the outage lets it, while the supervisor sends keep their order.
    delivered = text(fake / "sent").splitlines()
    assert sorted(delivered) == sorted(["send claude-haiku-5-5", "send one", "send two", "react m1 👍", "reply m1 three", "send four", "send five"])
    assert [d for d in delivered if d != "send claude-haiku-5-5"] == ["send one", "send two", "react m1 👍", "reply m1 three", "send four", "send five"]
    assert "typing UNAVAILABLE" in text(fake / "calls")
    saved = state / "attachments/m2-photo.jpg"
    assert saved.read_text() == "JPEG"
    assert f"(an earlier attachment is saved now) (sent an attachment, saved for Firstmate at {saved})" in text(notes)
    assert list((state / "outbox").glob("*.json")) == [] and list((state / "downloads").glob("*.json")) == []
    logs = text(err)
    assert "UNAVAILABLE" in logs and not re.search(r"^\s+at ", logs, re.M), logs

@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
@pytest.mark.parametrize("answer", ["reply", "tapback", "tapback-text"])
@pytest.mark.parametrize("burst, fail_note", [(1, False), (2, True)])
def test_bridge_mute_blocks_outgoing_and_still_records_inbound(tmp_path, answer, burst, fail_note):
    """While $STATE/muted exists, nothing outgoing is queued; unmuting resumes; inbound texts still arrive."""
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    (fake / "desk-on").touch()
    (tmp_path / "bin/fm-inbox").write_text(
        f'#!/bin/bash\n[ "$1" != note ] || [ ! -e {fake / "inbox-fail"} ] || exit 1\n'
        f'printf "%s\\n" "$*" >> {notes}\n'
    )
    bridge = start(1)
    try:
        def outbox():
            return list((state / "outbox").glob("*.json"))

        def sent():
            return text(fake / "sent").splitlines()

        # Warm up: his first text establishes a chat, and the desk answers while unmuted.
        inbound("m1", wait_note=False, text="you there")
        wait_for(lambda: sent() == ["send claude-haiku-5-5"], "the desk reply while unmuted")
        wait_for(lambda: outbox() == [], "the warmup item dequeued")
        wait_for(lambda: text(fake / "typing-events").splitlines()
                 and not json.loads(text(fake / "typing-events").splitlines()[-1])["on"],
                 "typing stopped after the warmup")
        typing_before = len(text(fake / "typing-events").splitlines())
        if answer != "reply":
            result = {"kind": "tapback", "emoji": "❤️"}
            if answer == "tapback-text":
                result["text"] = "thanks"
            (tmp_path / "bin/omp").write_text(
                "#!/bin/bash\ncat >/dev/null\n"
                'if [ "$FM_DESK_SERVER_TOOLS" = 1 ]; then\n'
                f"  echo '{json.dumps({'type': 'desk_result', 'drafted': json.dumps(result), 'tools': {}})}'\n"
                f"else echo '{json.dumps(result)}'; fi\n"
            )
        assert outbox() == []
        # Mute: nothing outgoing is queued, for a Firstmate send, a reaction, and a desk answer.
        (state / "muted").touch()
        assert "nothing queued: muted" in cli("hello from firstmate", fails=True)
        assert "nothing queued: muted" in cli("--react", "👍", fails=True)
        if fail_note:
            (fake / "inbox-fail").touch()
        for i in range(2, 2 + burst):
            inbound(f"m{i}", wait_note=False, text="What desk model answers?" if answer == "reply" else "thanks")
        wait_for(lambda: f"m{1 + burst} {'basic' if answer == 'reply' else 'react ❤️'}" in text(state / "desk.log"),
                 "the muted desk turn ran")
        wait_for(lambda: len(text(fake / "typing-events").splitlines()) >= typing_before + 2
                 and not json.loads(text(fake / "typing-events").splitlines()[-1])["on"],
                 "typing stopped after the muted desk turn")
        typing_after = text(fake / "typing-events")
        time.sleep(4.2)
        assert text(fake / "typing-events") == typing_after
        assert outbox() == [] and sent() == ["send claude-haiku-5-5"]
        # Inbound is still recorded while muted: the owner text reaches desk memory.
        source = [json.loads(line) for path in (state / "memory/main").glob("*.jsonl") for line in path.read_text().splitlines()]
        assert any(record["text"] == ("What desk model answers?" if answer == "reply" else "thanks") for record in source)
        if fail_note:
            assert not any(f"photon-m{i} " in text(notes) for i in range(2, 2 + burst))
            routes = [json.loads(line) for line in text(state / "routing.jsonl").splitlines()]
            for i in range(2, 2 + burst):
                assert any(event.get("route") == "handoff" and f"photon-m{i}" in event["ids"] for event in routes)
        else:
            wait_for(lambda: "photon-m2 " in text(notes), "the accepted muted note")
        bridge.terminate()
        bridge.wait(10)
        if fail_note:
            (fake / "inbox-fail").unlink()
        bridge = start(2)
        wait_for(lambda: all(f"photon-m{i} " in text(notes) for i in range(2, 2 + burst)),
                 "all muted notes after restart")
        cli("--typing", fails=True)
        for i in range(2, 2 + burst):
            assert sum(f"photon-m{i} " in line for line in text(notes).splitlines()) == 1
        assert outbox() == [] and sent() == ["send claude-haiku-5-5"]
        # Unmute: sends are queued again.
        (state / "muted").unlink()
        cli("after unmute")
        wait_for(lambda: sent() == ["send claude-haiku-5-5", "send after unmute"], "the send after unmute")
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
@pytest.mark.parametrize("path, mute_after_storage", [
    ("/send", False), ("/react", False), ("/image", False), ("/card", False),
    ("/image", True), ("/card", True),
])
def test_bridge_rejects_commands_muted_while_reading_body(tmp_path, path, mute_after_storage):
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    if mute_after_storage:
        (tmp_path / "app/bunfig.toml").write_text('preload = ["./mute-after-storage.ts"]\n')
        (tmp_path / "app/mute-after-storage.ts").write_text(f"""
import {{ mock }} from "bun:test";
const real = {{ ...await import("node:fs") }};
const state = {json.dumps(str(state))};
let imageFd;
let didMute = false;
const mute = () => {{
  if (!didMute) real.writeFileSync(`${{state}}/muted`, "");
  didMute = true;
}};
mock.module("node:fs", () => ({{
  ...real,
  openSync(path, ...args) {{
    const fd = real.openSync(path, ...args);
    if (String(path).startsWith(`${{state}}/outgoing/`)) imageFd = fd;
    return fd;
  }},
  fsyncSync(fd) {{
    real.fsyncSync(fd);
    if (fd === imageFd) mute();
  }},
  renameSync(from, to) {{
    real.renameSync(from, to);
    if (String(to).startsWith(`${{state}}/cards/`)) mute();
  }},
}}));
""")
    bridge = start(1)
    connection = None
    try:
        inbound("m1", text="hello")
        port = int(re.search(r"listening on 127.0.0.1:(\d+)", text(tmp_path / "out"))[1])
        connection = HTTPConnection("127.0.0.1", port, timeout=10 * TIMEOUT_SCALE)
        body = b"hello"
        content_type = "text/plain"
        if path == "/card":
            body = json.dumps({"kind": "choice", "key": "mute", "title": "Pick", "options": ["a", "b"]}).encode()
        elif path == "/image":
            content_type = "multipart/form-data; boundary=mute-test"
            body = (b'--mute-test\r\nContent-Disposition: form-data; name="image"; filename="a.png"\r\n'
                    b"Content-Type: image/png\r\n\r\n" + png(2, 2) + b"\r\n--mute-test--\r\n")
        before = text(state / "routing.jsonl").count('"deskCancelled":true')
        connection.putrequest("POST", path)
        connection.putheader("X-Firstmate", "1")
        connection.putheader("Content-Type", content_type)
        connection.putheader("Content-Length", str(len(body)))
        connection.endheaders(body[:1])
        wait_for(lambda: text(state / "routing.jsonl").count('"deskCancelled":true') > before,
                 "the command waiting for its body")
        if not mute_after_storage:
            (state / "muted").touch()
        connection.send(body[1:])
        response = connection.getresponse()
        assert response.status == 503
        assert response.read() == b"nothing queued: muted\n"
        assert list((state / "outbox").glob("*.json")) == []
        assert text(fake / "sent") == ""
        assert list((state / "outgoing").iterdir()) == []
        assert list((state / "cards").iterdir()) == []
        (state / "muted").unlink()
        connection.request("POST", path, body=body, headers={
            "X-Firstmate": "1", "Content-Type": content_type,
        })
        accepted = connection.getresponse()
        assert accepted.status == 200
        assert accepted.read().startswith(b"queued ")
        wait_for(lambda: len(text(fake / "sent").splitlines()) == 1, "the command after unmuting")
        wait_for(lambda: not list((state / "outbox").glob("*.json")), "the sent item removed")
        assert list((state / "outgoing").iterdir()) == []
        assert len(list((state / "cards").glob("*.json"))) == (1 if path == "/card" else 0)
    finally:
        if connection:
            connection.close()
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
@pytest.mark.parametrize("args", [("--typing",), ("--react", "👍")])
def test_bridge_rejects_actions_without_an_owner_message(tmp_path, args):
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    bridge = start(1)
    try:
        assert "no text from the owner yet" in cli(*args, fails=True)
        assert list((state / "outbox").glob("*.json")) == []
        assert text(fake / "typing-events") == ""
        assert text(fake / "sent") == ""
        inbound("m1", text="hello")
        assert cli(*args).startswith("typing" if args[0] == "--typing" else "queued tapback")
        if args[0] == "--typing":
            wait_for(lambda: any(json.loads(line)["on"] for line in text(fake / "typing-events").splitlines()),
                     "typing in the owner's chat")
        else:
            wait_for(lambda: "react m1 👍" in text(fake / "sent"), "the targeted reaction")
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_bridge_files_his_edits_as_new_notes(tmp_path):
    """An edit of his text wakes Firstmate with a new note that carries the old text; other edits file nothing."""
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)

    def edit(seq, mid, new, **fields):
        event = {"type": "message.edited", "sequence": seq, "messageGuid": mid, "content": {"text": new},
                 "chatGuid": "any;-;+10000000000", "isFromMe": False, **fields}
        publish_json(fake / "edits" / f"{seq:03}.json", event)

    bridge = start(1)
    try:
        inbound("m1", text="adding a memory")
        edit(1, "m1", "adding a member")
        edit(2, "m1", "member")  # a second edit is compared with the first
        edit(3, "m1", "hijack", chatGuid="any;-;+19999999999")  # someone else's conversation
        edit(4, "m1", "mine", isFromMe=True)  # the line's own edit
        edit(5, "m9", "late")  # a text the bridge never saw
        wait_for(lambda: "photon-m9-edit-5 " in text(notes), "the note for the last edit")
    finally:
        bridge.terminate()
        bridge.wait(10)
    head = "[iMessage from the owner; answer with fm-imessage]"
    assert [line for line in text(notes).splitlines() if "[edited]" in line] == [
        f"note --request-id photon-m1-edit-1 -- {head} [edited] adding a member (was: adding a memory)",
        f"note --request-id photon-m1-edit-2 -- {head} [edited] member (was: adding a member)",
        f"note --request-id photon-m9-edit-5 -- {head} [edited] late (was: not known: the bridge did not see the text before the edit)",
    ]


# A fake BlueBubbles relay for a whole-bridge test: it logs each send to FAKE_DIR/relay-sent (a text as
# "<chat> <text>", a tapback as "react <message> <name>") and serves the messages in FAKE_DIR/relay/<guid>.json. While
# FAKE_DIR/relay-mode holds "garbled", a send is taken but the answer is unreadable and the sent-texts query fails; while
# it holds "lost", the answer is unreadable and the send never arrived; while it holds "hold-query", a message query waits
# for FAKE_DIR/query-go. A message query returns the messages in FAKE_DIR/relay newer than its `after`.
FAKE_RELAY = """
import { appendFileSync, existsSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { Database } from "bun:sqlite";
const db = new Database(":memory:");
db.run("CREATE TABLE message (payload TEXT, chatGuid TEXT, associated_message_guid TEXT, dateCreated INTEGER)");
const dir = process.env.FAKE_DIR;
const mode = () => (existsSync(`${dir}/relay-mode`) ? readFileSync(`${dir}/relay-mode`, "utf8").trim() : "");
const history = () => {
  const outgoing = existsSync(`${dir}/relay-history`) ? readFileSync(`${dir}/relay-history`, "utf8").trim().split("\\n").map((l) => JSON.parse(l)) : [];
  const incoming = readdirSync(`${dir}/relay`).map((f) => JSON.parse(readFileSync(`${dir}/relay/${f}`, "utf8")));
  return [...incoming, ...outgoing];
};
const server = Bun.serve({ port: 0, async fetch(req) {
  const u = new URL(req.url), path = u.pathname.replace("/api/v1/", "");
  if (u.searchParams.get("password") !== "pw-test") return new Response("no", { status: 401 });
  if (path === "server/info") {
    while (mode() === "hold-health") {
      writeFileSync(`${dir}/health-waiting`, "");
      await Bun.sleep(20);
    }
    return Response.json({ data: { private_api: !existsSync(`${dir}/no-private-api`), helper_connected: true } });
  }
  if (/^chat\\/[^/]+\\/read$/.test(path)) appendFileSync(`${dir}/relay-read`, `${path}\\n`);
  if (path === "message/text") {
    const b = await req.json();
    appendFileSync(`${dir}/relay-payloads`, `${JSON.stringify(b)}\\n`);
    if (mode() === "send-busy") return new Response("busy", { status: 429 });
    if (mode() === "send-down") return new Response("unavailable", { status: 503 });
    if (mode() === "lost") return new Response("garbled");
    appendFileSync(`${dir}/relay-sent`, `${b.chatGuid} ${b.message}\\n`);
    const m = { guid: `srv-${b.tempGuid}`, text: b.message, isFromMe: true, dateCreated: Date.now(), chats: [{ guid: b.chatGuid }] };
    appendFileSync(`${dir}/relay-history`, `${JSON.stringify(m)}\\n`);
    return mode() === "garbled" ? new Response("garbled") : Response.json({ data: { guid: `srv-${b.tempGuid}` } });
  }
  if (path === "message/react") {
    const b = await req.json();
    if (mode() === "react-refused") return new Response("reaction refused", { status: 404 });
    appendFileSync(`${dir}/relay-sent`, `react ${b.selectedMessageGuid} ${b.reaction}\\n`);
    return mode() === "react-garbled" ? new Response("garbled") : Response.json({ data: {} });
  }
  if (/^chat\\/[^/]+\\/message$/.test(path)) {
    if (mode() === "garbled") return new Response("down", { status: 500 });
    if (u.searchParams.has("after")) {
      const chat = decodeURIComponent(path.split("/")[1]);
      return Response.json({ data: history().filter((m) => m.isFromMe && m.chats.some((c) => c.guid === chat)) });
    }
    if (mode() === "last-404") return new Response("chat not found", { status: 404 });
    const chat = decodeURIComponent(path.split("/")[1]);
    const recent = history().filter((m) => m.chats.some((c) => c.guid === chat)).sort((a, b) => b.dateCreated - a.dateCreated);
    return Response.json({ data: recent.slice(0, Number(u.searchParams.get("limit") || 50)) });
  }
  if (path === "message/query") {
    const b = await req.json();
    if (b.chatGuid) {
      if (mode() === "last-404") return new Response("chat not found", { status: 404 });
      db.run("DELETE FROM message");
      for (const m of history()) for (const chat of m.chats) {
        db.query("INSERT INTO message VALUES (?, ?, ?, ?)").run(JSON.stringify(m), chat.guid, m.associatedMessageGuid ?? null, m.dateCreated);
      }
      const where = (b.where ?? []).map((w) => `AND (${w.statement})`).join(" ");
      const rows = db.query(`SELECT payload FROM message WHERE chatGuid = ? ${where} ORDER BY dateCreated DESC LIMIT ?`).all(b.chatGuid, b.limit);
      return Response.json({ data: rows.map((r) => JSON.parse(r.payload)) });
    }
    while (mode() === "hold-query" && !existsSync(`${dir}/query-go`)) await Bun.sleep(20);
    const found = readdirSync(`${dir}/relay`).map((f) => JSON.parse(readFileSync(`${dir}/relay/${f}`, "utf8"))).filter((m) => m.dateCreated > b.after);
    return Response.json({ data: found });
  }
  const m = path.match(/^message\\/([^/]+)$/);
  if (m && existsSync(`${dir}/relay/${m[1]}.json`)) return Response.json({ data: JSON.parse(readFileSync(`${dir}/relay/${m[1]}.json`, "utf8")) });
  if (m) return new Response("message not found", { status: 404 });
  return Response.json({ data: null });
} });
writeFileSync(`${dir}/relay-port`, String(server.port));
"""


def read_text(path):
    return path.read_text() if path.exists() else ""


class FallbackRig:
    """The bridge on the photon and bluebubbles transports, over the fake spectrum-ts and a fake relay. It restarts."""

    def __init__(self, tmp_path, **env):
        require_bridge()
        self.app, self.fake, self.state, bin_dir = (tmp_path / d for d in ("app", "fake", "state", "bin"))
        shutil.copytree(ROOT / "apps/imessage", self.app, ignore=shutil.ignore_patterns("fm-*"))
        pkg = self.app / "node_modules/spectrum-ts"
        pkg.mkdir(parents=True)
        exports = {".": "./index.js", "./providers/imessage": "./index.js"}
        (pkg / "package.json").write_text(json.dumps({"name": "spectrum-ts", "type": "module", "exports": exports}))
        (pkg / "index.js").write_text(FAKE_UPSTREAM)
        for d in (self.fake / "inbound", self.fake / "messages", self.fake / "relay", bin_dir):
            d.mkdir(parents=True)
        (self.fake / "down").write_text("0")
        self.notes = tmp_path / "notes"
        for name, body in {
            "omp": (
                "cat >/dev/null\n"
                'if [ "$FM_DESK_SERVER_TOOLS" = 1 ]; then\n'
                """  echo '{"type":"desk_result","drafted":"SKIP","tools":{}}'\n"""
                "else echo SKIP; fi\n"
            ),
            "fm-inbox": f'if [ "$1" = receipts ]; then cat {self.fake}/receipts 2>/dev/null; else printf "%s\\n" "$*" >> {self.notes}; fi',
        }.items():
            (bin_dir / name).write_text(f"#!/bin/bash\n{body}\n")
            (bin_dir / name).chmod(0o755)
        ports = [free_port(), free_port()]
        self.hook_port = ports[1]
        self.env = {**bun_env(), "PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_DIR": str(self.fake)}
        self.relay = subprocess.Popen(["bun", "-e", FAKE_RELAY], env=self.env)
        wait_for(lambda: read_text(self.fake / "relay-port"), "the fake relay")
        self.env |= {
            "FM_HOME": str(tmp_path),
            "FM_INBOX_CMD": str(bin_dir / "fm-inbox"),
            "FM_IMESSAGE_OWNER": "+10000000000",
            "FM_IMESSAGE_PORT": str(ports[0]),
            "FM_IMESSAGE_RETRY_MS": "20",
            "FM_IMESSAGE_TRANSPORTS": "photon bluebubbles",
            "FM_BLUEBUBBLES_RELAYS": f"http://127.0.0.1:{read_text(self.fake / 'relay-port')},RELAY_PASSWORD",
            "FM_BLUEBUBBLES_WEBHOOK": f"127.0.0.1:{ports[1]}",
            "RELAY_PASSWORD": "pw-test",
            "PHOTON_PROJECT_ID": "fake",
            "PHOTON_PROJECT_SECRET": "fake",
            "STATE_DIRECTORY": str(self.state),
            **env,
        }
        self.out, self.err = tmp_path / "out", tmp_path / "err"
        self.starts = 0
        self.bridge = None

    def start(self):
        self.starts += 1
        with self.out.open("a") as o, self.err.open("a") as e:
            self.bridge = subprocess.Popen(["bun", "bridge.ts"], cwd=self.app, env=self.env, stdout=o, stderr=e)
        def up():
            assert self.bridge.poll() is None, f"bridge exited {self.bridge.returncode}: {read_text(self.err)[-1500:]}"
            return read_text(self.out).count("listening") == self.starts
        wait_for(up, "bridge start")

    def stop(self):
        if self.bridge:
            self.bridge.terminate()
            self.bridge.wait(10)
            self.bridge = None

    def close(self):
        self.stop()
        self.relay.terminate()
        self.relay.wait(10)

    def photon_down(self, down):
        # A flag file, not the failure counter: the bridge decrements that counter, and its write could overwrite this one.
        (self.fake / "outage").touch() if down else (self.fake / "outage").unlink(missing_ok=True)

    def relay_mode(self, mode):
        (self.fake / "relay-mode").write_text(mode)

    def cli(self, *args):
        result = subprocess.run([str(SEND), *args], capture_output=True, text=True, env=self.env, timeout=30)
        assert result.returncode == 0, result.stderr

    def photon_text(self, mid, text, at=None):
        # Without `at` the bridge stamps the text when it handles it, after the test saw the note: a later test clock
        # reading can then be older than that stamp. A test that orders texts by time gives `at`.
        record = {"id": mid, "space": "iMessage;-;+10000000000", "sender": "+10000000000", "text": text}
        if at is not None:
            record["at"] = at
        publish_json(self.fake / "inbound" / f"{mid}.json", record)
        wait_for(lambda: f"photon-{mid} " in read_text(self.notes), f"the Photon note {mid}")

    def relay_message(self, guid, text, at, **fields):
        message = {"guid": guid, "text": text, "isFromMe": False, "dateCreated": at, "attachments": [],
                   "handle": {"address": "+10000000000"}, "chats": [{"guid": "iMessage;-;+10000000000"}], **fields}
        (self.fake / "relay" / f"{guid}.json").write_text(json.dumps(message))

    def relay_text(self, guid, text, at, **fields):
        self.relay_message(guid, text, at, **fields)
        hook = json.dumps({"type": "new-message", "data": {"guid": guid}})
        subprocess.run(["curl", "-sS", "-d", hook, f"http://127.0.0.1:{self.hook_port}/bluebubbles"], check=True, capture_output=True)
        wait_for(lambda: f"bluebubbles-{guid} " in read_text(self.notes), f"the BlueBubbles note {guid}")

    def outbox(self):
        items = []
        for path in sorted((self.state / "outbox").glob("*.json")):
            try:
                text = path.read_text()
            except FileNotFoundError:
                # Delivery can remove a listed item before this read.
                continue
            items.append(json.loads(text))
        return items


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
@pytest.mark.parametrize("fallback", ["bluebubbles", "photon"])
def test_hanging_fallback_does_not_delay_bridge_readiness(tmp_path, fallback):
    rig = FallbackRig(tmp_path)
    (rig.fake / "edits").mkdir()
    with socket.socket() as hanging:
        hanging.bind(("127.0.0.1", 0))
        hanging.listen()
        url = f"http://127.0.0.1:{hanging.getsockname()[1]}"
        rig.env["FM_IMESSAGE_TRANSPORTS"] = (
            "photon bluebubbles" if fallback == "bluebubbles" else "bluebubbles photon"
        )
        if fallback == "bluebubbles":
            rig.env["FM_BLUEBUBBLES_RELAYS"] = f"{url},RELAY_PASSWORD"
        else:
            rig.env["FAKE_STARTUP_URL"] = url
        rig.state.mkdir()
        latest = rig.state / ("latest-bluebubbles" if fallback == "bluebubbles" else "latest")
        latest.write_text("iMessage;-;+10000000000\nsaved\n1\n")
        if fallback == "photon":
            card_port = free_port()
            rig.env |= {"FM_IMESSAGE_CARD_URL": f"http://127.0.0.1:{card_port}", "FM_IMESSAGE_CARD_PORT": str(card_port)}
            card = bun(f"""
import {{ Cards }} from {json.dumps(str(ROOT / "apps/imessage/cards.ts"))};
const cards = new Cards({json.dumps(str(rig.state / "cards"))});
console.log(JSON.stringify(cards.add({{ kind: "text", key: "startup", title: "Pending card", lines: ["Ready"], app: true }},
  {{ space: "iMessage;-;+10000000000", id: "saved" }})));
""")
            (rig.state / "outbox").mkdir()
            (rig.state / "outbox/1.json").write_text(json.dumps({**card["chat"], "card": card["token"]}))
        try:
            started = time.monotonic()
            with rig.out.open("a") as out, rig.err.open("a") as err:
                rig.bridge = subprocess.Popen(["bun", "bridge.ts"], cwd=rig.app, env=rig.env, stdout=out, stderr=err)
            wait_for(lambda: "listening" in read_text(rig.out), "listener before fallback timeout", timeout=1)
            connection = HTTPConnection("127.0.0.1", int(rig.env["FM_IMESSAGE_PORT"]), timeout=1)
            try:
                connection.request("GET", "/", headers={"X-Firstmate": "1"})
                assert connection.getresponse().status == 404
            finally:
                connection.close()
            assert time.monotonic() - started < 1
            if fallback == "bluebubbles":
                rig.photon_text("primary", "the primary works")
            else:
                rig.relay_text("primary", "the primary works", int(time.time() * 1000))
            wait_for(lambda: "no answer in" in read_text(rig.err)
                     or "photon did not start" in read_text(rig.err), "bounded fallback failure", timeout=6)
            if fallback == "photon":
                assert rig.outbox()[0]["card"] == card["token"]
                rig.stop()
                rig.env.pop("FAKE_STARTUP_URL")
                rig.starts = 1
                rig.start()
                wait_for(lambda: "send card " in read_text(rig.fake / "sent"), "the retained card after restart")
        finally:
            rig.close()


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
@pytest.mark.parametrize("startup_fails", [False, True])
def test_photon_startup_deadline_does_not_affect_later_requests(tmp_path, startup_fails):
    rig = FallbackRig(tmp_path, FM_IMESSAGE_TRANSPORTS="bluebubbles photon")
    try:
        (rig.fake / "edits").mkdir()
        if startup_fails:
            (rig.fake / "spectrum-down").touch()
        source = FAKE_UPSTREAM.replace("export const Spectrum =", "const connect =")
        source += """
export const Spectrum = async () => {
  const server = Bun.serve({ port: 0, async fetch() {
    await Bun.sleep(3500);
    return new Response("renewed");
  } });
  setTimeout(async () => {
    const url = `http://127.0.0.1:${server.port}`;
    try {
      const results = await Promise.all([
        fetch(url).then((r) => r.text()).catch((e) => e.name),
        fetch(new Request(url, { signal: AbortSignal.timeout(6000) })).then((r) => r.text()).catch((e) => e.name),
        fetch(url, { signal: AbortSignal.timeout(50) }).then((r) => r.text()).catch((e) => e.name),
      ]);
      writeFileSync(`${dir}/renewals`, JSON.stringify(results));
    } finally {
      server.stop(true);
    }
  }, 100);
  return connect();
};
"""
        (rig.app / "node_modules/spectrum-ts/index.js").write_text(source)
        rig.start()
        wait_for(lambda: (rig.fake / "renewals").exists(), "post-startup requests", timeout=10)
        assert json.loads((rig.fake / "renewals").read_text()) == ["renewed", "renewed", "TimeoutError"]
    finally:
        rig.close()


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_reply_does_not_count_a_bluebubbles_tapback_as_a_later_bubble(tmp_path):
    rig = FallbackRig(tmp_path)
    try:
        rig.start()
        rig.relay_text("g1", "the target", int(time.time() * 1000))
        rig.relay_message("tapback", "", int(time.time() * 1000) + 1000,
                          associatedMessageGuid="g1", isFromMe=True)
        rig.cli("--reply", "1", "adjacent despite the tapback")
        wait_for(lambda: read_text(rig.fake / "relay-payloads"), "the tapback-only answer")
        payload = json.loads(read_text(rig.fake / "relay-payloads").splitlines()[0])
        assert payload["message"] == "adjacent despite the tapback"
        assert payload["selectedMessageGuid"] == "g1" and payload["partIndex"] == 0
    finally:
        rig.close()


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
@pytest.mark.parametrize("later", [None, "owner", "service"])
def test_smart_reply_orders_history_across_lagging_relays(tmp_path, later):
    rig = FallbackRig(tmp_path)
    second = tmp_path / "second-relay"
    (second / "relay").mkdir(parents=True)
    relay = subprocess.Popen(["bun", "-e", FAKE_RELAY], env={**rig.env, "FAKE_DIR": str(second)})
    try:
        wait_for(lambda: read_text(second / "relay-port"), "the second fake relay")
        rig.env["FM_BLUEBUBBLES_RELAYS"] += (
            f" http://127.0.0.1:{read_text(second / 'relay-port')},RELAY_PASSWORD"
        )
        rig.start()
        rig.photon_text("p1", "the plain route", at=1)
        at = int(time.time() * 1000) - 60_000
        rig.relay_message("older", "older history", at - 1000)
        rig.relay_text("target", "the target", at)
        target = rig.fake / "relay/target.json"
        shutil.copy(target, second / "relay/target.json")
        if later is None:
            target.unlink()
        else:
            rig.relay_message("later", "a later bubble", at + 1000, isFromMe=later == "service")
            record = rig.fake / "relay/later.json"
            shutil.move(record, second / "relay/later.json")
            if later == "owner":
                hook = json.dumps({"type": "new-message", "data": {"guid": "later"}})
                subprocess.run(
                    ["curl", "-sS", "-d", hook, f"http://127.0.0.1:{rig.hook_port}/bluebubbles"],
                    check=True, capture_output=True,
                )
                wait_for(lambda: "bluebubbles-later " in read_text(rig.notes), "the later owner note")
        rig.relay_message("tapback", "", at + 2000, associatedMessageGuid="target", isFromMe=True)
        rig.relay_message("unrelated", "another chat", at + 3000,
                          chats=[{"guid": "iMessage;-;+19999999999"}])
        for guid in ("tapback", "unrelated"):
            shutil.copy(rig.fake / f"relay/{guid}.json", second / f"relay/{guid}.json")
        n = "2" if later == "owner" else "1"
        rig.cli("--reply", n, "--", "- the answer")
        wait_for(lambda: read_text(rig.fake / "relay-payloads"), "the multi-relay reply")
        payload = json.loads(read_text(rig.fake / "relay-payloads").splitlines()[0])
        assert payload["chatGuid"] == "iMessage;-;+10000000000"
        assert payload["message"] == "- the answer"
        assert payload["selectedMessageGuid"] == "target"
        rig.cli("--no-thread", "--reply", n, "--", "- forced plain")
        rig.cli("--reply", n, "--no-thread", "--", "- forced plain again")
        rig.cli("--", "- plain")
        wait_for(lambda: "- plain" in read_text(rig.fake / "relay-sent"), "the plain sends on the latest line")
        payloads = [json.loads(line) for line in read_text(rig.fake / "relay-payloads").splitlines()]
        assert [p["message"] for p in payloads] == ["- the answer", "- forced plain", "- forced plain again", "- plain"]
        assert all(p["chatGuid"] == "iMessage;-;+10000000000" for p in payloads)
        assert all("selectedMessageGuid" not in p for p in payloads[1:])
        assert not read_text(rig.fake / "sent")
    finally:
        rig.close()
        relay.terminate()
        relay.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
@pytest.mark.parametrize("private_api", [True, False])
def test_bridge_smart_reply_uses_inbound_bluebubbles_transport(tmp_path, private_api):
    rig = FallbackRig(tmp_path)
    if not private_api:
        (rig.fake / "no-private-api").touch()
    try:
        rig.start()
        rig.photon_text("p1", "earlier on Photon", at=1)
        # In the past, and a second apart: the relay stamps its own bubbles with the real clock, which is later.
        base = int(time.time() * 1000) - 60_000
        rig.relay_text("g1", "on BlueBubbles", base)
        rig.cli("--reply", "1", "adjacent")
        wait_for(lambda: "adjacent" in read_text(rig.fake / "relay-sent"), "the adjacent BlueBubbles answer")
        rig.cli("--reply", "1", "after our bubble")
        wait_for(lambda: "after our bubble" in read_text(rig.fake / "relay-sent"), "the separated BlueBubbles answer")
        rig.relay_text("g2", "another target", base + 1000)
        rig.relay_text("g3", "later owner bubble", base + 2000)
        rig.cli("--reply", "2", "after his bubble")
        wait_for(lambda: "after his bubble" in read_text(rig.fake / "relay-sent"), "the later-owner BlueBubbles answer")
        payloads = [json.loads(line) for line in read_text(rig.fake / "relay-payloads").splitlines()]
        assert [p["message"] for p in payloads] == ["adjacent", "after our bubble", "after his bubble"]
        assert all(p["chatGuid"] == "iMessage;-;+10000000000" for p in payloads)
        if private_api:
            assert [p["selectedMessageGuid"] for p in payloads] == ["g1", "g1", "g2"]
        else:
            assert all("selectedMessageGuid" not in p and "partIndex" not in p for p in payloads)
        assert not read_text(rig.fake / "sent")
    finally:
        rig.close()


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_bridge_falls_back_to_bluebubbles_and_back(tmp_path):
    """Photon down: queued bubbles go out on the BlueBubbles line. Photon back: Photon again. Both lines feed the inbox."""
    rig = FallbackRig(tmp_path)
    try:
        rig.start()
        rig.photon_text("m1", "you there")
        rig.photon_down(True)
        rig.cli("--reply", "1", "on the fallback")
        wait_for(lambda: read_text(rig.fake / "relay-sent"), "the fallback send")
        rig.photon_down(False)
        rig.cli("on photon again")
        wait_for(lambda: "send on photon again" in read_text(rig.fake / "sent"), "the Photon send")
        for _ in range(2):  # two relays, or one relay twice: one note
            rig.relay_text("g1", "from the icloud line", 1)
        wait_for(lambda: not list((rig.state / "outbox").glob("*.json")), "an empty outbox")
    finally:
        rig.close()
    assert read_text(rig.fake / "relay-sent").splitlines() == ["iMessage;-;+10000000000 on the fallback"]
    assert read_text(rig.fake / "sent").splitlines() == ["send on photon again"]
    assert read_text(rig.notes).count("bluebubbles-g1 ") == 1
    assert "photon could not send (" in read_text(rig.err) and "on the bluebubbles fallback" in read_text(rig.err)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_a_text_that_may_be_out_on_one_line_is_not_sent_on_another_after_a_restart(tmp_path):
    """Photon is down, the relay takes the text but its answer is lost, then Photon is back: the text is not sent twice."""
    rig = FallbackRig(tmp_path)
    try:
        rig.start()
        rig.photon_text("m1", "you there")
        rig.photon_down(True)
        rig.relay_mode("garbled")
        rig.cli("--reply", "1", "once only")
        wait_for(lambda: read_text(rig.fake / "relay-sent"), "the relay send")
        wait_for(lambda: rig.outbox() and rig.outbox()[0].get("maybe"), "the unsure state in the outbox item")
        item = rig.outbox()[0]
        assert item["maybe"] == {"bluebubbles": "iMessage;-;+10000000000"} and item["since"] > 0 and item["guid"]
        rig.stop()
        rig.photon_down(False)
        rig.relay_mode("")
        rig.start()
        wait_for(lambda: not list((rig.state / "outbox").glob("*.json")), "the outbox to empty")
    finally:
        rig.close()
    assert read_text(rig.fake / "relay-sent").splitlines() == ["iMessage;-;+10000000000 once only"]
    assert read_text(rig.fake / "sent") == ""


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_a_text_that_may_be_out_on_photon_waits_while_photon_does_not_start(tmp_path):
    """The restart after an unsure Photon send finds Photon down: the bubble is not sent on BlueBubbles, and Photon sends it once later."""
    rig = FallbackRig(tmp_path)
    (rig.state / "outbox").mkdir(parents=True)
    item = {"space": "iMessage;-;+10000000000", "id": "m1", "bubbles": ["pinned"], "guid": "g-1", "maybe": {"photon": "iMessage;-;+10000000000"}, "since": 1}
    (rig.state / "outbox/1.json").write_text(json.dumps(item))
    (rig.fake / "spectrum-down").touch()
    try:
        rig.start()
        wait_for(lambda: "outbox item 1 failed (try 2)" in read_text(rig.err), "a retry while Photon is not running")
        assert read_text(rig.fake / "relay-sent") == "" and rig.outbox()[0]["maybe"] == {"photon": "iMessage;-;+10000000000"}
        rig.stop()
        (rig.fake / "spectrum-down").unlink()
        rig.start()
        wait_for(lambda: not list((rig.state / "outbox").glob("*.json")), "the outbox to empty")
    finally:
        rig.close()
    assert read_text(rig.fake / "relay-sent") == ""
    assert read_text(rig.fake / "sent").splitlines() == ["send pinned"]

@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_a_text_the_check_proves_not_sent_goes_out_once_on_photon(tmp_path):
    """The relay's answer is lost and the text never arrived: the retry's check says so, and Photon then sends it once."""
    rig = FallbackRig(tmp_path)
    try:
        rig.start()
        rig.photon_text("m1", "you there")
        rig.photon_down(True)
        rig.relay_mode("lost")
        rig.cli("--reply", "1", "once only")
        wait_for(lambda: rig.outbox() and rig.outbox()[0].get("maybe"), "the unsure state in the outbox item")
        rig.photon_down(False)
        wait_for(lambda: not list((rig.state / "outbox").glob("*.json")), "the outbox to empty")
    finally:
        rig.close()
    assert read_text(rig.fake / "relay-sent") == ""
    assert read_text(rig.fake / "sent").splitlines() == ["reply m1 once only"]

@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_a_stuck_tapback_is_dropped_and_the_sends_behind_it_go_out(tmp_path):
    """A tapback on a down transport moves to the dead-letter folder after its maximum age; later sends use the fallback."""
    rig = FallbackRig(tmp_path, FM_IMESSAGE_REACT_MAX_MS="300")
    try:
        rig.start()
        rig.photon_text("m1", "you there")
        rig.photon_down(True)
        rig.cli("--react", "👍")
        rig.cli("--reply", "1", "behind the tapback")
        wait_for(lambda: "behind the tapback" in read_text(rig.fake / "relay-sent"), "the send behind the tapback")
        wait_for(lambda: not list((rig.state / "outbox").glob("*.json")), "an empty outbox")
    finally:
        rig.close()
    dead = [json.loads(p.read_text()) for p in (rig.state / "outbox-dead").glob("*.json")]
    assert [d["react"] for d in dead] == ["👍"]
    assert "react" not in read_text(rig.fake / "sent")
    assert len(re.findall(r"tapback 👍 older than", read_text(rig.err))) == 1


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_a_restart_targets_his_newest_text_on_any_transport(tmp_path):
    """The tapback after a restart goes to the newest text, on the BlueBubbles line; an untimed latest file counts as oldest."""
    rig = FallbackRig(tmp_path)
    try:
        rig.start()
        rig.photon_text("m1", "on photon")
        rig.relay_text("g1", "later, on the icloud line", int(time.time() * 1000) + 5000)
        wait_for(lambda: (rig.state / "latest-bluebubbles").exists(), "the BlueBubbles latest file")
        rig.stop()
        (rig.state / "latest").write_text("iMessage;-;+10000000000\nm1\n")
        rig.start()
        rig.cli("--react", "❤️")
        wait_for(lambda: "react g1 love" in read_text(rig.fake / "relay-sent"), "the tapback on the newest text")
        rig.stop()
        (rig.state / "latest-bluebubbles").unlink()  # only the untimed file is left: it is used
        rig.start()
        rig.cli("--react", "👍")
        wait_for(lambda: "react m1 👍" in read_text(rig.fake / "sent"), "the tapback on the only text")
    finally:
        rig.close()
    assert "react m1 ❤️" not in read_text(rig.fake / "sent")


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_a_replayed_older_text_never_becomes_his_latest(tmp_path):
    """A BlueBubbles text whose webhook was lost is filed by the catch-up after a newer Photon text; the tapback still goes to Photon."""
    rig = FallbackRig(tmp_path)
    rig.relay_message("g1", "lost webhook, sent earlier", int(time.time() * 1000) - 5 * 60_000)
    rig.relay_mode("hold-query")
    try:
        rig.start()
        rig.photon_text("m1", "newer, on photon")
        (rig.fake / "query-go").touch()
        wait_for(lambda: "bluebubbles-g1 " in read_text(rig.notes), "the replayed BlueBubbles note")
        rig.cli("--react", "👍")
        wait_for(lambda: "react m1 👍" in read_text(rig.fake / "sent"), "the tapback on the Photon text")
    finally:
        rig.close()
    assert "react" not in read_text(rig.fake / "relay-sent")
    assert not (rig.state / "latest-bluebubbles").exists()
    assert read_text(rig.notes).count("bluebubbles-g1 ") == 1


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
@pytest.mark.parametrize("restart", [False, True])
def test_proactive_send_uses_the_latest_inbound_chat_and_transport(tmp_path, restart):
    rig = FallbackRig(tmp_path)
    try:
        rig.start()
        rig.photon_text("p1", "old chat")
        rig.relay_text("g1", "new chat", int(time.time() * 1000) + 1000,
                       chats=[{"guid": "iMessage;-;new-handle"}])
        wait_for(lambda: (rig.state / "latest-bluebubbles").exists(), "the latest chat")
        if restart:
            rig.stop()
            rig.start()
        rig.cli("daily schedule")
        wait_for(lambda: "iMessage;-;new-handle daily schedule" in read_text(rig.fake / "relay-sent"),
                 "the sent schedule")
        assert read_text(rig.fake / "relay-sent").splitlines() == ["iMessage;-;new-handle daily schedule"]
        assert not read_text(rig.fake / "sent")
    finally:
        rig.close()


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_proactive_send_does_not_leave_the_latest_transport_during_an_outage(tmp_path):
    rig = FallbackRig(tmp_path)
    try:
        rig.start()
        rig.photon_text("p1", "old chat")
        rig.relay_text("g1", "new chat", int(time.time() * 1000) + 1000,
                       chats=[{"guid": "iMessage;-;new-handle"}])
        wait_for(lambda: (rig.state / "latest-bluebubbles").exists(), "the latest chat")
        rig.relay_mode("send-down")
        rig.cli("daily schedule")
        wait_for(lambda: "outbox item 1 failed" in read_text(rig.err), "the queued retry")
        assert rig.outbox() and not read_text(rig.fake / "sent")
        rig.relay_mode("")
        wait_for(lambda: "iMessage;-;new-handle daily schedule" in read_text(rig.fake / "relay-sent"),
                 "the recovered schedule")
        assert read_text(rig.fake / "relay-sent").splitlines() == ["iMessage;-;new-handle daily schedule"]
    finally:
        rig.close()


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_proactive_send_uses_a_changed_photon_chat(tmp_path):
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    bridge = start(1)
    try:
        inbound("m1", text="old handle")
        inbound("m2", space="iMessage;-;new-handle", text="new handle")
        cli("daily schedule")
        wait_for(lambda: "iMessage;-;new-handle" in text(fake / "send-targets"), "the sent schedule")
        assert text(fake / "send-targets").splitlines() == ["iMessage;-;new-handle"]
        assert text(fake / "sent").splitlines() == ["send daily schedule"]
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
@pytest.mark.parametrize("legacy", [False, True])
def test_newest_direct_destination_survives_a_transport_startup_failure(tmp_path, legacy):
    rig = FallbackRig(tmp_path)
    try:
        rig.start()
        rig.relay_text("g1", "older direct chat", int(time.time() * 1000) - 1000)
        wait_for(lambda: (rig.state / "latest-bluebubbles-direct").exists(), "the older direct destination")
        rig.photon_text("p1", "newer direct chat")
        wait_for(lambda: (rig.state / "latest-direct").exists(), "the newer direct destination")
        rig.stop()
        if legacy:
            (rig.state / "latest-direct").unlink()
            (rig.state / "latest-bluebubbles-direct").unlink()
        (rig.fake / "spectrum-down").touch()
        rig.start()
        rig.cli("daily schedule")
        wait_for(lambda: "outbox item 1 failed (try 2)" in read_text(rig.err), "the unavailable destination retry")
        assert rig.outbox()[0]["space"] == "iMessage;-;+10000000000"
        assert rig.outbox()[0].get("line", "photon") == "photon"
        assert not read_text(rig.fake / "relay-sent")
        rig.stop()
        (rig.fake / "spectrum-down").unlink()
        rig.start()
        wait_for(lambda: "send daily schedule" in read_text(rig.fake / "sent"), "the recovered proactive send")
        assert read_text(rig.fake / "sent").splitlines() == ["send daily schedule"]
        assert not read_text(rig.fake / "relay-sent")
    finally:
        rig.close()


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
@pytest.mark.parametrize("transport", ["photon", "bluebubbles"])
@pytest.mark.parametrize("restart", [False, True])
def test_owner_group_text_preserves_the_direct_proactive_destination(tmp_path, transport, restart):
    rig = FallbackRig(tmp_path)
    group = "iMessage;+;group-test"
    try:
        rig.start()
        rig.relay_text("d1", "direct chat", int(time.time() * 1000))
        wait_for(lambda: (rig.state / "latest-bluebubbles-direct").exists(), "the direct destination")
        if transport == "bluebubbles":
            rig.relay_text("g1", "group chat", int(time.time() * 1000) + 1000,
                           chats=[{"guid": group}])
        else:
            record = {"id": "g1", "space": group, "sender": "+10000000000", "text": "group chat",
                      "at": int(time.time() * 1000) + 1000}
            publish_json(rig.fake / "inbound/g1.json", record)
            wait_for(lambda: "photon-g1 " in read_text(rig.notes), "the group note")
        latest = rig.state / ("latest" if transport == "photon" else "latest-bluebubbles")
        wait_for(lambda: group in read_text(latest), "the explicit group target")
        rig.cli("--reply", "1", "explicit group answer")
        # A Photon thread reply goes through the group message itself, so the fake logs it in "sent", not "send-targets".
        sent = rig.fake / ("sent" if transport == "photon" else "relay-sent")
        wait_for(lambda: "explicit group answer" in read_text(sent), "the explicit group reply")
        wait_for(lambda: not list((rig.state / "outbox").glob("*.json")), "the completed group reply")
        if transport == "bluebubbles":
            assert read_text(rig.fake / "relay-sent").splitlines() == [f"{group} explicit group answer"]
        else:
            assert read_text(rig.fake / "sent").splitlines() == ["reply g1 explicit group answer"]
            assert not read_text(rig.fake / "send-targets")
        if restart:
            rig.stop()
            rig.start()
        rig.cli("daily schedule")
        wait_for(lambda: "iMessage;-;+10000000000 daily schedule" in read_text(rig.fake / "relay-sent"),
                 "the direct proactive send")
        assert read_text(rig.fake / "relay-sent").splitlines()[-1] == "iMessage;-;+10000000000 daily schedule"
        assert "daily schedule" not in read_text(rig.fake / "sent")
    finally:
        rig.close()


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_inbox_failure_retains_the_request_without_the_raw_photon_client(tmp_path):
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    (fake / "raw-missing").touch()
    (fake / "inbox-fail").touch()
    bridge = start(1)
    try:
        inbound("m1", text="the refused note")
        (fake / "inbox-fail").unlink()
        inbound("m2", text="the accepted note")
        cli("later response")
        wait_for(lambda: "send later response" in text(fake / "sent"), "the public SDK sends")
        assert text(fake / "sent").splitlines() == ["send later response"]
        events = [json.loads(line) for line in (state / "routing.jsonl").read_text().splitlines()]
        assert any(e.get("ids") == ["photon-m1"] and e.get("route") == "done" for e in events)
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_saved_group_chat_cannot_become_a_proactive_destination(tmp_path):
    rig = FallbackRig(tmp_path)
    rig.state.mkdir()
    (rig.state / "latest").write_text("iMessage;+;group-test\ng1\n1000\n")
    try:
        rig.start()
        result = subprocess.run([str(SEND), "daily schedule"], capture_output=True, text=True,
                                env=rig.env, timeout=30)
        assert result.returncode != 0
        assert not rig.outbox()
        assert not read_text(rig.fake / "sent")
        assert not read_text(rig.fake / "relay-sent")
    finally:
        rig.close()


IMAGE = json.dumps(str(ROOT / "apps/imessage/image.ts"))


@pytest.mark.skipif(not shutil.which("bun"), reason="needs bun")
def test_photo_is_checked_by_content_and_downscaled_only_when_large(tmp_path):
    (tmp_path / "big.png").write_bytes(png(4000, 1500))
    (tmp_path / "small.png").write_bytes(png(800, 600))
    (tmp_path / "words.png").write_text("not an image at all")
    (tmp_path / "pixel.gif").write_bytes(
        b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,"
        b"\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
    )
    result = bun(f"""
import {{ prepareImage }} from {IMAGE};
const read = (n) => Bun.file(`{tmp_path}/${{n}}`).bytes();
const big = await read("big.png");
const small = await read("small.png");
const cases = {{
  big: [big, "my shot.PNG"],
  small: [small, "small.png"],
  jpegNamedPng: [await new Bun.Image(big).jpeg().bytes(), "a.png"],
  webpNamedJpg: [await new Bun.Image(small).webp().bytes(), "b.jpg"],
  words: [await read("words.png"), "words.png"],
  gif: [await read("pixel.gif"), "pixel.png"],
  huge: [new Uint8Array(26 * 1024 * 1024), "huge.png"],
}};
const out = {{}};
for (const [key, [bytes, name]] of Object.entries(cases)) {{
  try {{
    const p = await prepareImage(bytes, name);
    const {{ width, height, format }} = await new Bun.Image(p.bytes).metadata();
    out[key] = {{ name: p.name, mimeType: p.mimeType, resized: p.resized, width, height, format, same: p.bytes === bytes }};
  }} catch (e) {{
    out[key] = {{ error: e.constructor.name + ": " + e.message }};
  }}
}}
console.log(JSON.stringify(out));
""")
    assert result["big"] == {"name": "my_shot.png", "mimeType": "image/png", "resized": True,
                             "width": 2048, "height": 768, "format": "png", "same": False}
    assert result["small"] == {"name": "small.png", "mimeType": "image/png", "resized": False,
                               "width": 800, "height": 600, "format": "png", "same": True}
    assert result["jpegNamedPng"] == {"name": "a.jpg", "mimeType": "image/jpeg", "resized": True,
                                      "width": 2048, "height": 768, "format": "jpeg", "same": False}
    assert result["webpNamedJpg"] == {"name": "b.webp", "mimeType": "image/webp", "resized": False,
                                      "width": 800, "height": 600, "format": "webp", "same": True}
    for key in ("words", "gif"):
        assert result[key]["error"].startswith("ImageError: ") and "not a png, jpg or webp image" in result[key]["error"]
    assert result["huge"]["error"] == "ImageError: image is 26.0 MB; the limit is 25.0 MB"


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_bridge_sends_a_photo_then_its_caption_through_an_outage_and_a_restart(tmp_path):
    """The photo is downscaled, queued like text, survives the outage and a restart, goes out before its caption,
    is remembered as "[image: name]", and its staged file is deleted once the item is sent."""
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    shot = tmp_path / "shot.png"
    shot.write_bytes(png(4000, 1500))
    (tmp_path / "words.png").write_text("not an image at all")
    bridge = start(1)
    try:
        inbound("m1", text="send me a photo")
        assert "not a png, jpg or webp image" in cli("--image", str(tmp_path / "words.png"), fails=True)
        assert not list((state / "outgoing").iterdir())
        (fake / "down").write_text("1000000")
        assert cli("--image", str(shot), "here it is").startswith("queued image shot.png (downscaled) and 1 bubble(s)")
        wait_for(lambda: "outbox item 1 failed (try 2)" in text(err), "an outbox retry")
        bridge.terminate()
        bridge.wait(10)
        assert len(list((state / "outbox").glob("*.json"))) == 1 and len(list((state / "outgoing").iterdir())) == 1
        (fake / "down").write_text("2")
        bridge = start(2)
        wait_for(lambda: len(text(fake / "sent").splitlines()) == 2 and not list((state / "outbox").glob("*.json")),
                 "the photo and its caption, delivered and dequeued")
    finally:
        bridge.terminate()
        bridge.wait(10)
    assert text(fake / "sent").splitlines() == ["send [image shot.png image/png 2048x768]", "send here it is"]
    assert not list((state / "outgoing").iterdir())
    records = [json.loads(line) for f in (state / "memory/main").glob("*.jsonl") for line in f.read_text().splitlines()]
    assert "[image: shot.png]\n\nhere it is" in [r["text"] for r in records]
    receipts = [json.loads(line) for line in text(state / "outbox-receipts.jsonl").splitlines()]
    assert len(receipts) == 1
    assert receipts[0]["image"] == "shot.png"
    assert receipts[0]["outcome"] == "delivered"
    assert receipts[0]["destination"] == "iMessage;-;+10000000000"
    assert receipts[0]["hash"] == hashlib.sha256(b"here it is").hexdigest()


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_bridge_writes_delivery_receipts_for_a_bare_photo_and_a_dead_lettered_text(tmp_path):
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    shot = tmp_path / "bare.png"
    shot.write_bytes(png(12, 8))
    bridge = start(1)
    try:
        inbound("m1", text="send a photo")
        assert cli("--image", str(shot)).startswith("queued image bare.png")
        wait_for(lambda: text(fake / "sent").splitlines() == ["send [image bare.png image/png 12x8]"]
                 and not list((state / "outbox").glob("*.json"))
                 and len(text(state / "outbox-receipts.jsonl").splitlines()) == 1, "the bare photo delivery receipt")
        assert not (state / "sent.jsonl").exists()
        photo = json.loads(text(state / "outbox-receipts.jsonl").splitlines()[0])
        assert photo["image"] == "bare.png" and photo["outcome"] == "delivered"
        assert photo["destination"] == "iMessage;-;+10000000000"
        assert photo["hash"] == hashlib.sha256(b"").hexdigest()
        assert photo["id"] and isinstance(photo["at"], int)
        (fake / "send-refused").touch()
        assert cli("a dead letter").startswith("queued")
        wait_for(lambda: list((state / "outbox-dead").glob("*.json"))
                 and len(text(state / "outbox-receipts.jsonl").splitlines()) == 2, "the failed-dead receipt")
        dead = json.loads(text(state / "outbox-receipts.jsonl").splitlines()[1])
        assert dead["outcome"] == "failed-dead" and "image" not in dead
        assert dead["destination"] == "iMessage;-;+10000000000"
        assert dead["hash"] == hashlib.sha256(b"a dead letter").hexdigest()
        assert dead["id"] and isinstance(dead["at"], int)
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_keyed_dedupe_in_sent_log_writes_one_delivery_receipt(tmp_path):
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    bridge = start(1)
    try:
        inbound("m1", text="hello")
        assert cli("--key", "topic", "Keyed update.").startswith("queued")
        wait_for(lambda: text(fake / "sent").splitlines() == ["send Keyed update."]
                 and not list((state / "outbox").glob("*.json"))
                 and len(text(state / "outbox-receipts.jsonl").splitlines()) == 1, "the keyed delivery receipt")
        assert cli("--key", "topic", "Keyed update.").startswith("skipped:")
        rows = [json.loads(line) for line in text(state / "sent.jsonl").splitlines()]
        assert len(rows) == 1 and rows[0]["key"] == "topic"
        receipts = [json.loads(line) for line in text(state / "outbox-receipts.jsonl").splitlines()]
        assert len(receipts) == 1 and receipts[0]["outcome"] == "delivered"
        assert receipts[0]["hash"] == rows[0]["hash"]
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.parametrize("arg", ["-", "card.json", '{"kind": "choice"}'])
def test_card_command_posts_json_text_stdin_or_a_file(tmp_path, arg):
    (tmp_path / "card.json").write_text("{}")
    result, calls = send(tmp_path, "--card", str(tmp_path / arg) if arg == "card.json" else arg)
    assert result.returncode == 0
    assert len(calls) == 1 and calls[0].endswith("--data-binary @- http://127.0.0.1:8765/card")


def http(url, method="GET", body=None):
    """One request without following redirects: (status, headers, body)."""
    u = url.split("/", 3)
    conn = HTTPConnection(u[2], timeout=10 * TIMEOUT_SCALE)
    headers = {"Content-Type": "application/x-www-form-urlencoded"} if body is not None else {}
    conn.request(method, "/" + u[3] if len(u) > 3 else "/", body=body, headers=headers)
    r = conn.getresponse()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read().decode()


def card_bubbles(fake, text):
    """The card bubbles sent so far: link cards ("send <url>"), app cards and their edits."""
    return [line for line in text(fake / "sent").splitlines() if re.match(r"send (card |edit |http)", line)]


def card_url(bubble):
    return re.search(r"http://\S+/c/[A-Za-z0-9_-]{43}", bubble)[0]


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
@pytest.mark.parametrize("app", [False, True])
def test_card_pick_is_single_use_wakes_firstmate_and_updates_the_bubble(tmp_path, app):
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    bridge = start(1)
    try:
        inbound("m1", text="ask me")
        card = {"kind": "choice", "key": "layout", "title": "Board layout?", "options": ["Short list", "Cards", "Table"], **({} if app else {"app": False})}
        assert cli("--card", json.dumps(card)).startswith("queued card layout")
        wait_for(lambda: card_bubbles(fake, text), "the card bubble")
        url = card_url(card_bubbles(fake, text)[0])
        if app:
            assert card_bubbles(fake, text)[0] == f"send card {url} | Board layout? | Pick one of 3 | Board layout?"
        else:
            assert card_bubbles(fake, text)[0] == f"send {url}"
        token = url.rsplit("/", 1)[1]
        assert re.fullmatch(r"[A-Za-z0-9_-]{43}", token)
        status, headers, page = http(url)
        assert status == 200 and "Short list" in page and 'name="choice" value="2"' in page
        assert '<meta property="og:title" content="Board layout?">' in page and 'content="Pick one of 3"' in page
        assert headers["cache-control"] == "no-store" and headers["referrer-policy"] == "no-referrer"
        assert "default-src 'none'" in headers["content-security-policy"]
        assert http(url + "/pick", "POST", "choice=")[0] == 400
        status, headers, _ = http(url + "/pick", "POST", "choice=1")
        assert status == 303 and headers["location"] == f"/c/{token}"
        assert "[iMessage card pick] layout: B. Cards" in text(notes)
        status, _, page = http(url + "/pick", "POST", "choice=0")
        assert status == 409 and text(notes).count("[iMessage card pick]") == 1
        assert "Picked B" in http(url)[2]
        if app:
            wait_for(lambda: len(card_bubbles(fake, text)) == 2, "the bubble edit")
            assert card_bubbles(fake, text)[1] == f"send edit s1 card {url} | Board layout? | Picked B: Cards | Board layout?"
        else:
            time.sleep(0.5)
            assert len(card_bubbles(fake, text)) == 1
    finally:
        bridge.terminate()
        bridge.wait(10)
    assert token not in text(err) + text(tmp_path / "out") + text(notes)
    records = [json.loads(line) for f in (state / "memory/main").glob("*.jsonl") for line in f.read_text().splitlines()]
    assert "[iMessage card pick] layout: B. Cards" in [r["text"] for r in records]
    assert "[card layout: Board layout?]" in [r["text"] for r in records]
    assert not any(token in r["text"] for r in records)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_card_listener_serves_only_open_cards_by_their_token(tmp_path):
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    bars = tmp_path / "bars.json"
    bars.write_text(json.dumps({"kind": "bars", "key": "load", "title": "Load", "unit": "%",
                                "bars": [{"label": "cpu", "value": 40}, {"label": "ram", "value": 80}]}))
    bridge = start(1)
    try:
        inbound("m1", text="show me")
        assert "options must be a list of 2 to 6 items" in cli("--card", json.dumps(
            {"kind": "choice", "key": "x", "title": "t", "options": ["one"]}), fails=True)
        cli("--card", str(bars))
        cli("--card", json.dumps({"kind": "choice", "key": "old", "title": "Old", "options": ["a", "b"]}))
        wait_for(lambda: len(card_bubbles(fake, text)) == 2, "two card bubbles")
        bars_url, old_url = (card_url(b) for b in card_bubbles(fake, text))
        base = bars_url.rsplit("/c/", 1)[0]
        status, _, page = http(bars_url)
        assert status == 200 and "width:40.0%" in page and "width:80.0%" in page and "80 %" in page
        for path, method in [("/c/" + "A" * 43, "GET"), ("/c/abc", "GET"), ("/c/../outbox", "GET"), ("/send", "POST"), ("/", "GET"),
                             (bars_url.removeprefix(base) + "/pick", "GET"), (bars_url.removeprefix(base), "POST"),
                             (bars_url.removeprefix(base) + "/pick", "POST")]:
            assert http(base + path, method, "choice=0" if method == "POST" else None)[0] == 404, path
        # An expired card is gone for both the page and the pick.
        record = state / "cards" / (old_url.rsplit("/", 1)[1] + ".json")
        record.write_text(json.dumps({**json.loads(record.read_text()), "expires": int(time.time() * 1000) - 1}))
        assert http(old_url)[0] == 404 and http(old_url + "/pick", "POST", "choice=0")[0] == 404
        assert "card pick" not in text(notes)
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_web_chat_shows_the_thread_and_files_a_typed_text_as_a_marked_note(tmp_path, monkeypatch):
    port, tailnet = free_port(), "agent.example.ts.net"
    monkeypatch.setenv("FM_IMESSAGE_WEB_PORT", str(port))
    monkeypatch.setenv("FM_IMESSAGE_WEB_HOST", tailnet)
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    shot = tmp_path / "shot.png"
    shot.write_bytes(png(40, 30))

    def web(path, method="GET", body=None, host=tailnet, origin=f"https://{tailnet}"):
        conn = HTTPConnection("127.0.0.1", port, timeout=10 * TIMEOUT_SCALE)
        conn.request(method, path, body=body, headers={"Host": host, **({"Origin": origin} if origin else {})})
        response = conn.getresponse()
        return response.status, response.read()

    def thread():
        return json.loads(web("/messages")[1])["messages"]

    bridge = start(1)
    try:
        inbound("m1", text="[test] hello from the phone")
        cli("--image", str(shot), "[test] a photo for you")
        wait_for(lambda: len(thread()) == 2, "his text and the photo in the thread")
        # Nothing is filed without an allowed Host and the page's own Origin.
        assert web("/", host="evil.example")[0] == 403
        assert web("/send", "POST", "[test] forged", origin="https://evil.example")[0] == 403
        assert web("/send", "POST", "[test] forged", origin=None)[0] == 403
        assert web("/file/a/..%2Frouting.jsonl")[0] == 404
        assert web("/send", "POST", "[test] typed on the glasses")[0] == 200
        # The stub inbox logs every call, so a `status` poll can land after the note: the last note is not the last line.
        assert "[web chat] [test] typed on the glasses" in [line for line in text(notes).splitlines() if line != "status"][-1]
        assert "forged" not in text(notes)
        messages = thread()
        assert [(m["kind"], m["text"]) for m in messages] == [
            ("owner", "[test] hello from the phone"), ("supervisor", "[image: shot.png]\n\n[test] a photo for you"),
            ("owner", "[web chat] [test] typed on the glasses")]
        status, picture = web("/" + messages[1]["images"][0], host=f"127.0.0.1:{port}")
        assert status == 200 and picture == shot.read_bytes()
        assert web(f"/messages?after={messages[1]['i']}")[1].count(b'"kind"') == 1
        assert b"<title>Firstmate</title>" in web("/")[1]
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_web_chat_text_is_routed_and_retried_when_the_inbox_refuses_it(tmp_path, monkeypatch):
    port, tailnet = free_port(), "agent.example.ts.net"
    monkeypatch.setenv("FM_IMESSAGE_WEB_PORT", str(port))
    monkeypatch.setenv("FM_IMESSAGE_WEB_HOST", tailnet)
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    bridge = start(1)
    try:
        inbound("m1", text="[test] hello from the phone")
        (fake / "inbox-fail").touch()
        conn = HTTPConnection("127.0.0.1", port, timeout=10 * TIMEOUT_SCALE)
        conn.request("POST", "/send", body="[test] typed on the glasses", headers={"Host": tailnet, "Origin": f"https://{tailnet}"})
        assert conn.getresponse().status == 200
        routes = [json.loads(line) for line in text(state / "routing.jsonl").splitlines()]
        received = [e["received"] for e in routes if "received" in e and e["received"]["requestId"].startswith("web-")]
        assert len(received) == 1 and received[0]["text"] == "[web chat] [test] typed on the glasses" and received[0]["firstmate"]
        request_id = received[0]["requestId"]
        def attempts():
            return sum(request_id in line for line in text(notes).splitlines())

        wait_for(lambda: attempts() >= 2, "the bridge tried the refused note again")
        (fake / "inbox-fail").unlink()

        def done():
            lines = text(state / "routing.jsonl").splitlines()
            return any(e.get("route") == "done" and request_id in e.get("ids", []) for e in map(json.loads, lines))

        wait_for(done, "the accepted retry closing the route")
        settled = attempts()
        time.sleep(2.5)
        assert attempts() == settled
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_a_refused_card_files_a_note_and_the_texts_behind_it_go_on(tmp_path):
    fake, state, notes, err, start, inbound, cli, text = fake_bridge(tmp_path)
    (fake / "card-refused").touch()
    bridge = start(1)
    try:
        inbound("m1", text="try a card")
        cli("--card", json.dumps({"kind": "timeline", "key": "plan", "title": "Plan", "items": [{"when": "now", "text": "build"}], "app": True}))
        cli("after the card")
        wait_for(lambda: "send after the card" in text(fake / "sent"), "the text behind the refused card")
        assert "(card plan was not sent: Error: app cards are not on this plan)" in text(notes)
        assert len(list((state / "outbox-dead").glob("*.json"))) == 1
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
@pytest.mark.parametrize("setting", [None, "false"])
def test_location_stays_off_without_opt_in(tmp_path, monkeypatch, setting):
    monkeypatch.delenv("FM_IMESSAGE_LOCATION_FEATURES", raising=False)
    env = {"FM_IMESSAGE_TEST_HELD_CHECK_MS": "50", "FM_IMESSAGE_COMMUTE_POLL_MS": "50"}
    if setting is not None:
        env["FM_IMESSAGE_LOCATION_FEATURES"] = setting
    fake, state, notes, err, start, _, _, text = fake_bridge(tmp_path, env_overrides=env)
    state.mkdir(exist_ok=True)
    publish_json(state / "quiet-places.json", [{"name": "home", "lat": 1.5, "lon": 2.5, "radiusM": 100}])
    held = [{"id": "held", "at": 1, "text": "Held text", "place": "home"}]
    publish_json(state / "held.json", held)
    publish_json(fake / "location.json", fresh_location(1.5, 2.5))
    bridge = start(1)
    try:
        port = re.search(r"listening on 127\.0\.0\.1:(\d+)", text(tmp_path / "out")).group(1)
        publish_json(fake / "inbound" / "normal.json", {
            "id": "normal", "space": "iMessage;-;+10000000000",
            "sender": "+10000000000", "text": "Routine text",
        })
        got = subprocess.run(
            ["curl", "-s", "-o", "/dev/null", "-w", "%{http_code}", "-H", "X-Firstmate: 1",
             f"http://127.0.0.1:{port}/location"],
            capture_output=True, text=True, timeout=30, check=True,
        )
        assert got.stdout == "403"
        zone = subprocess.run(
            ["curl", "-s", "-H", "X-Firstmate: 1", f"http://127.0.0.1:{port}/location-zone"],
            capture_output=True, text=True, timeout=30, check=True,
        )
        assert json.loads(zone.stdout) == {"zone": "America/Los_Angeles"}
        wait_for(lambda: "photon-normal " in text(notes), "the ordinary text routed")
        assert json.loads(text(state / "held.json")) == held
        wait_for(lambda: "location features are off; held texts stay" in text(err), "the held warning")
        assert "Held text" not in text(fake / "sent")
        assert "location " not in text(fake / "calls")
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_bridge_serves_the_owners_location_from_the_line_client(tmp_path):
    """GET /location on the real bridge returns the line client's location; an inner `raw` shadowing the client made it 500."""
    fake, _, _, _, start, _, _, text = fake_bridge(
        tmp_path, env_overrides={"FM_IMESSAGE_LOCATION_FEATURES": "true"})
    bridge = start(1)
    try:
        port = re.search(r"listening on 127\.0\.0\.1:(\d+)", text(tmp_path / "out")).group(1)
        got = subprocess.run(["curl", "-s", "-w", "\n%{http_code}", "-H", "X-Firstmate: 1", f"http://127.0.0.1:{port}/location"],
                             capture_output=True, text=True, timeout=30)
        body, status = got.stdout.rsplit("\n", 1)
        assert status == "200"
        assert json.loads(body)["who"] == "+10000000000"
    finally:
        bridge.terminate()
        bridge.wait(10)
def fresh_location(latitude, longitude):
    return {"latitude": latitude, "longitude": longitude, "accuracy": 5.6,
            "locationTimestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())}


def add_quiet_place(fake, text, mid="place"):
    publish_json(fake / "inbound" / f"{mid}.json", {"id": mid, "space": "iMessage;-;+10000000000", "sender": "+10000000000", "text": "quiet place add class"})
    wait_for(lambda: "Quiet place “class” added" in text(fake / "sent"), "the add reply")


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_quiet_place_commands_add_list_remove(tmp_path):
    """Quiet-place commands are answered by the bridge and never wake the desk or Firstmate."""
    fake, state, notes, _, start, inbound, _, text = fake_bridge(
        tmp_path, env_overrides={"FM_IMESSAGE_LOCATION_FEATURES": "true"})
    (fake / "location.json").write_text(json.dumps(fresh_location(1.5, 2.5)))
    bridge = start(1)
    try:
        add_quiet_place(fake, text)
        publish_json(fake / "inbound" / "list.json", {"id": "list", "space": "iMessage;-;+10000000000", "sender": "+10000000000", "text": "quiet places"})
        wait_for(lambda: "class · 100 m" in text(fake / "sent"), "the list reply")
        publish_json(fake / "inbound" / "rm.json", {"id": "rm", "space": "iMessage;-;+10000000000", "sender": "+10000000000", "text": "quiet place remove class"})
        wait_for(lambda: "Quiet place “class” removed" in text(fake / "sent"), "the remove reply")
        publish_json(fake / "inbound" / "list2.json", {"id": "list2", "space": "iMessage;-;+10000000000", "sender": "+10000000000", "text": "quiet places"})
        wait_for(lambda: "No quiet places yet" in text(fake / "sent"), "the empty list reply")
        assert "photon-place " not in text(notes) and "photon-list " not in text(notes)
        # Nothing held, and outside any place: leaving sends no digest.
        (fake / "location.json").write_text(json.dumps(fresh_location(40.0, -74.0)))
        time.sleep(0.7)
        assert "While you were in" not in text(fake / "sent")
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_quiet_place_holds_non_urgent_and_lets_urgent_pass(tmp_path):
    """Inside a quiet place, a non-urgent text is held; an urgent one routes normally."""
    fake, state, notes, _, start, inbound, _, text = fake_bridge(
        tmp_path, env_overrides={"FM_IMESSAGE_LOCATION_FEATURES": "true"})
    (fake / "location.json").write_text(json.dumps(fresh_location(1.5, 2.5)))
    bridge = start(1)
    try:
        add_quiet_place(fake, text)
        publish_json(fake / "inbound" / "held.json", {"id": "held", "space": "iMessage;-;+10000000000", "sender": "+10000000000", "text": "can you send the notes"})
        wait_for(lambda: '"place":"class"' in text(state / "held.json"), "the held text")
        assert "photon-held " not in text(notes)
        publish_json(fake / "inbound" / "urgent.json", {"id": "urgent", "space": "iMessage;-;+10000000000", "sender": "+10000000000", "text": "urgent: the server is down"})
        wait_for(lambda: "photon-urgent " in text(notes), "the urgent text routed")
        assert '"place":"class"' in text(state / "held.json")  # urgent is not held
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_quiet_place_sends_one_digest_after_leaving(tmp_path):
    """After he leaves, one digest of the held texts goes out and the hold clears."""
    fake, state, notes, _, start, inbound, _, text = fake_bridge(
        tmp_path, env_overrides={"FM_IMESSAGE_LOCATION_FEATURES": "true", "FM_IMESSAGE_TEST_HELD_CHECK_MS": "200"})
    (fake / "location.json").write_text(json.dumps(fresh_location(1.5, 2.5)))
    bridge = start(1)
    try:
        add_quiet_place(fake, text)
        publish_json(fake / "inbound" / "held.json", {"id": "held", "space": "iMessage;-;+10000000000", "sender": "+10000000000", "text": "can you send the notes"})
        wait_for(lambda: '"place":"class"' in text(state / "held.json"), "the held text")
        (fake / "location.json").write_text(json.dumps(fresh_location(40.0, -74.0)))
        wait_for(lambda: "While you were in class, 1 text came in" in text(fake / "sent"), "the digest")
        assert "can you send the notes" in text(fake / "sent")
        wait_for(lambda: text(state / "held.json").strip() == "[]", "the hold clears")
        assert "photon-held " not in text(notes)
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("python3")), reason="needs bun and python3")
def test_schedule_collector_follows_bridge_zone_without_moving_jobs(tmp_path):
    """The schedules view shows the bridge's zone and the zone name; the job instants do not move."""
    fake, _, _, _, start, _, _, text = fake_bridge(
        tmp_path, env_overrides={"FM_IMESSAGE_COMMUTE_POLL_MS": "0",
                                 "FM_IMESSAGE_LOCATION_FEATURES": "true",
                                 "FM_IMESSAGE_TEST_ZONE_HYSTERESIS_MS": "0"})
    # zone.test.ts checks the real lookup where tz-lookup is installed; this stub lets the collector test travel.
    lookup = tmp_path / "app/node_modules/tz-lookup"
    lookup.mkdir()
    (lookup / "package.json").write_text(json.dumps({"name": "tz-lookup", "type": "module", "main": "index.js"}))
    (lookup / "index.js").write_text('export default (lat, lon) => lon > 130 ? "Asia/Tokyo" : "America/New_York";\n')
    systemctl = tmp_path / "bin" / "systemctl"
    systemctl.write_text(
        "#!/bin/sh\n"
        "case \"$1\" in\n"
        "  --user) echo '[]';;\n"
        "  list-timers) echo '[{\"unit\":\"test.timer\"}]';;\n"
        "  show) case \"$*\" in\n"
        "    *test.service*) printf '%s\\n' Id=test.service ActiveState=active "
        "'ExecMainStartTimestamp=Fri 2026-01-15 17:05:00 UTC' "
        "'ExecMainExitTimestamp=Fri 2026-01-15 17:35:00 UTC';;\n"
        "    *) printf '%s\\n' Id=test.timer Unit=test.service ActiveState=active "
        "'NextElapseUSecRealtime=2026-01-15 17:05:00 UTC' "
        "'LastTriggerUSec=Wed 2026-01-14 17:05:00 UTC';;\n"
        "  esac;;\n"
        "  *) exit 1;;\n"
        "esac\n"
    )
    systemctl.chmod(0o755)
    bridge = start(1)
    try:
        port = re.search(r"listening on 127\.0\.0\.1:(\d+)", text(tmp_path / "out"))[1]
        env = {**os.environ, "PATH": str(systemctl.parent), "HOME": str(tmp_path),
               "FM_HOME": str(tmp_path), "FM_IMESSAGE_PORT": port,
               "FM_IMESSAGE_HOME_TZ": "America/Los_Angeles"}
        collector = ROOT / "blueprint/maintenance/crewship-schedules.py"

        def schedule(location):
            publish_json(fake / "location.json", location)
            output = subprocess.run([shutil.which("python3"), str(collector)], input="",
                                    env=env, capture_output=True, text=True, timeout=10, check=True)
            return next(row for row in json.loads(output.stdout)["rows"] if row["name"] == "test")

        # The first read in a new zone keeps the home zone; the second read shows it.
        assert schedule(fresh_location(35.7, 139.7))["display"]["next"] == "01-15 09:05 PST"
        travel = schedule(fresh_location(35.7, 139.7))
        assert travel["display"]["next"] == "01-16 02:05 JST"
        assert travel["display"]["last"] == "01-15 02:05 JST"
        assert "Next: 2026-01-16 02:05:00 JST | Last trigger: 2026-01-15 02:05:00 JST" in travel["summary"]
        assert "Started: 2026-01-16 02:05:00 JST | Exited: 2026-01-16 02:35:00 JST" in travel["summary"]
        # A stale fix reads as unknown, and the way back also needs two reads.
        stale = {"locationTimestamp": "2020-01-01T00:00:00.000Z", "latitude": 35.7, "longitude": 139.7}
        assert schedule(stale)["display"]["next"] == "01-16 02:05 JST"
        home = schedule(stale)
        assert home["display"]["next"] == "01-15 09:05 PST"
        assert home["display"]["last"] == "01-14 09:05 PST"
        assert "Started: 2026-01-15 09:05:00 PST | Exited: 2026-01-15 09:35:00 PST" in home["summary"]
        assert travel["next"] == home["next"] == "2026-01-15 17:05:00 UTC"
        assert travel["schedule"] == home["schedule"]
    finally:
        bridge.terminate()
        bridge.wait(10)


def add_home_place(fake, text):
    publish_json(fake / "inbound" / "home.json", {"id": "home", "space": "iMessage;-;+10000000000", "sender": "+10000000000", "text": "quiet place add home"})
    wait_for(lambda: "Quiet place “home” added" in text(fake / "sent"), "the home add reply")


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_mac_tasks_send_once_per_arrival_and_do_not_send_when_empty(tmp_path):
    fake, state, _, _, start, _, _, text = fake_bridge(
        tmp_path, env_overrides={"FM_IMESSAGE_LOCATION_FEATURES": "true", "FM_IMESSAGE_COMMUTE_POLL_MS": "100"})
    unavailable = fake / "send-unavailable"

    def fix(latitude):
        publish_json(fake / "location.json", fresh_location(latitude, 2.5))

    def command(mid, message, reply):
        publish_json(fake / "inbound" / f"{mid}.json", {
            "id": mid, "space": "iMessage;-;+10000000000", "sender": "+10000000000", "text": message,
        })
        wait_for(lambda: reply in text(fake / "sent"), reply)

    def at_home(expected):
        wait_for(lambda: json.loads(text(state / "mac-tasks.json") or "{}").get("atHome") is expected,
                 f"the bridge records atHome={expected}")

    def reminders():
        return text(fake / "sent").count("You are home. Mac-only tasks:")

    fix(1.5)
    bridge = start(1, timeout=2)
    try:
        add_home_place(fake, text)
        command("mac-add", "mac task add Sign the form", "Mac-only task 1 added")
        publish_json(fake / "inbound" / "group-list.json", {
            "id": "group-list", "space": "iMessage;+;group", "sender": "+10000000000", "text": "mac tasks",
        })
        wait_for(lambda: "group-list\n" in text(fake / "read"), "group command read")
        assert "1. Sign the form" not in text(fake / "sent")
        at_home(True)
        assert reminders() == 0
        fix(1.51)
        at_home(False)
        fix(1.5009)
        calls = text(fake / "calls").count("location ")
        wait_for(lambda: text(fake / "calls").count("location ") >= calls + 2,
                 "the uncertain boundary readings", timeout=2)
        assert json.loads(text(state / "mac-tasks.json"))["atHome"] is False
        assert reminders() == 0
        unavailable.touch()
        fix(1.5)
        at_home(True)
        assert reminders() == 0
    finally:
        bridge.terminate()
        bridge.wait(10)

    bridge = start(2, timeout=2)
    unavailable.unlink()
    try:
        wait_for(lambda: reminders() == 1, "the queued Mac reminder after restart")
        assert "1. Sign the form" in text(fake / "sent")
        fix(1.51)
        at_home(False)
    finally:
        bridge.terminate()
        bridge.wait(10)

    fix(1.5)
    bridge = start(3, timeout=2)
    try:
        wait_for(lambda: reminders() == 2, "the arrival after a restart from away")
        command("mac-done", "mac task done 1", "Mac-only task 1 done")
        fix(1.51)
        at_home(False)
        fix(1.5)
        at_home(True)
        command("mac-list", "mac tasks", "No open Mac-only tasks.")
        assert reminders() == 2
        corrupt = state / "mac-tasks.json"
        corrupt.write_text("not JSON")
        command("mac-corrupt", "mac task add Do not overwrite", "I cannot read the Mac-only tasks.")
        assert corrupt.read_text() == "not JSON"
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_mac_opt_out_cancels_the_reminder_and_clears_visit_state(tmp_path):
    fake, state, _, _, start, _, _, text = fake_bridge(tmp_path, env_overrides={"FM_IMESSAGE_LOCATION_FEATURES": "false"})
    (state / "outbox").mkdir(parents=True)
    tasks = [{"id": 1, "text": "Sign the form", "done": False}]
    publish_json(state / "mac-tasks.json", {"tasks": tasks, "atHome": False, "visit": 3})
    publish_json(state / "outbox/1.json", {
        "space": "iMessage;-;+10000000000", "requestId": "mac-arrival-3", "requests": [], "kind": "desk",
        "guid": "queued-mac", "at": 1, "bubbles": ["You are home. Mac-only tasks:\n1. Sign the form"], "ste": True,
    })
    bridge = start(1, timeout=5)
    try:
        wait_for(lambda: json.loads(text(state / "mac-tasks.json")) == {"tasks": tasks}, "the visit state to clear")
        wait_for(lambda: not (state / "outbox/1.json").exists(), "the queued reminder to leave the outbox")
        assert "Sign the form" not in text(fake / "sent")
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_errand_poll_preserves_edits_made_while_the_fix_is_pending(tmp_path):
    fake, state, _, _, start, _, _, text = fake_bridge(
        tmp_path, env_overrides={"FM_IMESSAGE_LOCATION_FEATURES": "true", "FM_IMESSAGE_COMMUTE_POLL_MS": "100"})
    sent = fake / "sent"
    hold = fake / "location-hold"
    unavailable = fake / "send-unavailable"

    def command(mid, message, reply):
        publish_json(fake / "inbound" / f"{mid}.json", {
            "id": mid, "space": "iMessage;-;+10000000000", "sender": "+10000000000", "text": message,
        })
        wait_for(lambda: reply in text(sent), reply)

    publish_json(fake / "location.json", fresh_location(1.5, 2.5))
    bridge = start(1)
    try:
        add_quiet_place(fake, text)
        publish_json(fake / "location.json", fresh_location(1.51, 2.5))
        command("close-later", "errand add Pick up books at class", "Errand 1 added")
        command("keep", "errand add Drop off forms at class", "Errand 2 added")
        publish_json(fake / "inbound" / "group-errands.json", {
            "id": "group-errands", "space": "iMessage;+;group", "sender": "+10000000000", "text": "errands",
        })
        wait_for(lambda: "group-errands\n" in text(fake / "read"), "group errand command read", timeout=2)
        assert "2. Drop off forms" not in text(sent)

        def both_outside():
            rows = json.loads(text(state / "errands.json") or "[]")
            return len(rows) == 2 and all(row.get("inside") is False for row in rows)

        wait_for(both_outside, "the poll to record both errands outside")
        hold.touch()
        wait_for(lambda: (fake / "location-waiting").exists(), "the poll to wait for location")
        command("close-now", "errand done 1", "Errand 1 done")
        muted = state / "muted"
        muted.touch()
        publish_json(fake / "inbound" / "muted-list.json", {
            "id": "muted-list", "space": "iMessage;-;+10000000000",
            "sender": "+10000000000", "text": "errands",
        })
        wait_for(lambda: "muted-list\n" in text(fake / "read"), "the muted errand command", timeout=2)
        publish_json(fake / "location.json", fresh_location(1.5, 2.5))
        hold.unlink()
        calls = text(fake / "calls").count("location ")
        wait_for(lambda: text(fake / "calls").count("location ") >= calls + 2,
                 "the muted arrival checks", timeout=2)
        assert json.loads(text(state / "errands.json"))[1]["inside"] is False
        assert "Drop off forms" not in text(sent)
        unavailable.touch()
        muted.unlink()
        wait_for(lambda: json.loads(text(state / "errands.json"))[1].get("inside") is True,
                 "the bridge records the arrival", timeout=2)
        assert "Drop off forms" not in text(sent)
    finally:
        hold.unlink(missing_ok=True)
        bridge.terminate()
        bridge.wait(10)

    bridge = start(2)
    unavailable.unlink()
    try:
        wait_for(lambda: "Drop off forms" in text(sent), "the remaining errand reminder", timeout=2)
        command("new-errand", "errand add Collect mail at class", "Errand 3 added")
        command("list-errands", "errands", "3. Collect mail")
        assert text(sent).count("You are near class.") == 1
        assert "Pick up books" not in text(sent)
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.skipif(not (shutil.which("bun") and shutil.which("curl")), reason="needs bun and curl")
def test_commute_brief_sends_one_card_per_trip(tmp_path):
    """Movement toward home sends one card with open decisions and finished work, once per trip, no paths."""
    fake, state, notes, _, start, inbound, _, text = fake_bridge(
        tmp_path, env_overrides={"FM_IMESSAGE_LOCATION_FEATURES": "true", "FM_IMESSAGE_COMMUTE_POLL_MS": "200"})
    state.mkdir(parents=True, exist_ok=True)
    now = int(time.time())
    (state / "alpha.status").write_text(f"done [at={now}]: PR https://github.com/i098/Crewship/pull/1507\n")
    (state / "beta.status").write_text(f"needs-decision [at={now}]: which option for the fallback file=/home/secret/path.txt\n")
    (state / "gamma.status").write_text("done [at=1600000000]: older work, counted before any card\n")
    (fake / "location.json").write_text(json.dumps(fresh_location(1.5, 2.5)))
    bridge = start(1)
    try:
        add_home_place(fake, text)
        (fake / "location.json").write_text(json.dumps(fresh_location(41.0, -74.0)))
        time.sleep(0.6)
        (fake / "location.json").write_text(json.dumps(fresh_location(40.9, -73.9)))
        wait_for(lambda: "Commute brief" in text(fake / "sent"), "the commute brief")
        sent = text(fake / "sent")
        assert "pull/1507" in sent
        assert "which option for the fallback" in sent
        assert "older work" in sent
        assert "/home/secret" not in sent
        # Still closer, still outside: no second card for the same trip.
        (fake / "location.json").write_text(json.dumps(fresh_location(40.8, -73.8)))
        time.sleep(0.8)
        assert text(fake / "sent").count("Commute brief") == 1
        # Arrival ends the trip; the next approach sends again.
        (fake / "location.json").write_text(json.dumps(fresh_location(1.5, 2.5)))
        def commute_trip():
            p = state / "commute.json"
            return p.exists() and json.loads(p.read_text()).get("trip") is None
        wait_for(commute_trip, "the trip clears")
        # A second trip, with a fresh finished line, sends a second card and no third.
        (state / "gamma.status").write_text(f"done [at={int(time.time())}]: second batch work\n")
        (fake / "location.json").write_text(json.dumps(fresh_location(41.0, -74.0)))
        time.sleep(0.6)
        (fake / "location.json").write_text(json.dumps(fresh_location(40.9, -73.9)))
        wait_for(lambda: text(fake / "sent").count("Commute brief") == 2, "the second trip's card")
        assert "second batch work" in text(fake / "sent")
        assert "pull/1507" in text(fake / "sent")
        assert "/home/secret" not in text(fake / "sent")
        time.sleep(0.8)
        assert text(fake / "sent").count("Commute brief") == 2
    finally:
        bridge.terminate()
        bridge.wait(10)


@pytest.mark.parametrize(
    ("status", "payload", "ok", "expected"),
    [
        (200, '{"accuracy": 5.6, "locationTimestamp": "2020-01-01T00:00:00.000Z", "latitude": 1.5, "longitude": 2.5}', True, "ok, age "),
        (503, "no location: not shared\n", False, "HTTP 503: no location: not shared"),
        (500, "<!doctype html>\n<html>boom", False, "HTTP 500: <!doctype html>"),
    ],
)
def test_fm_location_check_never_prints_coordinates(tmp_path, status, payload, ok, expected):
    """A stub endpoint answers; `--check` prints age and accuracy only, and an error is one short line."""
    import http.server
    import threading

    class Stub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            assert self.path == "/location" and self.headers["X-Firstmate"] == "1"
            self.send_response(status)
            self.end_headers()
            self.wfile.write(payload.encode())

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Stub)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        env = {**os.environ, "FM_IMESSAGE_PORT": str(server.server_port), "TMPDIR": str(tmp_path)}
        run = subprocess.run([str(ROOT / "apps/imessage/fm-location"), "--check"], env=env, capture_output=True, text=True, timeout=30)
    finally:
        server.shutdown()
    out = run.stdout + run.stderr
    assert (run.returncode == 0) is ok and expected in out
    assert "1.5" not in out and "2.5" not in out
    if ok:
        assert re.fullmatch(r"ok, age \d+ s, accuracy 6 m\n", run.stdout)
