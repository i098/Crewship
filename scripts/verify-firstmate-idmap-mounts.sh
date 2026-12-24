#!/usr/bin/env bash
# Repeatable disposable verification script for Firstmate ID-mapped bind mounts.
# Never touches /home/administrator/Dev/firstmate or /srv/crew-worktrees/agent-firstmate.
#
# Usage:
#   sudo bash scripts/verify-firstmate-idmap-mounts.sh [--three-only] [--break-checks] [--work-dir DIR]
#
# Verifies on the host (systemd 259, real agent 999:986 and administrator 1000:1000):
#   1. systemd 259 / util-linux X-mount.idmap literal-space syntax succeeds while \040 fails.
#   2. Cross-account read/write across 999:986 <-> 1000:1000 with mktemp+mv and umask 077.
#   3. Concurrent SQLite WAL locking across agent (backing dir) and administrator (mount).
#   4. Crew-side noexec blocking direct execution of a 0755 script.
#   5. nosymfollow blocking an agent-planted symlink to a disposable administrator-owned file.
#   6. crewship-db and crewship-firstmate-checkout compatibility with mounted subdirs.
#   7. Unmounted /usr/bin/mountpoint -q refusal (ExecStartPre guard).
#   8. /proc hidepid=2 dead-man detection via blueprint/maintenance/fm-main-dead-man-switch.
#   9. Optional --break-checks confirming guards fail when each protection is deliberately removed.
#
# All disposable mounts and directories are cleaned up automatically on exit.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEAD_MAN_SCRIPT="$REPO_ROOT/blueprint/maintenance/fm-main-dead-man-switch"

AGENT_USER="${AGENT_USER:-agent}"
CREW_USER="${CREW_USER:-administrator}"
THREE_ONLY=0
BREAK_CHECKS=0
WORK_DIR=""
MOUNTED=()
BG_PIDS=()
PASS_COUNT=0

while [ "$#" -gt 0 ]; do
  case "$1" in
    --three-only) THREE_ONLY=1; shift ;;
    --break-checks) BREAK_CHECKS=1; shift ;;
    --work-dir) WORK_DIR="$2"; shift 2 ;;
    -h|--help)
      sed -n '2,20p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      exit 2
      ;;
  esac
done

if [ "$(id -u)" -ne 0 ]; then
  echo "This script must run as root (use sudo) to create and clean up disposable ID-mapped bind mounts." >&2
  exit 2
fi

if [ "$THREE_ONLY" -eq 1 ]; then
  SHARED_DIRS=(state config data)
else
  SHARED_DIRS=(state config data projects)
fi

AGENT_UID="$(id -u "$AGENT_USER")"
AGENT_GID="$(id -g "$AGENT_USER")"
CREW_UID="$(id -u "$CREW_USER")"
CREW_GID="$(id -g "$CREW_USER")"

MOUNT_OPTS="bind,nosuid,nodev,noexec,noatime,nosymfollow,X-mount.idmap=u:${AGENT_UID}:${CREW_UID}:1 g:${AGENT_GID}:${CREW_GID}:1"

if [ -z "$WORK_DIR" ]; then
  WORK_DIR="$(mktemp -d /tmp/crewship-idmap-verify-XXXXXX)"
else
  mkdir -p "$WORK_DIR"
fi
chmod 0755 "$WORK_DIR"

BACKING="$WORK_DIR/backing"
CREW_FM="$WORK_DIR/crew-firstmate"
BREAK_MNT="$WORK_DIR/break-mount"
UNMOUNTED_DIR="$WORK_DIR/unmounted"
SENTINEL="$WORK_DIR/admin-sentinel.txt"

