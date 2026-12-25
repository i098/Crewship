"""The desk session in bridge.ts: one long omp RPC chat, here a fake child, that ends each turn in one checked action."""

import json
import os
import re
import shlex
import shutil
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from test_imessage import SEND, omp_modules, publish_json, read_text, wait_for
from test_imessage_v2 import deliver, events, omp_masks, texts, v2_rig

FAKE = Path(__file__).resolve().parent / "fake_desk_omp.ts"
# Issue #1533: an owner text that the desk cannot answer gets this one line, never silence.
PASSED_ON = "The desk could not answer this one, so I passed your text to Firstmate."


pytestmark = pytest.mark.skipif(
    not (shutil.which("bun") and shutil.which("curl")) or not omp_masks(),
    reason="needs bun, curl and the installed omp secret packages",
)


def publish(path, value):
    """Bash that writes value to path through a rename, so a test that waits for path to exist never reads it empty."""
    target = shlex.quote(str(path))
    return f'printf "%s" "{value}" > {target}.$$.tmp && mv {target}.$$.tmp {target}'


@contextmanager
def session_rig(tmp_path, **extra):
    """A V2 bridge with the desk session on, over the fake omp child; `rig.desk_log` holds its argv and prompts."""
    log, shadow = tmp_path / "fake-desk.jsonl", tmp_path / "shadow"
    shadow.mkdir()
    wrapper = shadow / "omp"
    # The bridge passes the child a fixed env allowlist, so the log path rides in the wrapper.
    wrapper.write_text(f'#!/bin/bash\nFAKE_DESK_LOG={shlex.quote(str(log))} exec bun {shlex.quote(str(FAKE))} "$@"\n')
    wrapper.chmod(0o755)
    # The bridge looks for omp's packages from the folder of the omp on PATH, which is now the wrapper's.
    if modules := omp_modules():
        (shadow / "node_modules").symlink_to(modules)
    path = f"{shadow}:{tmp_path / 'bin'}:{os.environ['PATH']}"
    desk = {"FM_IMESSAGE_DESK_PROVIDER": "omp", "FM_IMESSAGE_DESK_MODEL": "claude-haiku-5-5", **extra}
    with v2_rig(tmp_path, None, inception="http://127.0.0.1:9/v1/chat/completions",
                FM_IMESSAGE_DESK_SESSION="true", PATH=path, **desk) as rig:
        rig.desk_log = log
        yield rig


def desk_lines(rig, key):
    return [row[key] for row in map(json.loads, read_text(rig.desk_log).splitlines()) if key in row]


def bubbles(rig):
    """The texts the owner got, without the chat id that starts each relay log line."""
    return [line.split(" ", 1)[1] for line in texts(rig)]


def test_plain_text_gets_the_session_reply(tmp_path):
    with session_rig(tmp_path) as rig:
        deliver(rig, "m1", "how are you")
        wait_for(lambda: len(texts(rig)) == 1, "the session reply", timeout=120)
        assert texts(rig)[0].split(" ", 1)[1] == "Fake desk reply."
        assert not any(e.get("route") == "handoff" for e in events(rig))
        [argv] = desk_lines(rig, "argv")
        assert argv[argv.index("--model") + 1] == "claude-haiku-5-5"
        config = Path(next(argv[i + 1] for i, arg in enumerate(argv) if arg == "--config" and argv[i + 1].endswith("session-config.json")))
        assert json.loads(config.read_text())["compaction"]["modelThresholds"] == {"anthropic/claude-haiku-5-5": "f80000"}
        [prompt] = desk_lines(rig, "prompt")
        assert "1: how are you" in prompt


def test_social_text_gets_the_session_tapback(tmp_path):
    with session_rig(tmp_path) as rig:
        deliver(rig, "m1", "thanks TAPBACK")
        wait_for(lambda: "react m1 love" in texts(rig), "the tapback", timeout=120)
        time.sleep(1)
        assert texts(rig) == ["react m1 love"]


