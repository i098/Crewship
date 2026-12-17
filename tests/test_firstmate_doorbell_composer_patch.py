"""Slice E patch test: the doorbell-composer check and the ring with a fake pane.

The patch 0016 makes the ring read the composer again after a delivery attempt,
submitting a stuck copy of its own line once and never touching foreign text.
Upstream's `fm_task_inbox_composer_holds` decides whether the composer holds
that line, for the ring and for each quiet poll. This test drives that check
across its input classes and drives `fm_task_inbox_ring` against a fake `tern`
pane command, so no real pane is ever typed into.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/firstmate-patch-layer.sh"
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]


def git(repo, *args):
    return subprocess.run(
        [*GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(scope="module")
def firstmate(tmp_path_factory):
    source = os.environ.get("FIRSTMATE_TEST_SOURCE")
    if not source:
        pytest.skip("set FIRSTMATE_TEST_SOURCE to an upstream Firstmate checkout")
    checkout = tmp_path_factory.mktemp("firstmate") / "firstmate"
    subprocess.run(["git", "clone", "-q", source, str(checkout)], check=True)
    target = git(checkout, "rev-parse", "origin/main")
    result = subprocess.run(
        ["bash", str(SCRIPT), "apply", str(checkout), target, str(ROOT / "blueprint/patches/firstmate")],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines()[-1] == "changed"
    return checkout


FAKE_TERN = """\
#!/usr/bin/env bash
# Fake tern CLI: a scripted omp pane, never a real terminal.
set -euo pipefail
ST=${FAKE_TERN_STATE:?}
cmd=$1
shift
case "$cmd" in
  --version) echo "tern 0.9.4 (b9ef74c)" ;;
  ls)
    [ "${1:-}" = --json ] || exit 0
    cat "$ST/ls.json"
    ;;
  capture)
    surfaces=0
    for a in "$@"; do [ "$a" = --surfaces ] && surfaces=1; done
    if [ "$surfaces" = 1 ]; then
      if [ -s "$ST/composer" ]; then
        # The pane shows whatever the composer holds, as a live draft.
        jq -n --arg t "❯ $(cat "$ST/composer")" '{"block":"2","text":$t}'
      else
        cat "$ST/capture.json"
      fi
    else
      echo "surface text"
    fi
    ;;
  send)
    op=$2
    case "$op" in
      text)
        { cat "$ST/composer"; printf '%s' "$3"; } > "$ST/composer.new"
        mv "$ST/composer.new" "$ST/composer"
        ;;
      keys)
        key=$3
        case "$key" in
          enter)
            if [ -s "$ST/swallow-left" ] && [ "$(cat "$ST/swallow-left")" -gt 0 ]; then
              n=$(($(cat "$ST/swallow-left") - 1))
              echo "$n" > "$ST/swallow-left"
              exit 0
            fi
            if [ -s "$ST/composer" ]; then
              { cat "$ST/submissions"; printf 'SUBMIT:%s\\n' "$(cat "$ST/composer")"; } > "$ST/submissions.new"
              mv "$ST/submissions.new" "$ST/submissions"
              : > "$ST/composer"
            fi
            ;;
          ctrl+u) : > "$ST/composer" ;;
        esac
        ;;
    esac
    ;;
  run)
    shift
    { cat "$ST/composer"; printf '%s' "$1"; } > "$ST/composer.new"
    mv "$ST/composer.new" "$ST/composer"
    if [ -s "$ST/composer" ]; then
      { cat "$ST/submissions"; printf 'SUBMIT:%s\\n' "$(cat "$ST/composer")"; } > "$ST/submissions.new"
      mv "$ST/submissions.new" "$ST/submissions"
      : > "$ST/composer"
    fi
    ;;
  ctl)
    sub=$1
    case "$sub" in
      carly) echo '{"ok":true}' ;;
      state) cat "$ST/ctl-state.json" ;;
    esac
    ;;
  process) cat "$ST/process.json" ;;
  rename|close|new) : ;;
  *) echo "fake tern: unknown $cmd" >&2 ;;