cleanup() {
  local rc=$?
  set +e
  for pid in "${BG_PIDS[@]:-}"; do
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null
      wait "$pid" 2>/dev/null || true
    fi
  done
  for ((i=${#MOUNTED[@]}-1; i>=0; i--)); do
    mnt="${MOUNTED[$i]}"
    if mountpoint -q -- "$mnt" 2>/dev/null; then
      umount "$mnt" || umount -l "$mnt" || true
    fi
  done
  rm -rf "$WORK_DIR"
  if [ "$rc" -eq 0 ]; then
    echo "CLEANUP: removed all disposable mounts and $WORK_DIR"
  else
    echo "CLEANUP: attempted teardown after failure (rc=$rc) for $WORK_DIR" >&2
  fi
  exit "$rc"
}
trap cleanup EXIT

pass() {
  PASS_COUNT=$((PASS_COUNT + 1))
  echo "PASS: $1"
}

fail() {
  echo "FAIL: $1" >&2
  exit 1
}

mount_idmap() {
  local src="$1"
  local dst="$2"
  local opts="$3"
  mount -o "$opts" "$src" "$dst"
  MOUNTED+=("$dst")
}

echo "INFO: work_dir=$WORK_DIR dirs=${SHARED_DIRS[*]} agent=${AGENT_UID}:${AGENT_GID} crew=${CREW_UID}:${CREW_GID}"
echo "INFO: systemd=$(systemctl --version | head -n 1)"

mkdir -p "$BACKING" "$CREW_FM" "$UNMOUNTED_DIR" "$BREAK_MNT"
chown 0:0 "$BACKING" "$WORK_DIR"
chmod 0755 "$BACKING"
chown "${CREW_UID}:${CREW_GID}" "$CREW_FM" "$UNMOUNTED_DIR"
chmod 0700 "$CREW_FM" "$UNMOUNTED_DIR"

for d in "${SHARED_DIRS[@]}"; do
  mkdir -p "$BACKING/$d" "$CREW_FM/$d"
  chown "${AGENT_UID}:${AGENT_GID}" "$BACKING/$d"
  chmod 0700 "$BACKING/$d"
  chown "${CREW_UID}:${CREW_GID}" "$CREW_FM/$d"
  chmod 0700 "$CREW_FM/$d"
done

# 1. Verify escaped \040 syntax fails on systemd 259 / util-linux while literal space succeeds.
escaped_opts="bind,nosuid,nodev,noexec,noatime,nosymfollow,X-mount.idmap=u:${AGENT_UID}:${CREW_UID}:1\\040g:${AGENT_GID}:${CREW_GID}:1"
if mount -o "$escaped_opts" "$BACKING/state" "$BREAK_MNT" 2>"$WORK_DIR/escaped.err"; then
  umount "$BREAK_MNT" || true
  fail "escaped \\040 X-mount.idmap unexpectedly succeeded"
else
  pass "escaped \\040 X-mount.idmap rejected ($(tr '\n' ' ' < "$WORK_DIR/escaped.err" | sed 's/ *$//'))"
fi

# Mount all shared subdirs with exact CREW-254 options.
for d in "${SHARED_DIRS[@]}"; do
  mount_idmap "$BACKING/$d" "$CREW_FM/$d" "$MOUNT_OPTS"
  opts_out="$(findmnt -n -o OPTIONS --target "$CREW_FM/$d")"
  for flag in nosuid nodev noexec noatime nosymfollow idmapped; do
    if [[ "$opts_out" != *"$flag"* ]]; then
      fail "$d missing mount option '$flag' in '$opts_out'"
    fi
  done
done
pass "mounted ${#SHARED_DIRS[@]} shared subdirs with literal-space X-mount.idmap and hardened flags"

# 2. Cross-account read/write with mktemp+mv and umask 077 on every shared subdir.
for d in "${SHARED_DIRS[@]}"; do
  # agent creates file with umask 077 + mktemp + mv
  runuser -u "$AGENT_USER" -- env DIR="$BACKING/$d" bash -euo pipefail -c '
    umask 077
    tmp="$(mktemp "$DIR/.from-agent.XXXXXX")"
    printf "agent-payload-%s\n" "$(basename "$DIR")" > "$tmp"
    mv "$tmp" "$DIR/shared.txt"
  '
  mode_crew="$(stat -c '%u:%g:%a' "$CREW_FM/$d/shared.txt")"
  [ "$mode_crew" = "${CREW_UID}:${CREW_GID}:600" ] || fail "$d crew view expected ${CREW_UID}:${CREW_GID}:600, got $mode_crew"
  got_crew="$(runuser -u "$CREW_USER" -- cat "$CREW_FM/$d/shared.txt")"
  [ "$got_crew" = "agent-payload-$d" ] || fail "$d crew read mismatch: $got_crew"

  # administrator replaces file with umask 077 + mktemp + mv
  runuser -u "$CREW_USER" -- env DIR="$CREW_FM/$d" bash -euo pipefail -c '
    umask 077
    tmp="$(mktemp "$DIR/.from-crew.XXXXXX")"
    printf "crew-payload-%s\n" "$(basename "$DIR")" > "$tmp"
    mv "$tmp" "$DIR/shared.txt"
  '
  mode_agent="$(stat -c '%u:%g:%a' "$BACKING/$d/shared.txt")"
  [ "$mode_agent" = "${AGENT_UID}:${AGENT_GID}:600" ] || fail "$d agent view expected ${AGENT_UID}:${AGENT_GID}:600, got $mode_agent"
  got_agent="$(runuser -u "$AGENT_USER" -- cat "$BACKING/$d/shared.txt")"
  [ "$got_agent" = "crew-payload-$d" ] || fail "$d agent read mismatch: $got_agent"
done
pass "cross-account mktemp+mv umask 077 read/write preserved 0600 and UID/GID mapping on ${SHARED_DIRS[*]}"

# 3. Concurrent SQLite WAL locking across agent (backing) and administrator (mount).
DB_AGENT="$BACKING/state/concurrent.sqlite3"
DB_CREW="$CREW_FM/state/concurrent.sqlite3"
runuser -u "$AGENT_USER" -- python3 - "$DB_AGENT" <<'PY'
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
conn.execute("PRAGMA journal_mode=WAL;")
conn.execute("CREATE TABLE events (writer TEXT, seq INTEGER);")
conn.commit()
conn.close()
PY

runuser -u "$AGENT_USER" -- python3 - "$DB_AGENT" <<'PY' &
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1], timeout=10.0)
conn.execute("PRAGMA busy_timeout=5000;")
for i in range(100):
    conn.execute("INSERT INTO events (writer, seq) VALUES ('agent', ?);", (i,))
    conn.commit()
conn.close()
PY
p_agent=$!

runuser -u "$CREW_USER" -- python3 - "$DB_CREW" <<'PY' &
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1], timeout=10.0)
conn.execute("PRAGMA busy_timeout=5000;")
for i in range(100):
    conn.execute("INSERT INTO events (writer, seq) VALUES ('crew', ?);", (i,))
    conn.commit()