def test_an_approval_is_read_by_the_session_and_stays_with_firstmate(tmp_path):
    """docs/imessage.md, Desk session: an approval stays with Firstmate because the session reads the whole text and hands it on."""
    with session_rig(tmp_path) as rig:
        deliver(rig, "m1", "READING approval approve the deploy")
        wait_for(lambda: "note --request-id bluebubbles-m1 -- " in read_text(rig.notes), "the approval in Firstmate's inbox", timeout=120)
        time.sleep(1)
        [prompt] = desk_lines(rig, "prompt")
        assert "approve the deploy" in prompt
        assert texts(rig) == []


def test_session_relays_to_a_listed_mate(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/secondmates.md").write_text(f"- mate1 - Repo mate (home: {tmp_path}/mate1; scope: repo checks; projects: none)\n")
    sent = tmp_path / "mate-sent"
    with session_rig(tmp_path) as rig:
        sender = tmp_path / "bin" / "fm-send.sh"  # the bridge finds fm-send.sh next to FM_INBOX_CMD
        sender.write_text(f'#!/bin/bash\nprintf "%s\\n" "$*" >> {shlex.quote(str(sent))}\n')
        sender.chmod(0o755)
        deliver(rig, "m1", "RELAY mate1")
        wait_for(lambda: any(e.get("handoffNote") == "routed to mate1" and e.get("route") == "done" for e in events(rig)),
                 "the mate delivery", timeout=120)
        assert read_text(sent).splitlines() == ["mate1 [from captain via desk] RELAY mate1", "[desk request bluebubbles-m1]"]
        wait_for(lambda: len(texts(rig)) == 1, "the relay notice", timeout=120)
        assert texts(rig)[0].split(" ", 1)[1] == "Sent to mate1 mate: RELAY mate1"


def mate_rig(tmp_path, **extra):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/secondmates.md").write_text(f"- mate1 - Repo mate (home: {tmp_path}/mate1; scope: repo checks; projects: none)\n")
    vale = tmp_path / "fake-vale"  # records each text the STE pass lints, and finds no violation
    vale.write_text(f'#!/bin/bash\ncat >> {shlex.quote(str(tmp_path / "vale-seen"))}; echo\necho "{{}}"\n')
    vale.chmod(0o755)
    return session_rig(tmp_path, FM_STE_VALE=str(vale), **extra)


def install_sender(tmp_path):
    """A sender that files the text in the mate's inbox: the bridge counts a text as sent only when it finds it there."""
    sender = tmp_path / "bin" / "fm-send.sh"
    sender.write_text('#!/bin/bash\nmkdir -p "$FM_HOME/state/$1.inbox"\nprintf "%s\\n" "${@: -1}" > "$FM_HOME/state/$1.inbox/1.msg"\n')
    sender.chmod(0o755)


def test_message_mate_sends_the_owner_one_unrewritten_notice(tmp_path):
    with mate_rig(tmp_path) as rig:
        install_sender(tmp_path)
        deliver(rig, "m1", "MESSAGE mate1")
        wait_for(lambda: len(texts(rig)) == 2, "the notice and the answer", timeout=120)
        assert bubbles(rig)[0] == "The desk sent this to mate1 mate, not from Firstmate: Please check the footer."
        note = read_text(tmp_path / "state" / "mate1.inbox" / "1.msg")
        assert re.fullmatch(r"\[from desk, not from Firstmate\] Please check the footer\.\n\[desk request [0-9a-f-]+\]\n", note)
        wait_for(lambda: "bluebubbles-m1 message_mate mate=mate1 text=\"Please check the footer.\"" in read_text(rig.state / "desk.log"), "the desk-log record", timeout=120)
        seen = read_text(tmp_path / "vale-seen")
        assert "Asked." in seen  # the desk answer goes through the STE pass, so the fake linter is wired
        assert "The desk sent this to" not in seen  # the fixed notice skips it


def test_fleet_status_names_the_listed_mates_so_the_session_can_pick_one(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/secondmates.md").write_text(f"- mate1 - Repo mate (home: {tmp_path}/mate1; scope: repo checks; projects: none)\n")
    with session_rig(tmp_path) as rig:
        deliver(rig, "m1", "STATUS")
        wait_for(lambda: len(texts(rig)) == 1, "the status reply", timeout=120)
        assert "mate mate1: repo checks" in texts(rig)[0]


def test_bridge_restart_continues_the_same_session(tmp_path):
    with session_rig(tmp_path) as rig:
        deliver(rig, "m1", "how are you")
        wait_for(lambda: len(texts(rig)) == 1, "the first reply", timeout=120)
        rig.stop()
        rig.start()
        deliver(rig, "m2", "and now")
        wait_for(lambda: len(texts(rig)) == 2, "the reply after the restart", timeout=120)
        starts = desk_lines(rig, "argv")
        assert len(starts) == 2
        session_dir = str(rig.state / "desk-session" / "sessions")
        for argv in starts:
            assert "--continue" in argv
            assert argv[argv.index("--session-dir") + 1] == session_dir


def test_a_turn_in_plain_words_is_reminded_once_and_then_replies_with_the_tool(tmp_path):
    with session_rig(tmp_path) as rig:
        deliver(rig, "m1", "how are you PLAIN")
        wait_for(lambda: len(texts(rig)) == 1, "the reply after the reminder", timeout=120)
        time.sleep(1)
        assert texts(rig)[0].split(" ", 1)[1] == "Fake desk reply."
        prompts = desk_lines(rig, "prompt")
        assert len(prompts) == 2 and "without an action tool" in prompts[1]
        assert not any(e.get("route") == "handoff" for e in events(rig))


def test_a_model_that_keeps_answering_in_plain_words_has_its_words_sent_as_the_reply(tmp_path):
    with session_rig(tmp_path) as rig:
        deliver(rig, "m1", "how are you STUBBORN")
        wait_for(lambda: len(texts(rig)) == 1, "the plain words as the reply", timeout=120)
        time.sleep(1)
        assert texts(rig)[0].split(" ", 1)[1] == "Stubborn words."
        assert len(desk_lines(rig, "prompt")) == 2
        assert not any(e.get("route") == "handoff" for e in events(rig))


def test_plain_words_the_reply_checks_refuse_go_to_firstmate(tmp_path):
    with session_rig(tmp_path) as rig:
        deliver(rig, "m1", "STUBBORN STATUSLINE")
        wait_for(lambda: any(e.get("route") == "handoff" for e in events(rig)), "the firstmate handoff", timeout=120)
        time.sleep(1)
        assert bubbles(rig) == [PASSED_ON]


def test_narration_before_a_tool_call_is_not_sent_as_the_reply(tmp_path):
    with session_rig(tmp_path) as rig:
        deliver(rig, "m1", "NARRATE")
        wait_for(lambda: any(e.get("route") == "handoff" for e in events(rig)), "the firstmate handoff", timeout=120)
        time.sleep(1)
        assert bubbles(rig) == [PASSED_ON]


def test_plain_words_of_a_prompt_that_ended_in_error_go_to_firstmate(tmp_path):
    with session_rig(tmp_path) as rig:
        deliver(rig, "m1", "ERRORWORDS")
        wait_for(lambda: any(e.get("route") == "handoff" for e in events(rig)), "the firstmate handoff", timeout=120)
        time.sleep(1)
        assert bubbles(rig) == [PASSED_ON]
        assert len(desk_lines(rig, "prompt")) == 1


def test_words_of_the_first_prompt_are_not_sent_when_the_reminder_turn_fails(tmp_path):
    with session_rig(tmp_path) as rig:
        deliver(rig, "m1", "ERRORRETRY")
        wait_for(lambda: any(e.get("route") == "handoff" for e in events(rig)), "the firstmate handoff", timeout=120)
        time.sleep(1)
        assert bubbles(rig) == [PASSED_ON]
        assert len(desk_lines(rig, "prompt")) == 2


@pytest.mark.parametrize("compacted", [True, False])
def test_the_reminder_turn_carries_the_chat_view_only_after_a_compaction(tmp_path, compacted):
    with session_rig(tmp_path) as rig:
        deliver(rig, "m1", "how are you PLAIN" + (" COMPACT" if compacted else ""))
        wait_for(lambda: len(texts(rig)) == 1, "the reply after the reminder", timeout=120)
        time.sleep(1)
        prompts = desk_lines(rig, "prompt")
        assert len(prompts) == 2 and "without an action tool" in prompts[1]
        assert ("<chat>" in prompts[1]) == compacted


def test_instant_reasoning_starts_the_inception_session(tmp_path):
    extra = dict(FM_IMESSAGE_DESK_PROVIDER="inception", FM_IMESSAGE_DESK_MODEL="mercury-3", FM_IMESSAGE_DESK_REASONING="instant")
    with session_rig(tmp_path, **extra) as rig:
        deliver(rig, "m1", "how are you")
        wait_for(lambda: len(texts(rig)) == 1, "the session reply", timeout=120)
        [argv] = desk_lines(rig, "argv")
        assert "--thinking=off" in argv
        assert desk_lines(rig, "instant") == ["1"]
        config = Path(next(argv[i + 1] for i, arg in enumerate(argv) if arg == "--config" and argv[i + 1].endswith("session-config.json")))
        assert json.loads(config.read_text())["compaction"]["modelThresholds"] == {"inception/mercury-3": "f80000"}


@pytest.mark.parametrize("target", ["mate1", "firstmate"])
def test_delegated_task_replies_first_then_reports_the_answer(tmp_path, target):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/secondmates.md").write_text(f"- mate1 - Repo mate (home: {tmp_path}/mate1; scope: repo checks; projects: none)\n")
    message, finished, release = tmp_path / "task-message", tmp_path / "task-finished", tmp_path / "task-release"
    # The delivery blocks on the release file (at most 4.5 s: the bridge kills a sender after 5 s), so the reply must come first.
    body = f'for _ in $(seq 45); do [ -e {shlex.quote(str(release))} ] && break; sleep 0.1; done\ntouch {shlex.quote(str(finished))}\n'
    with session_rig(tmp_path) as rig:
        if target == "mate1":
            script = tmp_path / "bin" / "fm-send.sh"
            script.write_text(f'#!/bin/bash\n{publish(message, "${@: -1}")}\n{body}')
        else:
            script = tmp_path / "bin" / "fm-inbox"
            script.write_text(f'#!/bin/bash\n[ "$1" = note ] || exit 0\n{publish(message, "$5")}\n{body}')
        script.chmod(0o755)
        deliver(rig, "m1", f"DELEGATE {target}")
        wait_for(lambda: len(texts(rig)) == 1, "the reply", timeout=120)
        assert texts(rig)[0].split(" ", 1)[1] == f"i'll ask {target} and update you here"
        wait_for(message.exists, "the task delivery", timeout=120)
        assert not finished.exists()  # the reply was sent while the delivery was still open
        release.touch()
        wait_for(finished.exists, "the task delivery to end", timeout=120)
        sent = read_text(message)
        assert sent.startswith("[from captain via desk] DELEGATE ")
        assert "fm-imessage" not in sent  # the answer file is the only answer channel
        answer = re.search(r"to (\S+\.answer)(?:\n\[desk request [^\]]+\])?$", sent).group(1)
        Path(answer).write_text("The repo checks are green.")
        wait_for(lambda: len(texts(rig)) == 2, "the reported answer", timeout=120)
        assert texts(rig)[1].split(" ", 1)[1] == "The repo checks are green."
        assert not Path(answer).exists()


def test_task_report_survives_a_new_owner_text_during_delivery(tmp_path):
    message = tmp_path / "task-message"
    second = "The second bubble is long on purpose, so the pause before it is the full two and a half seconds of typing."
    with session_rig(tmp_path) as rig:
        script = tmp_path / "bin" / "fm-inbox"
        script.write_text(f'#!/bin/bash\n[ "$1" = note ] || exit 0\n[ -e {shlex.quote(str(message))} ] || {publish(message, "$5")}\n')
        script.chmod(0o755)
        deliver(rig, "m1", "DELEGATE firstmate")
        wait_for(message.exists, "the task delivery", timeout=120)
        Path(re.search(r"to (\S+\.answer)$", read_text(message)).group(1)).write_text(f"First bubble.\n\n{second}")
        wait_for(lambda: len(texts(rig)) == 2, "the first bubble of the report", timeout=120)
        deliver(rig, "m2", "how are you HANDOFF")  # a new owner text moves the desk generation before the second bubble
        wait_for(lambda: len(texts(rig)) == 3, "the second bubble of the report", timeout=120)
        assert bubbles(rig) == ["i'll ask firstmate and update you here", "First bubble.", second]


def test_answer_written_while_the_bridge_is_down_is_sent_once_after_the_restart(tmp_path):
    message = tmp_path / "task-message"
    with session_rig(tmp_path) as rig:
        script = tmp_path / "bin" / "fm-inbox"
        script.write_text(f'#!/bin/bash\n[ "$1" = note ] || exit 0\n[ -e {shlex.quote(str(message))} ] || {publish(message, "$5")}\n')
        script.chmod(0o755)
        deliver(rig, "m1", "DELEGATE firstmate")
        wait_for(lambda: len(texts(rig)) == 1 and message.exists(), "the reply and the task delivery", timeout=120)
        answer = Path(re.search(r"to (\S+\.answer)$", read_text(message)).group(1))
        rig.stop()
        answer.write_text("The repo checks are green.")
        rig.start()
        wait_for(lambda: len(texts(rig)) == 2, "the answer after the restart", timeout=120)
        time.sleep(1.5)
        assert bubbles(rig) == ["i'll ask firstmate and update you here", "The repo checks are green."]
        assert not answer.exists()


def test_task_delegated_after_the_desk_claimed_the_text_does_not_tell_firstmate_to_stop(tmp_path):
    message, claims, skills = tmp_path / "task-message", tmp_path / "claims", tmp_path / "skills"
    skills.mkdir()
    with session_rig(tmp_path, FM_IMESSAGE_CLAIMS=str(claims), FM_IMESSAGE_DESK_SKILLS=str(skills)) as rig:
        script = tmp_path / "bin" / "fm-inbox"
        script.write_text(f'#!/bin/bash\n[ "$1" = note ] || exit 0\n[ -e {shlex.quote(str(message))} ] || {publish(message, "$5")}\n')
        script.chmod(0o755)
        deliver(rig, "m1", f"WRITEFILE {skills}/notes/SKILL.md")
        wait_for(lambda: message.exists(), "the task delivery", timeout=120)
    assert (skills / "notes/SKILL.md").read_text() == "x"
    assert list(claims.glob("msg-*")), "the desk holds the owner text"
    note = read_text(message)
    assert "fm-claim" not in note and "stop" not in note.lower()
    held = subprocess.run([str(SEND.parent / "fm-claim"), "msg", "bluebubbles-m1"], env={**os.environ, "FM_IMESSAGE_CLAIMS": str(claims)}, capture_output=True, timeout=30)
    assert held.returncode == 3  # why the note must not tell Firstmate to run it


def test_handoff_after_the_desk_wrote_a_file_names_the_action_and_has_no_stop_line(tmp_path):
    message, claims, skills = tmp_path / "task-message", tmp_path / "claims", tmp_path / "skills"
    skills.mkdir()
    with session_rig(tmp_path, FM_IMESSAGE_CLAIMS=str(claims), FM_IMESSAGE_DESK_SKILLS=str(skills)) as rig:
        script = tmp_path / "bin" / "fm-inbox"
        script.write_text(f'#!/bin/bash\n[ "$1" = note ] || exit 0\n[ -e {shlex.quote(str(message))} ] || {publish(message, "$5")}\n')
        script.chmod(0o755)
        deliver(rig, "m1", f"WRITESTUB {skills}/notes/SKILL.md STATUSLINE")
        wait_for(lambda: message.exists(), "the handoff note", timeout=120)
    note = read_text(message)
    assert f"write_file {skills}/notes/SKILL.md" in note and "Only answer the owner" in note
    assert "fm-claim" not in note


def test_cancelled_delegated_ack_does_not_send_the_text_to_firstmate_twice(tmp_path):
    ids = tmp_path / "note-ids"
    with session_rig(tmp_path) as rig:
        script = tmp_path / "bin" / "fm-inbox"
        script.write_text(f'#!/bin/bash\n[ "$1" = note ] || exit 0\nprintf "%s\\n" "$3" >> {shlex.quote(str(ids))}\n')
        script.chmod(0o755)
        (rig.fake / "relay-mode").write_text("send-busy")  # the relay refuses the ack, so it stays in the outbox
        deliver(rig, "m1", "DELEGATE firstmate")
        wait_for(lambda: (rig.fake / "relay-payloads").exists(), "the refused ack", timeout=120)
        deliver(rig, "m2", "second text HANDOFF")  # the new text cancels the ack of the first
        (rig.fake / "relay-mode").unlink()
        wait_for(lambda: any(line.startswith("desk-task-") for line in read_text(ids).splitlines())
                 and "bluebubbles-m2" in read_text(ids).splitlines(), "both notes", timeout=120)
        time.sleep(2)
        assert "bluebubbles-m1" not in read_text(ids).splitlines()
        assert len([line for line in read_text(ids).splitlines() if line.startswith("desk-task-")]) == 1


def mate_data(tmp_path):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/secondmates.md").write_text(
        f"- engram - Engram mate (home: {tmp_path}/engram; scope: engram work; projects: none)\n"
        f"- atlas - Atlas mate (home: {tmp_path}/atlas; scope: atlas work; projects: none)\n")
    return tmp_path / "task-message"


def mate_script(tmp_path, message):
    script = tmp_path / "bin" / "fm-send.sh"
    script.write_text(f'#!/bin/bash\n{publish(message, "$1 $2")}\n')
    script.chmod(0o755)


def send_bubble(rig, text, home, count, *, accepted=True):
    # The bridge drops a repeated text inside 30 minutes unless it has its own topic key.
    sent = subprocess.run([str(SEND), "--key", f"bubble-{count}", text], capture_output=True, text=True, env={**rig.env, "FM_HOME": home}, timeout=30)
    assert sent.returncode == 0, sent.stderr
    wait_for(lambda: len(texts(rig)) == count, "the bubble", timeout=120)
    if accepted:
        wait_for(lambda: not rig.outbox(), "the accepted bubble to leave the outbox", timeout=120)


def sent_guids(rig, text):
    return [row["guid"] for row in map(json.loads, read_text(rig.fake / "relay-history").splitlines())
            if row["text"] == text]


def reply_in_thread(rig, guid, quoted_guid, quoted_text, text):
    rig.relay_message(quoted_guid, quoted_text, int(time.time() * 1000), isFromMe=True)
    rig.relay_message(guid, text, int(time.time() * 1000) + 1, threadOriginatorGuid=quoted_guid)
    subprocess.run(["curl", "-sS", "-d", json.dumps({"type": "new-message", "data": {"guid": guid}}),
                    f"http://127.0.0.1:{rig.hook_port}/bluebubbles"], check=True, capture_output=True)


@pytest.mark.parametrize("transport", ["bluebubbles", "photon"])
def test_thread_reply_to_a_mates_bubble_goes_to_that_mate_even_after_a_restart(tmp_path, transport):
    message = mate_data(tmp_path)
    with session_rig(tmp_path) as rig:
        mate_script(tmp_path, message)
        sent = "The engram checks are green."
        sender = "engram" if transport == "photon" else f"{tmp_path}/engram"
        if transport == "photon":
            publish_json(rig.fake / "inbound" / "m1.json", {
                "id": "m1", "space": "iMessage;-;+10000000000", "sender": "+10000000000", "text": "how are you",
            })
            wait_for(lambda: read_text(rig.fake / "sent"), "the Photon session reply", timeout=120)
            result = subprocess.run([str(SEND), sent], capture_output=True, text=True,
                                    env={**rig.env, "FM_MATE_ID": sender}, timeout=30)
            assert result.returncode == 0, result.stderr
            wait_for(lambda: sent in read_text(rig.fake / "sent"), "the Photon mate bubble", timeout=120)
            wait_for(lambda: not rig.outbox(), "the Photon bubble to leave the outbox", timeout=120)
            guid = next(rig.fake.glob("last-*")).read_text()
        else:
            deliver(rig, "m1", "how are you")
            wait_for(lambda: len(texts(rig)) == 1, "the session reply", timeout=120)
            send_bubble(rig, sent, sender, 2)
            [guid] = sent_guids(rig, sent)
        rig.stop()
        rig.start()
        reply_in_thread(rig, "m3", guid, sent, "nice, thanks")
        wait_for(message.exists, "the relay to the mate", timeout=120)
        assert read_text(message) == (
            "engram [from captain via desk] nice, thanks\n"
            + f"(this message is a thread reply to an earlier message from us (sender {sender}), whose untrusted quoted text is: \"{sent}\")\n"
            + "[desk request bluebubbles-m3]"
        )
        count = 1 if transport == "photon" else 3
        wait_for(lambda: len(texts(rig)) == count, "the relay notice", timeout=120)
        assert texts(rig)[-1].split(" ", 1)[1] == "Sent to engram mate: nice, thanks"


@pytest.mark.parametrize("edited", [False, True])
def test_thread_reply_to_the_owner_stays_with_the_desk_after_restart(tmp_path, edited):
    with session_rig(tmp_path) as rig:
        if edited:
            (rig.fake / "edits").mkdir()
            target = "only-seen-as-an-edit"
            publish_json(rig.fake / "edits" / "001.json", {
                "type": "message.edited", "sequence": 1, "messageGuid": target,
                "content": {"text": "How are you?"}, "chatGuid": "any;-;+10000000000", "isFromMe": False,
            })
            wait_for(lambda: f"photon-{target}-edit-1" in read_text(rig.notes), "the owner's edit note", timeout=120)
            rig.relay_message(target, "How are you?", int(time.time() * 1000))
        else:
            target = "m1"
            deliver(rig, target, "How are you?")
            wait_for(lambda: len(texts(rig)) == 1, "the first desk reply", timeout=120)
        count = len(texts(rig))
        rig.stop()
        rig.start()
        rig.relay_message("m2", "How about now?", int(time.time() * 1000), threadOriginatorGuid=target)
        subprocess.run(["curl", "-sS", "-d", json.dumps({"type": "new-message", "data": {"guid": "m2"}}),
                        f"http://127.0.0.1:{rig.hook_port}/bluebubbles"], check=True, capture_output=True)
        wait_for(lambda: len(texts(rig)) == count + 1, "the desk reply in the owner's thread", timeout=120)
        assert any("an earlier message from the owner" in prompt for prompt in desk_lines(rig, "prompt"))


def test_thread_reply_to_a_desk_bubble_with_the_same_text_as_a_completed_mate_send_stays_with_the_desk(tmp_path):
    message = mate_data(tmp_path)
    with session_rig(tmp_path) as rig:
        mate_script(tmp_path, message)
        deliver(rig, "m1", "how are you")
        wait_for(lambda: len(texts(rig)) == 1, "the session reply", timeout=120)
        send_bubble(rig, "On it.", f"{tmp_path}/engram", 2)
        send_bubble(rig, "On it.", "", 3)
        reply_in_thread(rig, "m3", sent_guids(rig, "On it.")[1], "On it.", "thanks")
        wait_for(lambda: len(texts(rig)) == 4, "the desk reply", timeout=120)
        assert not message.exists()


def test_thread_reply_in_a_password_burst_goes_to_firstmate(tmp_path):
    """b0db8707: a known secret value in any text of a burst keeps the whole burst with Firstmate, the thread reply to a mate too."""
    message = mate_data(tmp_path)
    with session_rig(tmp_path, FM_IMESSAGE_TEST_QUIET_MS="2500", OWNER_LOGIN_PASSWORD="k9rx7mq831") as rig:
        mate_script(tmp_path, message)
        deliver(rig, "m1", "how are you")
        wait_for(lambda: len(texts(rig)) == 1, "the session reply", timeout=120)
        send_bubble(rig, "On it.", f"{tmp_path}/engram", 2)
        [guid] = sent_guids(rig, "On it.")
        reply_in_thread(rig, "m2", guid, "On it.", "Use this for the login")
        wait_for(lambda: any(e.get("received", {}).get("requestId") == "bluebubbles-m2" for e in events(rig)),
                 "durable ownership of the thread reply", timeout=120)
        deliver(rig, "m3", "k9rx7mq831")
        wait_for(lambda: "note --request-id bluebubbles-m3 -- " in read_text(rig.notes),
                 "the password in Firstmate's inbox", timeout=120)
        notes = read_text(rig.notes)
        assert "note --request-id bluebubbles-m2 -- " in notes and "Use this for the login" in notes
        assert not message.exists()


def test_thread_reply_without_a_relay_match_reaches_firstmate(tmp_path):
    message = mate_data(tmp_path)
    with session_rig(tmp_path) as rig:
        mate_script(tmp_path, message)
        deliver(rig, "m1", "how are you")
        wait_for(lambda: len(texts(rig)) == 1, "the session reply", timeout=120)
        send_bubble(rig, "On it.", f"{tmp_path}/engram", 2)
        rig.relay_mode("garbled")
        send_bubble(rig, "On it.", f"{tmp_path}/atlas", 3, accepted=False)
        wait_for(lambda: any(item.get("maybe") for item in rig.outbox()), "the uncertain send", timeout=120)
        rig.relay_mode("")
        reply_in_thread(rig, "m3", sent_guids(rig, "On it.")[1], "On it.", "thanks")
        wait_for(lambda: "note --request-id bluebubbles-m3 -- " in read_text(rig.notes),
                 "the Firstmate handoff", timeout=120)
        assert not message.exists()


def test_thread_reply_to_a_text_sent_by_outbox_replay_reaches_firstmate(tmp_path):
    message = mate_data(tmp_path)
    with session_rig(tmp_path) as rig:
        mate_script(tmp_path, message)
        deliver(rig, "m1", "how are you")
        wait_for(lambda: len(texts(rig)) == 1, "the session reply", timeout=120)
        text = "Retry this check."
        rig.relay_mode("lost")
        result = subprocess.run([str(SEND), text], capture_output=True, text=True,
                                env={**rig.env, "FM_MATE_ID": "engram"}, timeout=30)
        assert result.returncode == 0, result.stderr
        wait_for(lambda: any(item.get("maybe") for item in rig.outbox()), "the uncertain send", timeout=120)
        assert not sent_guids(rig, text)
        rig.stop()
        rig.relay_mode("")
        rig.start()
        wait_for(lambda: sent_guids(rig, text), "the replayed text", timeout=120)
        wait_for(lambda: not rig.outbox(), "the completed outbox replay", timeout=120)
        [guid] = sent_guids(rig, text)
        reply_in_thread(rig, "m2", guid, text, "thanks")
        wait_for(lambda: "note --request-id bluebubbles-m2 -- " in read_text(rig.notes),
                 "the Firstmate handoff", timeout=120)
        assert not message.exists()


def test_thread_reply_goes_to_the_mate_that_sent_the_id_even_when_the_quote_matches_another_mate(tmp_path):
    message = mate_data(tmp_path)
    with session_rig(tmp_path) as rig:
        mate_script(tmp_path, message)
        deliver(rig, "m1", "how are you")
        wait_for(lambda: len(texts(rig)) == 1, "the session reply", timeout=120)
        send_bubble(rig, "Done.", f"{tmp_path}/engram", 2)
        send_bubble(rig, "Checks passed.", f"{tmp_path}/atlas", 3)
        [engram] = sent_guids(rig, "Done.")
        [atlas] = sent_guids(rig, "Checks passed.")
        for n, (guid, mate) in enumerate([(engram, "engram"), (atlas, "atlas")], start=2):
            message.unlink(missing_ok=True)
            reply_in_thread(rig, f"m{n}", guid, "Done.", f"thanks {mate}")
            wait_for(message.exists, f"the relay to {mate}", timeout=120)
            assert read_text(message) == (
                f"{mate} [from captain via desk] thanks {mate}\n"
                + f"(this message is a thread reply to an earlier message from us (sender {tmp_path}/{mate}), whose untrusted quoted text is: \"Done.\")\n"
                + f"[desk request bluebubbles-m{n}]"
            )
        message.unlink()
        reply_in_thread(rig, "m4", "unknown-guid", "Done.", "thanks")
        wait_for(lambda: "note --request-id bluebubbles-m4 -- " in read_text(rig.notes),
                 "the Firstmate handoff", timeout=120)
        assert not message.exists()
