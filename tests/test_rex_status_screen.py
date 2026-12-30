"""The Rex sidebar extension inside omp's own interactive screen, on a pseudo-terminal.

omp points standard output at its log while its screen is up, so only a run with the screen shows whether a
status line reaches the terminal. CI's desk job supplies the packaged omp and sets FM_DESK_SMOKE_STRICT=1.
"""

import base64
import json
import os
import re
import shutil
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pexpect
import pytest

EXTENSION = Path(__file__).parents[1] / "blueprint/config/rex-sidebar.ts"
TITLED_STATUS = re.compile(rb"\x1b\]7501;(state=[^\x1b]*:title=[^\x1b]*)\x1b\\")
STATUS_CLEARED = b"\x1b]7501;state=clear\x1b\\"
COMMAND = "echo published"

pytestmark = pytest.mark.skipif(
    not shutil.which("omp") and os.environ.get("FM_DESK_SMOKE_STRICT") != "1", reason="needs omp"
)


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        return

    def do_POST(self):
        messages = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"]
        self.server.may_answer.wait()
        asked = next(m for m in reversed(messages) if m["role"] == "user")
        if "Update the docs" in json.dumps(asked["content"]):
            self.reply(400, "application/json", json.dumps({"error": {"message": "Docs model is retired"}}))
        elif messages[-1]["role"] == "tool":
            self.stream({"content": "Published."}, "stop")
        else:
            call = {"name": "bash", "arguments": json.dumps({"command": COMMAND})}
            self.stream({"tool_calls": [{"index": 0, "id": "call_1", "type": "function", "function": call}]}, "tool_calls")

    def stream(self, delta, finish_reason):
        choices = [
            {"index": 0, "delta": {"role": "assistant", **delta}, "finish_reason": None},
            {"index": 0, "delta": {}, "finish_reason": finish_reason},
        ]
        chunks = [{"id": "demo", "object": "chat.completion.chunk", "created": 0, "model": "demo-model", "choices": [c]}
                  for c in choices]
        self.reply(200, "text/event-stream", "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n")

    def reply(self, status, kind, text):
        body = text.encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def omp_screen(tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    server.may_answer = threading.Event()
    agent = tmp_path / ".omp/agent"
    (agent / "extensions").mkdir(parents=True)
    (agent / "extensions/crewship-rex-sidebar.ts").symlink_to(EXTENSION)
    (agent / "models.yml").write_text(json.dumps({"providers": {"demo": {
        "baseUrl": f"http://127.0.0.1:{server.server_port}/v1", "api": "openai-completions", "apiKey": "not-a-key",
        "models": [{"id": "demo-model", "name": "Demo", "reasoning": False, "input": ["text"],
                    "contextWindow": 128000, "maxTokens": 4096}],
    }}}))
    (agent / "config.yml").write_text(json.dumps({
        "terminal": {"programStatus": False}, "spelling": {"autocomplete": "off"},
        "startup": {"quiet": True, "setupWizard": False, "checkUpdate": False},
    }))
    rex = tmp_path / "bin/rex"
    rex.parent.mkdir()
    rex.write_text("#!/bin/sh\nexit 1\n")
    rex.chmod(0o755)
    work = tmp_path / "API review"
    work.mkdir()
    omp = pexpect.spawn(
        "omp", ["--model", "demo/demo-model", "--no-title", "--approval-mode=always-ask"], cwd=str(work),
        env={"HOME": str(tmp_path), "PATH": os.environ["PATH"], "TERM": "xterm-256color",
             "XDG_RUNTIME_DIR": str(tmp_path), "TERM_PROGRAM": "rex", "REX_BLOCK": "block:demo",
             "REX_BIN_DIR": str(rex.parent)},
        dimensions=(40, 120), timeout=30 * float(os.environ["CREWSHIP_TEST_TIMEOUT_SCALE"]),
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield omp, server.may_answer
    server.may_answer.set()
    if omp.isalive():
        omp.kill(signal.SIGKILL)
        omp.wait()
    omp.close()
    server.shutdown()
    server.server_close()


def next_status(screen):
    screen.expect(TITLED_STATUS)
    fields = dict(part.split("=", 1) for part in screen.match[1].decode().split(":"))
    assert fields["app"] == "omp"
    title, message = (base64.b64decode(fields[key]).decode() for key in ("title", "msg"))
    assert title == "API review"
    return fields["state"], fields.get("kind"), message


def wait_for_state(screen, state):
    while (status := next_status(screen))[0] != state:
        pass
    return status


def deny_the_command(screen):
    screen.setwinsize(41, 120)
    screen.expect_exact("Deny")
    screen.send("\x1b")


def test_rex_gets_each_state_from_the_interactive_screen(omp_screen):
    screen, model_may_answer = omp_screen
    assert next_status(screen) == ("idle", None, "Idle")
    screen.send("Publish the notes\r")
    assert next_status(screen) == ("working", None, "Working")
    model_may_answer.set()
    assert wait_for_state(screen, "blocked") == (
        "blocked", "permission", f"Allow tool: bash Command: {COMMAND}")
    deny_the_command(screen)
    assert wait_for_state(screen, "done") == ("done", None, "Turn finished")
    screen.send("Update the docs\r")
    state, kind, message = wait_for_state(screen, "error")
    assert (state, kind) == ("error", None)
    assert "Docs model is retired" in message
    screen.send("/quit\r")
    screen.expect_exact(STATUS_CLEARED)
    screen.expect(pexpect.EOF)
