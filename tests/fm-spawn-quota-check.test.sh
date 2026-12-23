#!/usr/bin/env bash
# Quota headroom gate tests for bin/fm-spawn.sh (patch 0008): an exhausted
# provider defers the spawn with exit 75 and no launch, a chain model with
# quota lets the spawn continue, and a missing quota-axi never stops a spawn.
set -u

CHECKOUT=${1:-}
[ -n "$CHECKOUT" ] || { echo "usage: $0 <firstmate-checkout>" >&2; exit 2; }
. "$CHECKOUT/tests/fixtures.sh"

LAB=$(fm_test_tmproot fm-spawn-quota-check) || exit 1
HOME_DIR="$LAB/home"
PROJ="$LAB/proj"
mkdir -p "$HOME_DIR/state" "$HOME_DIR/data" "$HOME_DIR/projects" "$HOME_DIR/config" "$PROJ"

OMP_CFG="$LAB/omp.yml"
cat > "$OMP_CFG" <<'YAML'
retry:
  fallbackChains:
    anthropic/claude-sonnet-5-5:
    - openai-codex/gpt-6-luna
YAML

fakebin=$(fm_test_make_spawn_fakebin "$LAB")
# A second fakebin without a quota-axi at all: bash's `command -v` reports a
# non-executable file, so a shadow stub would not behave like an absent tool.
fakebin_noquota=$(fm_test_make_spawn_fakebin "$LAB/noquota")

write_snapshot() {
  local ce=$1 xe=$2 claude codex
  if [ "$ce" = 1 ]; then
    claude='{"provider":"claude","windows":[],"quotaSemantics":{"status":"known","effectiveAvailability":[{"scope":"all_models","status":"known","effectivePercentRemaining":0,"runway":{"status":"exhausted_now"}}]}}'
  else
    claude='{"provider":"claude","windows":[],"quotaSemantics":{"status":"known","effectiveAvailability":[{"scope":"all_models","status":"known","effectivePercentRemaining":60,"runway":{"status":"through_reset"}}]}}'
  fi
  if [ "$xe" = 1 ]; then
    codex='{"provider":"codex","windows":[],"quotaSemantics":{"status":"known","effectiveAvailability":[{"scope":"all_models","status":"known","effectivePercentRemaining":0,"runway":{"status":"exhausted_now"}}]}}'
  else
    codex='{"provider":"codex","windows":[],"quotaSemantics":{"status":"known","effectiveAvailability":[{"scope":"all_models","status":"known","effectivePercentRemaining":50,"runway":{"status":"through_reset"}}]}}'
  fi
  printf '{"generatedAt":"2030-01-01T00:00:00Z","schemaVersion":5,"providers":[%s,%s]}\n' "$claude" "$codex" > "$LAB/snapshot.json"
}

cat > "$fakebin/quota-axi" <<'SH'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "${FM_FAKE_QUOTA_CALLS:?}"
cat "${FM_FAKE_QUOTA_SNAPSHOT:?}"
SH
chmod +x "$fakebin/quota-axi"

fails=0
check() { # <name> <expected> <actual>
  if [ "$2" = "$3" ]; then echo "ok - $1"; else echo "not ok - $1 (want '$2', got '$3')"; fails=$((fails + 1)); fi
}
expect_grep() { # <name> <pattern> <text>
  if printf '%s\n' "$3" | grep -qe "$2"; then echo "ok - $1"; else echo "not ok - $1"; fails=$((fails + 1)); fi
}
refute_grep() { # <name> <pattern> <text>
  if printf '%s\n' "$3" | grep -qe "$2"; then echo "not ok - $1"; fails=$((fails + 1)); else echo "ok - $1"; fi
}
run_spawn() {
  local fb=${1:-$fakebin}
  export FM_OMP_CONFIG="$OMP_CFG" FM_FAKE_QUOTA_CALLS="$LAB/calls" FM_FAKE_QUOTA_SNAPSHOT="$LAB/snapshot.json"
  export PATH="$fb:${CREWSHIP_HOST_PATH:?run me from tests/test_firstmate_patches.py}"
  : > "$LAB/calls"
  fm_test_run_spawn "$HOME_DIR" "$PROJ" "$fb" t1 "$PROJ" \
    --mode direct-PR --yolo off --harness omp \
    --model anthropic/claude-sonnet-5-5
}

write_snapshot 1 1
out=$(run_spawn); rc=$?
check "exhausted claude and codex defer with exit 75" 75 "$rc"
expect_grep "deferral names both candidates" "deferred: quota headroom is exhausted for anthropic/claude-sonnet-5-5,openai-codex/gpt-6-luna" "$out"
refute_grep "no launch after deferral" "launching with" "$out"
expect_grep "quota-axi is called with --max-age 10m" "max-age 10m" "$(cat "$LAB/calls")"

write_snapshot 1 0
out=$(run_spawn); rc=$?
check "chain candidate with quota lets the spawn continue" 1 "$rc"
expect_grep "notice names the chosen chain candidate" "notice: quota headroom ok; launching with openai-codex/gpt-6-luna" "$out"
refute_grep "no deferral when the chain has quota" "deferred:" "$out"

out=$(run_spawn "$fakebin_noquota"); rc=$?
check "a missing quota-axi never stops a spawn" 1 "$rc"
expect_grep "notice printed when quota-axi is absent" "notice: quota-axi is not on the PATH" "$out"
[ ! -s "$LAB/calls" ] && echo "ok - quota-axi was not invoked" || { echo "not ok - quota-axi was invoked"; fails=$((fails + 1)); }

[ "$fails" -eq 0 ]
