#!/bin/sh
# Undo a host's first switch, one with no system-manager or Home Manager generation before it, so there is no
# generation to roll back to (docs/agent-host-move.md#undo-a-first-switch). bootstrap.sh runs it when that switch or
# its verify fails, and its timer runs it when bootstrap.sh dies before the verify passes.
# Usage (as root): first-switch-undo.sh --user <name>
set -eu
user=''
while [ $# -gt 0 ]; do
  case $1 in
    --user) user=$2; shift 2 ;;
    *) echo "first-switch-undo: unknown argument $1" >&2; exit 2 ;;
  esac
done
[ -n "$user" ] || { echo "usage: first-switch-undo.sh --user <name>" >&2; exit 2; }
P=${CREWSHIP_BOOTSTRAP_SYSTEM_PROFILE:-/nix/var/nix/profiles/system-manager-profiles/system-manager}
state=${CREWSHIP_FIRST_SWITCH_STATE:-/var/lib/crewship/first-switch}
etc=${CREWSHIP_BOOTSTRAP_ETC:-/etc}
nix_daemon_sh=${CREWSHIP_BOOTSTRAP_NIX_PROFILE:-/nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh}
[ -d "$state" ] || { echo "first-switch-undo: no $state; bootstrap.sh saves it before a first switch" >&2; exit 1; }
home_dir=$(getent passwd "$user" | cut -d: -f6)

# Home first, while the account's passwd entry is still the switched one.
home_gen=$(readlink -f "$home_dir/.local/state/nix/profiles/home-manager" 2>/dev/null || true)
if [ ! -e "$state/home-kept" ] && [ -n "$home_gen" ] && [ -d "$home_gen/home-files" ]; then
  # The user-environment that `nix-env -e` builds never comes from a cache, so it gets one local job.
  # Root reads the scripts and the account runs them from stdin: the account cannot open root's clone.
  sudo -u "$user" -H sh -c '. "$1" && export NIX_CONFIG="max-jobs = 1" && exec sh -s "$2" "$3"' \
    sh "$nix_daemon_sh" "$home_gen" "$home_dir" < "$(dirname "$0")/../maintenance/crewship-home-first-undo"
  sudo -u "$user" -H sh -s "$home_dir" undo < "$(dirname "$0")/../maintenance/crewship-restore-pre-nix-paths"
fi

if [ -e "$P" ] || [ -L "$P" ]; then
  # deactivate takes nftables off the system profile, so the release after it uses the nft from before.
  if [ -e /run/system-manager/sw/bin/nft ]; then
    CREWSHIP_NFT_BIN=$(readlink -f /run/system-manager/sw/bin/nft)
    export CREWSHIP_NFT_BIN
  fi
  # deactivate removes the managed /etc files, puts back each .system-manager-backup (nix.conf) and stops the units.
  "$P/bin/deactivate"
  rm -f "$P" "$P"-*-link
  sh "$(dirname "$0")/../maintenance/crewship-firewall-release" --if-unmanaged || echo "first-switch-undo: firewall release failed" >&2
fi
# deactivate locks every account the config declared (root and the crew account too), so the account files go back
# to their state from before the switch after it.
for f in passwd group shadow gshadow; do
  [ ! -e "$state/$f" ] || cp -p "$state/$f" "$etc/$f"
done
systemctl daemon-reload
systemctl restart nix-daemon
rm -rf "$state"
echo "first-switch-undo: done"
