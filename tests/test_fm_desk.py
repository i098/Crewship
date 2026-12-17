"""fm-desk: a read-only, redacted view of recent front desk messages, with live follow."""

import json
import os
import queue
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path

FM_DESK = Path(__file__).resolve().parents[1] / "apps" / "imessage" / "fm-desk"
GAP = "fm-desk: some messages are not shown"


def entry(role, content, stamp="2026-11-05T03:30:00Z", **extra):
    message = {"role": role, "content": content, **extra}
    return (
        json.dumps({"type": "message", "timestamp": stamp, "message": message}, ensure_ascii=False)
        + "\n"
    )


def text(role, words, stamp="2026-11-05T03:30:00Z"):
    return entry(role, [{"type": "text", "text": words}], stamp)


def rig(tmp_path):
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    omp = tmp_path / "bin" / "omp"
    omp.parent.mkdir()
    omp.write_text(f"#!/bin/sh\ntouch {tmp_path}/omp-ran\n")
    omp.chmod(omp.stat().st_mode | stat.S_IEXEC)
    env = {
        **os.environ,
        "FM_DESK_SESSIONS": str(sessions),
        "PATH": f"{omp.parent}:{os.environ['PATH']}",
        "TZ": "UTC",
    }
    return sessions, env


def run(env, *args):
    return subprocess.run(
        [sys.executable, str(FM_DESK), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        stdin=subprocess.DEVNULL,
    )


def test_history_is_the_newest_window_oldest_first(tmp_path):
    sessions, env = rig(tmp_path)
    old, new = sessions / "a.jsonl", sessions / "b.jsonl"
    old.write_text("".join(text("user", f"old {i}") for i in range(5)))
    new.write_text("".join(text("assistant", f"new {i}") for i in range(30)))
    os.utime(old, (1, 1))
    out = run(env).stdout.splitlines()
    assert [line.split(": ", 1)[1] for line in out] == [f"new {i}" for i in range(10, 30)]
    out = run(env, "-n", "33").stdout.splitlines()
    assert (
        out[0].endswith("user: old 2") and out[-1].endswith("assistant: new 29") and len(out) == 33
    )
    assert out[0].startswith("2026-11-05 03:30:00  ")
    for bad in ("0", "101", "x", ""):
        result = run(env, "-n", bad) if bad else run(env, "-n")
        assert result.returncode == 2 and "Traceback" not in result.stderr
    assert run(env, "3").returncode == 2
    assert not (tmp_path / "omp-ran").exists()


def test_only_user_and_assistant_text_is_shown_and_secrets_mask(tmp_path):
    sessions, env = rig(tmp_path)
    canaries = {
        "reasoning": entry(
            "assistant",
            [
                {"type": "thinking", "thinking": "CANARY-THINK"},
                {"type": "text", "text": "visible one"},
            ],
        ),
        "tool": entry(
            "assistant",
            [{"type": "toolCall", "name": "CANARY-TOOLNAME", "arguments": {"cmd": "CANARY-ARG"}}],
        ),
        "result": entry("toolResult", [{"type": "text", "text": "CANARY-RESULT"}]),
        "image": entry(
            "user",
            [{"type": "image", "data": "CANARY-IMAGE"}, {"type": "text", "text": "visible two"}],
        ),
        "seed": text("user", "<chat>CANARY-SEED</chat>"),
        "retry": text("user", "You ended your turn without an action tool. CANARY-RETRY"),
        "meta": entry(
            "assistant", "visible three", provider="CANARY-PROVIDER", usage={"x": "CANARY-USAGE"}
        ),
        "settings": json.dumps({"type": "model_change", "model": "CANARY-MODEL"}) + "\n",
        "split": entry(
            "user",
            [
                {"type": "text", "text": "key sk-CANARYAAAA"},
                {"type": "text", "text": "BBBBCCCCDDDD end"},
            ],
        ),
        "secrets": text(
            "assistant",
            "mail CANARY@example.com call +1 (415) 555-0199 at /home/CANARYUSER/x Bearer CANARYTOKEN password=CANARYPW "
            "https://u:CANARYURLPW@host ghp_CANARYGH1234567890 Zm9vYmFyQ0FOQVJZMTIzNDU2Nzg5MDEyMzQ1Njc4 on 2026-11-05 10:00",
        ),
        "controls": text(
            "user", "red\x1b[31mtext\x1b]0;title\x07 cr\rline\nnext \u202eevil\u2028tail \x9bc1"
        ),
    }
    (sessions / "s.jsonl").write_text("".join(canaries.values()))
    result = run(env, "-n", "100")
    shown = result.stdout + result.stderr
    assert "CANARY" not in shown
    out = result.stdout.splitlines()
    assert len(out) == 6
    assert out[0].endswith("assistant: visible one") and out[1].endswith("user: visible two")
    assert out[2].endswith("assistant: visible three") and out[3].endswith("user: key [secret] end")
    assert (
        "[email]" in out[4]
        and "[phone]" in out[4]
        and "[path]" in out[4]
        and "2026-11-05 10:00" in out[4]
    )
    assert not any(c in result.stdout for c in "\x1b\x07\r\u202e\u2028\x9b")
    assert out[5].endswith("user: red [31mtext ]0;title cr line next evil tail c1")


def test_bad_records_and_files_are_skipped_without_echo(tmp_path):
    sessions, env = rig(tmp_path)
    good = text("user", "good one")
    lines = [
        good,
        "{CANARY-JSON\n",
        '{"type": "message", "type": "message", "timestamp": "2026-11-05T03:30:00Z", "message": {"role": "user", "content": "CANARY-DUP"}}\n',
        entry("user", "CANARY-TIME", stamp="yesterday"),
        entry("user", "CANARY-TIME2", stamp=5),
        entry("user", "CANARY-OVF", stamp="0001-01-01T00:00:00+14:00"),
        "[" * 30000 + "\n",
        entry("user", 7),
        text("user", "x" * (70 << 10) + "CANARY-BIG"),
    ]
    data = (
        "".join(lines).encode()
        + b'{"type":"message","timestamp":"2026-11-05T03:30:00Z","message":{"role":"user","content":"\xff CANARY-UTF"}}\n'
    )
    (sessions / "s.jsonl").write_bytes(
        data + text("user", "good two").encode() + b'{"partial": "CANARY-PART'
    )
    secret = tmp_path / "secret.jsonl"
    secret.write_text(text("user", "CANARY-LINK"))
    (sessions / "link.jsonl").symlink_to(secret)
    os.mkfifo(sessions / "pipe.jsonl")
    (sessions / "dir.jsonl").mkdir()
    (sessions / "dir.jsonl" / "nested.jsonl").write_text(text("user", "CANARY-NESTED"))
    before = (sessions / "s.jsonl").read_bytes()
    result = run(env)
    assert result.returncode == 0 and result.stderr == ""
    assert [line.split(": ", 1)[1] for line in result.stdout.splitlines()] == [
        "good one",
        "good two",
    ]
    assert (sessions / "s.jsonl").read_bytes() == before


def test_limits_fail_closed_or_report_a_gap(tmp_path):
    sessions, env = rig(tmp_path)
    big = sessions / "big.jsonl"
    filler = entry("toolResult", [{"type": "text", "text": "f" * 1000}])
    big.write_text(text("user", "too far back") + filler * 3000)
    out = run(env).stdout.splitlines()
    assert out[0].startswith(GAP) and "too far back" not in "".join(out)
    for i in range(1030):
        (sessions / f"x{i}").touch()
    result = run(env)
    assert result.returncode == 1 and result.stdout == "" and "1024" in result.stderr


# A shell without job control starts a background job with SIGINT ignored, and a Python started that way installs no
# KeyboardInterrupt handler, so stop() would wait out its limit and leave the follower running. Exec fm-desk with
# SIGINT back at its default, as an interactive shell gives it.
DEFAULT_SIGINT = (
    "import os, signal, sys; signal.signal(signal.SIGINT, signal.SIG_DFL); "
    "os.execv(sys.executable, [sys.executable, *sys.argv[1:]])"
)


class Viewer:
    def __init__(self, env, *args):
        self.proc = subprocess.Popen(
            [sys.executable, "-c", DEFAULT_SIGINT, str(FM_DESK), *args],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.lines = queue.Queue()
        threading.Thread(
            target=lambda: [self.lines.put(line.rstrip("\n")) for line in self.proc.stdout],
            daemon=True,
        ).start()

    def take(self, count, timeout=10):
        out = [self.lines.get(timeout=timeout) for _ in range(count)]
        return [line.split(": ", 1)[1] if line[:4].isdigit() else line for line in out]

    def quiet(self, wait=1.5):
        time.sleep(wait)
        return self.lines.empty()

    def stop(self):
        self.proc.send_signal(2)
        assert self.proc.wait(timeout=10) == 130
        return self.proc.stderr.read()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.proc.kill()  # a no-op after stop(); a failed assert or a missed stop must not leave the follower running
        self.proc.wait()


def test_follow_partial_lines_rotation_truncation_and_overflow(tmp_path):
    sessions, env = rig(tmp_path)
    f = sessions / "s.jsonl"
    first = text("user", "before")
    f.write_bytes(first.encode() + b'{"type": "message", "time')  # unfinished at startup
    with Viewer(env, "-n", "5", "--follow") as view:
        assert view.take(1) == ["before"]
        with f.open("ab") as handle:
            rest = text("assistant", "ok café")[len('{"type": "message", "time') :].encode()
            cut = rest.index("é".encode()) + 1
            handle.write(rest[:cut])
            handle.flush()
            assert view.quiet()
            handle.write(rest[cut:])
            handle.flush()
            assert view.take(1) == ["ok café"]
            handle.write(text("assistant", "old descriptor tail").encode())
            handle.flush()
            tmp = sessions / "new.tmp"
            tmp.write_text(text("user", "replacement"))
            os.replace(tmp, f)
        assert view.take(2) == ["old descriptor tail", "replacement"]
        f.write_text("")
        time.sleep(1)
        f.write_text(text("user", "after truncate"))
        gap, row = view.take(2)
        assert gap.startswith(GAP) and row == "after truncate"
        with f.open("a") as handle:
            handle.write("y" * (80 << 10))
            handle.flush()
            time.sleep(1)
            handle.write("CANARY-OVERFLOW\n" + text("user", "after overflow"))
        assert view.take(1) == ["after overflow"]
        (sessions / "other.jsonl").write_text(text("assistant", "a new file"))
        assert view.take(1) == ["a new file"]
        assert view.quiet()
        assert "CANARY" not in view.stop()
    assert not (tmp_path / "omp-ran").exists()