esac
"""


def fake_tern_state(tmp_path):
    state = tmp_path / "pane"
    state.mkdir()
    json.dump(
        {
            "sessions": [
                {
                    "id": "1",
                    "name": "FakeSession",
                    "tabs": [
                        {
                            "id": "3",
                            "name": "fm-fake-seed",
                            "blocks": [{"id": "2", "rows": 40, "live": True}],
                        }
                    ],
                }
            ]
        },
        (state / "ls.json").open("w"),
    )
    json.dump(
        {"block": "2", "text": "welcome to omp\n>"},
        (state / "capture.json").open("w"),
    )
    json.dump(
        {
            "ok": True,
            "carly": {
                "last_tool": {
                    "text": '→ [{"pane":"2","state":"idle","alive":true}]'
                }
            },
        },
        (state / "ctl-state.json").open("w"),
    )
    json.dump(
        {"foreground": {"name": "omp", "argv": ["omp"], "cwd": "/tmp"}},
        (state / "process.json").open("w"),
    )
    (state / "composer").write_text("")
    (state / "submissions").write_text("")
    return state


def run_bash(firstmate, tmp_path, body, state=None):
    script = tmp_path / "run.sh"
    script.write_text(body)
    script.chmod(0o755)
    env = dict(os.environ)
    env["PATH"] = f"{tmp_path}/bin:{env['PATH']}"
    env["FM_HOME"] = str(tmp_path / "home")
    env["HOME"] = str(tmp_path / "home")
    env["TMPDIR"] = str(tmp_path)
    env["FM_TERN_SESSION"] = "FakeSession"
    env["FM_BACKEND_TERN_SUBMIT_POLLS"] = "1"
    env["FM_BACKEND_TERN_SUBMIT_MIN_SLEEP"] = "0.05"
    if state is not None:
        env["FAKE_TERN_STATE"] = str(state)
    result = subprocess.run(["bash", str(script), str(firstmate)], env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout, result.stderr


def test_composer_holds_classes(firstmate, tmp_path):
    state = fake_tern_state(tmp_path)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "tern").write_text(FAKE_TERN)
    (tmp_path / "bin" / "tern").chmod(0o755)
    out, _ = run_bash(
        firstmate,
        tmp_path,
        """\
set -uo pipefail
source "$1/bin/fm-task-inbox-lib.sh"
line=$(fm_task_inbox_doorbell_line "$FAKE_TERN_STATE/demo.inbox/.probe")
[ -n "$line" ] || { echo "doorbell line empty" >&2; exit 1; }
holds() {  # <class> <composer-text>
  printf '%s' "$2" > "$FAKE_TERN_STATE/composer"
  if fm_task_inbox_composer_holds tern "1:2" "$line"; then
    echo "$1=held"
  else
    echo "$1=free"
  fi
}
holds empty ""
holds line "$line"
holds draft "I typed this myself"
holds words "Firstmate instruction waiting: list the mails please"
holds wrapped "$(printf '%s' "$line" | fold -s -w 60)"
""",
        state=state,
    )
    assert out.splitlines() == [
        # An empty composer holds no doorbell line.
        "empty=free",
        # The doorbell line alone: the ring and each quiet poll submit it.
        "line=held",
        # A text a person typed is never submitted or cleared.
        "draft=free",
        # A person's text that only contains the words of the doorbell.
        "words=free",
        # The line wrapped at a pane width of 60 columns still means our line.
        "wrapped=held",
    ]


def test_ring_submits_its_stuck_line_after_a_swallowed_enter(firstmate, tmp_path):
    state = fake_tern_state(tmp_path)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "tern").write_text(FAKE_TERN)
    (tmp_path / "bin" / "tern").chmod(0o755)
    out, err = run_bash(
        firstmate,
        tmp_path,
        """\