conn.close()
PY
p_crew=$!

wait "$p_agent" || fail "agent SQLite WAL writer failed"
wait "$p_crew" || fail "crew SQLite WAL writer failed"
wal_check="$(runuser -u "$CREW_USER" -- python3 - "$DB_CREW" <<'PY'
import sqlite3, sys
conn = sqlite3.connect(sys.argv[1])
ic = conn.execute("PRAGMA integrity_check;").fetchone()[0]
total = conn.execute("SELECT COUNT(*) FROM events;").fetchone()[0]
by_writer = dict(conn.execute("SELECT writer, COUNT(*) FROM events GROUP BY writer;").fetchall())
print(f"{ic}:{total}:{by_writer.get('agent',0)}:{by_writer.get('crew',0)}")
conn.close()
PY
)"
[ "$wal_check" = "ok:200:100:100" ] || fail "SQLite WAL result mismatch: $wal_check"
pass "concurrent SQLite WAL locking passed (integrity=ok, 100 agent + 100 crew rows)"

# 4. Crew-side noexec blocks direct execution.
runuser -u "$AGENT_USER" -- bash -euo pipefail -c "
  printf '#!/bin/sh\necho executed\n' > '$BACKING/state/probe.sh'
  chmod 0755 '$BACKING/state/probe.sh'
