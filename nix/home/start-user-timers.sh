#!/usr/bin/env bash
# Called after Home Manager has linked the current generation.
set -eu
# Only expand the fixed timer glob. Treat systemd output as data.
systemctl=$1
units=$2/.config/systemd/user
"$systemctl" --user daemon-reload || exit 0

# Only start a timer when systemd resolves both units to this generation.
# An enabled timer from another application, or a shadowing unit, stays untouched.
managed() {
  local fragment overrides file
  fragment=$("$systemctl" --user show --value --property=FragmentPath -- "$1") || return 1
  [[ -n "$fragment" && "$fragment" -ef "$units/$1" ]] || return 1
  overrides=$("$systemctl" --user show --value --property=DropInPaths -- "$1") || return 1
  [[ -n "$overrides" ]] || return 0
  local -a dropins=()
  read -r -a dropins <<< "$overrides"
  for file in "${dropins[@]}"; do
    [[ "$file" -ef "$units/$1.d/${file##*/}" ]] || return 1
  done
}

for link in "$units"/timers.target.wants/*.timer; do
  [[ -L "$link" ]] || continue
  timer=${link##*/}
  [[ "$timer" != *@* ]] || continue
  "$systemctl" --user is-enabled --quiet -- "$timer" || continue
  managed "$timer" || continue
  target=$("$systemctl" --user show --value --property=Unit -- "$timer") || continue
  [[ "$target" == "${timer%.timer}.service" ]] || continue
  managed "$target" || continue
  "$systemctl" --user start --no-block -- "$timer" || true
done