set -euo pipefail
source "$1/bin/fm-task-inbox-lib.sh"
dir="$FAKE_TERN_STATE/state"
mkdir -p "$dir/demo.inbox/handled"
rec=$(fm_task_inbox_write "$dir" demo "instruction one") || { echo write-failed >&2; exit 1; }
line=$(fm_task_inbox_doorbell_line "$rec")
# The fake pane swallows the ring's own submit Enter. Only the epilogue's
# Enter can land, so the submission below proves ring_finish did the work
# (pre-patch code would leave the line stuck in the composer).
echo 1 > "$FAKE_TERN_STATE/swallow-left"
fm_task_inbox_ring tern "1:2" "$rec"
rc=$?
[ "$rc" -eq 0 ] || { echo "ring rc=$rc" >&2; exit 1; }
subs=$(cat "$FAKE_TERN_STATE/submissions")
lines=$(printf '%s\\n' "$subs" | grep -c '^SUBMIT:')
[ "$lines" -eq 1 ] || { echo "submissions=$subs" >&2; exit 1; }
sub=${subs#SUBMIT:}
[ "$(printf '%s' "$sub" | tr -d '[:space:]')" = "$(printf '%s' "$line" | tr -d '[:space:]')" ] \
  || { echo "wrong submission: $subs" >&2; exit 1; }
[ ! -s "$FAKE_TERN_STATE/composer" ] || { echo "composer not empty" >&2; exit 1; }
echo RING-OK
""",
        state=state,
    )
    assert "RING-OK" in out
    assert "submitted a stuck doorbell line" in err


def test_ring_finish_leaves_foreign_or_empty_text_alone(firstmate, tmp_path):
    state = fake_tern_state(tmp_path)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "tern").write_text(FAKE_TERN)
    (tmp_path / "bin" / "tern").chmod(0o755)
    out, _ = run_bash(
        firstmate,
        tmp_path,
        """\
set -euo pipefail
source "$1/bin/fm-task-inbox-lib.sh"
dir="$FAKE_TERN_STATE/state"
mkdir -p "$dir/demo.inbox/handled"
rec=$(fm_task_inbox_write "$dir" demo "instruction two") || { echo write-failed >&2; exit 1; }
line=$(fm_task_inbox_doorbell_line "$rec")
# A person's draft: the epilogue must not press Enter and must not clear it.
printf '%s' "my half-typed draft" > "$FAKE_TERN_STATE/composer"
fm_task_inbox_ring_finish tern "1:2" "$rec" "$line"
rc=$?
[ "$rc" -eq 0 ] || { echo "finish rc=$rc" >&2; exit 1; }
[ "$(cat "$FAKE_TERN_STATE/composer")" = "my half-typed draft" ] \
  || { echo "composer changed" >&2; exit 1; }
[ ! -s "$FAKE_TERN_STATE/submissions" ] || { echo "submitted foreign draft" >&2; exit 1; }
# An empty composer: nothing to submit.
: > "$FAKE_TERN_STATE/composer"
fm_task_inbox_ring_finish tern "1:2" "$rec" "$line"
[ ! -s "$FAKE_TERN_STATE/submissions" ] || { echo "submitted on empty composer" >&2; exit 1; }
echo FOREIGN-OK
""",
        state=state,
    )
    assert "FOREIGN-OK" in out


def test_stuck_line_is_read_again_until_submitted(firstmate, tmp_path):
    """#1610: a doorbell line whose Enters are lost stays stamped until a read shows it gone."""
    state = fake_tern_state(tmp_path)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "tern").write_text(FAKE_TERN)
    (tmp_path / "bin" / "tern").chmod(0o755)
    out, _ = run_bash(
        firstmate,
        tmp_path,
        """\
set -uo pipefail
source "$1/bin/fm-task-inbox-lib.sh"
dir="$FAKE_TERN_STATE/state/demo.inbox"
mkdir -p "$dir/handled"
rec=$(fm_task_inbox_write "$FAKE_TERN_STATE/state" demo "instruction one")
line=$(fm_task_inbox_doorbell_line "$rec")
held() { [ -s "$FAKE_TERN_STATE/composer" ] && echo yes || echo no; }
stamp() { [ -f "$dir/.doorbell-sent" ] && echo yes || echo no; }
# 4 Enters are lost: every one the ring presses and at least one quiet poll's.
echo 4 > "$FAKE_TERN_STATE/swallow-left"
fm_task_inbox_ring tern "1:2" "$rec"
echo "ring held=$(held) stamp=$(stamp)"
codes=
for n in 1 2 3 4 5; do
  fm_task_inbox_stuck_poll tern "1:2" "$dir" "$line"
  codes="$codes $?"
  [ "$(stamp)" = yes ] || break
done
echo "polls:$codes held=$(held) stamp=$(stamp) lost-left=$(cat "$FAKE_TERN_STATE/swallow-left")"
echo "submissions=$(grep -c '^SUBMIT:' "$FAKE_TERN_STATE/submissions")"
""",
        state=state,
    )
    ring, polls, submissions = out.splitlines()
    assert ring == "ring held=yes stamp=yes"
    # Polls press Enter until one lands, then one more poll reads the line gone.
    assert polls.endswith("held=no stamp=no lost-left=0")
    assert set(polls.split(" held=")[0].removeprefix("polls:").split()) == {"0"}
    assert submissions == "submissions=1"


def test_stuck_line_reports_once_after_five_failed_polls(firstmate, tmp_path):
    """#1610: after 5 polls whose Enter is lost, the next poll returns 3 once, then stops."""
    state = fake_tern_state(tmp_path)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "tern").write_text(FAKE_TERN)
    (tmp_path / "bin" / "tern").chmod(0o755)
    out, _ = run_bash(
        firstmate,
        tmp_path,
        """\
set -uo pipefail
source "$1/bin/fm-task-inbox-lib.sh"
dir="$FAKE_TERN_STATE/state/demo.inbox"
mkdir -p "$dir/handled"
rec=$(fm_task_inbox_write "$FAKE_TERN_STATE/state" demo "instruction one")
line=$(fm_task_inbox_doorbell_line "$rec")
echo 99 > "$FAKE_TERN_STATE/swallow-left"
fm_task_inbox_ring tern "1:2" "$rec"
codes=
for n in 1 2 3 4 5 6 7; do
  fm_task_inbox_stuck_poll tern "1:2" "$dir" "$line"
  codes="$codes $?"
done
echo "codes:$codes"
echo "stamp=$([ -f "$dir/.doorbell-sent" ] && echo yes || echo no)"
echo "submissions=$(grep -c '^SUBMIT:' "$FAKE_TERN_STATE/submissions")"
echo "composer=$(cat "$FAKE_TERN_STATE/composer")"
""",
        state=state,
    )
    codes, stamp, submissions, composer = out.splitlines()
    assert codes == "codes: 0 0 0 0 0 3 0"
    assert stamp == "stamp=no"
    assert submissions == "submissions=0"
    # The report leaves the line where it is: nothing clears a composer.
    assert composer != "composer="