"
if runuser -u "$CREW_USER" -- "$CREW_FM/state/probe.sh" >/dev/null 2>&1; then
  fail "noexec failed to block direct execution of $CREW_FM/state/probe.sh"
else
  pass "crew-side noexec blocked direct execution of 0755 script"
fi

# 5. nosymfollow blocks agent-planted symlink to disposable administrator-owned file.
printf 'disposable-admin-secret-marker\n' > "$SENTINEL"
chown "${CREW_UID}:${CREW_GID}" "$SENTINEL"
chmod 0600 "$SENTINEL"
runuser -u "$AGENT_USER" -- ln -s "$SENTINEL" "$BACKING/state/escape-link"
if runuser -u "$CREW_USER" -- cat "$CREW_FM/state/escape-link" >/dev/null 2>&1; then
  fail "nosymfollow failed to block crew read through agent-planted symlink"
else
  pass "nosymfollow blocked crew read through agent-planted symlink to administrator file"
fi

# 6. crewship-db and crewship-firstmate-checkout compatibility.
if [ "$THREE_ONLY" -eq 0 ]; then
  runuser -u "$CREW_USER" -- python3 - "$CREW_FM/projects/sample-app" <<'PY'
import os, pathlib, sqlite3, sys
proj = pathlib.Path(sys.argv[1])
proj.mkdir(parents=True, exist_ok=True)
db = proj / "crewship-compat.sqlite3"
conn = sqlite3.connect(db)
conn.execute("PRAGMA journal_mode=WAL;")
conn.execute("CREATE TABLE t (k TEXT PRIMARY KEY);")
conn.execute("INSERT INTO t (k) VALUES ('ok');")
conn.commit()
assert conn.execute("SELECT k FROM t;").fetchone()[0] == "ok"
conn.close()
assert os.stat(db).st_uid == os.getuid()
PY
  pass "crewship-db-style SQLite WAL access across mounted projects/ succeeded"
fi

runuser -u "$CREW_USER" -- env DEST="$CREW_FM" bash -euo pipefail -c '
  git -C "$DEST" init -q -b main
  git -C "$DEST" config user.name "Verify"
  git -C "$DEST" config user.email "verify@example.invalid"
  printf "hello\n" > "$DEST/README.md"
  git -C "$DEST" add README.md
  git -C "$DEST" commit -q -m "init"
  git -C "$DEST" status --porcelain >/dev/null
'
[ -f "$CREW_FM/state/shared.txt" ] || fail "git checkout simulation disturbed mounted state/shared.txt"
pass "crewship-firstmate-checkout git init/commit/status preserved mounted subdirs"

# 7. Unmounted ExecStartPre=/usr/bin/mountpoint -q refusal.
if /usr/bin/mountpoint -q -- "$UNMOUNTED_DIR"; then
  fail "mountpoint -q unexpectedly succeeded on unmounted directory"
fi
for d in "${SHARED_DIRS[@]}"; do
  /usr/bin/mountpoint -q -- "$CREW_FM/$d" || fail "mountpoint -q failed on mounted $CREW_FM/$d"
done
pass "mountpoint -q refused unmounted directory and accepted all mounted subdirs"

# 8. hidepid=2 dead-man detection with real agent-owned PID.
runuser -u "$AGENT_USER" -- sleep 60 &
agent_sleep_pid=$!
BG_PIDS+=("$agent_sleep_pid")
sleep 0.2
# Verify /proc hidepid=2 returns EPERM for administrator kill -0 on live agent PID.
kill_err="$(runuser -u "$CREW_USER" -- bash -c "LC_ALL=C kill -0 $agent_sleep_pid 2>&1" || true)"
[[ "$kill_err" == *"Operation not permitted"* ]] || fail "expected hidepid=2 EPERM from kill -0, got: '$kill_err'"

