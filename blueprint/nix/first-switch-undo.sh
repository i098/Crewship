#!/bin/sh
# Undo a host's first switch, one with no system-manager or Home Manager generation before it, so there is no
# generation to roll back to (docs/agent-host-move.md#undo-a-first-switch). bootstrap.sh runs it when that switch or
# its verify fails, and its timer runs it when bootstrap.sh dies before the verify passes.
# Usage (as root): first-switch-undo.sh --user <name> [--save | --keep]
# --save, before the switch: keep what the undo needs. --keep, after a verify that passed: delete it.
set -eu
user='' mode=undo
while [ $# -gt 0 ]; do
  case $1 in
    --user) user=$2; shift 2 ;;
    --save) mode=save; shift ;;
    --keep) mode=keep; shift ;;
    *) echo "first-switch-undo: unknown argument $1" >&2; exit 2 ;;
  esac
done
[ -n "$user" ] || { echo "usage: first-switch-undo.sh --user <name>" >&2; exit 2; }
P=${CREWSHIP_BOOTSTRAP_SYSTEM_PROFILE:-/nix/var/nix/profiles/system-manager-profiles/system-manager}
state=${CREWSHIP_FIRST_SWITCH_STATE:-/var/lib/crewship/first-switch}
etc=${CREWSHIP_BOOTSTRAP_ETC:-/etc}
nix_daemon_sh=${CREWSHIP_BOOTSTRAP_NIX_PROFILE:-/nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh}
home_dir=$(getent passwd "$user" | cut -d: -f6)
# Folders whose content changes on its own while the account works; the undo leaves them alone.
skip='( -path */.cache -o -path */.local/state/crewship -o -path */.local/state/nix -o -path */.local/state/home-manager -o -path */Dev ) -prune'

if [ "$mode" = keep ]; then rm -rf "$state"; exit 0; fi
if [ "$mode" = save ]; then
  # deactivate leaves the folders that the switch made; the undo removes each one that is still empty.
  new_dirs=''
  [ -d "$etc/crewship" ] || new_dirs="$etc/crewship"
  [ -d "$(dirname "$state")" ] || new_dirs="$new_dirs $(dirname "$state")"
  mkdir -p "$state"
  printf '%s\n' $new_dirs > "$state/new-dirs"
  # deactivate locks every account the config declared, so the account files from before go back after it.
  for f in passwd group shadow gshadow; do [ ! -e "$etc/$f" ] || cp -p "$etc/$f" "$state/$f"; done
  # A home from before this run stays: the undo then removes only the system switch. Otherwise the undo deletes what
  # the switch added beside its links (files the activation writes, ~/.nix-profile), so it keeps a list of what is there.
  # An account that the switch creates (a root install, install.sh --user) has no home yet: its list holds no path,
  # so the undo deletes what the switch put in that home.
  if [ -z "$home_dir" ]; then printf '%s\n' "$skip" > "$state/home-paths"
  elif [ -e "$home_dir/.local/state/nix/profiles/home-manager" ]; then : > "$state/home-kept"; else
    { printf '%s\n' "$skip"; set -f; find "$home_dir" -xdev $skip -o -print; set +f; } > "$state/home-paths"
  fi
  exit 0
fi
[ -d "$state" ] || { echo "first-switch-undo: no $state; run --save before the first switch" >&2; exit 1; }

# Home first, while the account's passwd entry is still the switched one.
home_gen=$(readlink -f "$home_dir/.local/state/nix/profiles/home-manager" 2>/dev/null || true)
if [ ! -e "$state/home-kept" ] && [ -n "$home_gen" ] && [ -d "$home_gen/home-files" ]; then
  # The user-environment that `nix-env -e` builds never comes from a cache, so it gets one local job.
  # Root reads the scripts and the account runs them from stdin: the account cannot open root's clone.
  sudo -u "$user" -H sh -c '. "$1" && export NIX_CONFIG="max-jobs = 1" && exec sh -s "$2" "$3" "$4"' \
    sh "$nix_daemon_sh" "$home_gen" "$home_dir" "$state/home-paths" < "$(dirname "$0")/../maintenance/crewship-home-first-undo"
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
# A takeover's first switch: after deactivate, so the Ansible files go back to paths no managed file holds.
sh "$(dirname "$0")/ansible-restore.sh" --user "$user"
systemctl daemon-reload
systemctl restart nix-daemon
dirs=$(cat "$state/new-dirs" 2>/dev/null || true)
rm -rf "$state"
# takeover.sh makes /var/lib/crewship for its backup before --save runs, so --save cannot list it as new.
for d in $dirs "$(dirname "$state")"; do rmdir "$d" 2>/dev/null || true; done
echo "first-switch-undo: done"