DM_STATE="$WORK_DIR/dm-state"
mkdir -p "$DM_STATE"
chown "${CREW_UID}:${CREW_GID}" "$DM_STATE"
printf '%s\n' "$agent_sleep_pid" > "$CREW_FM/state/.lock"
chown "${AGENT_UID}:${AGENT_GID}" "$BACKING/state/.lock"
touch -d '30 minutes ago' "$BACKING/state/.last-watcher-beat"
chown "${AGENT_UID}:${AGENT_GID}" "$BACKING/state/.last-watcher-beat"

runuser -u "$CREW_USER" -- env \
  FM_HOME="$CREW_FM" \
  STATE_DIR="$DM_STATE" \
  MODE=dry \
  BEAT_MIN=5 \
  "$DEAD_MAN_SCRIPT" >"$WORK_DIR/dm-live.out" 2>&1
[ -f "$DM_STATE/watcher-silent" ] || \
  fail "dead-man switch did not detect live agent PID under hidepid=2 (out=$(cat "$WORK_DIR/dm-live.out"))"

kill "$agent_sleep_pid" 2>/dev/null || true
wait "$agent_sleep_pid" 2>/dev/null || true
runuser -u "$CREW_USER" -- env \
  FM_HOME="$CREW_FM" \
  STATE_DIR="$DM_STATE" \
  MODE=dry \
  BEAT_MIN=5 \
  "$DEAD_MAN_SCRIPT" >"$WORK_DIR/dm-dead.out" 2>&1
[ ! -f "$DM_STATE/watcher-silent" ] || fail "dead-man switch kept watcher-silent after agent PID exited"
pass "hidepid=2 dead-man detection triggered on live agent PID (EPERM) and cleared after exit"

# 9. Break checks (confirm each guard catches the missing protection).
if [ "$BREAK_CHECKS" -eq 1 ]; then
  # Break 1: mount without noexec allows direct execution.
  mount_idmap "$BACKING/state" "$BREAK_MNT" "bind,nosuid,nodev,noatime,nosymfollow,X-mount.idmap=u:${AGENT_UID}:${CREW_UID}:1 g:${AGENT_GID}:${CREW_GID}:1"
  out="$(runuser -u "$CREW_USER" -- "$BREAK_MNT/probe.sh")"
  [ "$out" = "executed" ] || fail "break check: removing noexec did not allow execution"
  umount "$BREAK_MNT"
  pass "break check: mount without noexec allowed execution (proves noexec test catches break)"

  # Break 2: mount without nosymfollow allows reading through symlink.
  mount_idmap "$BACKING/state" "$BREAK_MNT" "bind,nosuid,nodev,noexec,noatime,X-mount.idmap=u:${AGENT_UID}:${CREW_UID}:1 g:${AGENT_GID}:${CREW_GID}:1"
  out="$(runuser -u "$CREW_USER" -- cat "$BREAK_MNT/escape-link")"
  [ "$out" = "disposable-admin-secret-marker" ] || fail "break check: removing nosymfollow did not allow symlink read"
  umount "$BREAK_MNT"
  pass "break check: mount without nosymfollow allowed symlink read (proves nosymfollow test catches break)"

  # Break 3: invalid PID in state/.lock does not trigger watcher-silent.
  printf 'not-a-pid\n' > "$BACKING/state/.lock"
  chown "${AGENT_UID}:${AGENT_GID}" "$BACKING/state/.lock"
  runuser -u "$CREW_USER" -- env \
    FM_HOME="$CREW_FM" \
    STATE_DIR="$DM_STATE" \
    MODE=dry \
    BEAT_MIN=5 \
    "$DEAD_MAN_SCRIPT" >"$WORK_DIR/dm-badpid.out" 2>&1
  [ ! -f "$DM_STATE/watcher-silent" ] || fail "break check: invalid PID triggered watcher-silent"
  pass "break check: invalid PID did not trigger watcher-silent (proves PID validation)"
fi

echo "SUMMARY: ${PASS_COUNT} checks passed."
