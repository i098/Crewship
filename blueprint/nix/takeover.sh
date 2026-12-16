#!/bin/sh
# Take over an Ansible-provisioned host in place with its fleet config (docs/agent-host-move.md#take-over-an-ansible-host-with-nix).
# Usage (as root, on an idle host): takeover.sh --flake <ref>#<host> --user <name> [--dry-run | --undo]
# --dry-run installs, disables and moves nothing: it prints the units it would disable and the files it would move.
# It needs Nix on the host already (bootstrap.sh --nix-only adds only Nix) to fetch the configs it compares.
# 1. Install Nix (bootstrap.sh --nix-only) and fetch the host's system and home configs from the cache (max-jobs 0).
# 2. Stop and disable each Ansible unit that the system config replaces (a slice is only disabled).
# 3. Move each Ansible file the configs replace (/etc and the home) to /var/lib/crewship/ansible-backup/.
# 4. Switch system and home with bootstrap.sh (max-jobs 0).
# --undo: system-manager deactivate, then each backed-up file goes back to its path (directories keep their owner);
# run `./ship.sh launch` after it to enable the Ansible units again.
set -eu
flake='' user='' dry='' undo=''
while [ $# -gt 0 ]; do
  case $1 in
    --flake) flake=$2; shift 2 ;;
    --user) user=$2; shift 2 ;;
    --dry-run) dry=1; shift ;;
    --undo) undo=1; shift ;;
    *) echo "takeover: unknown argument $1" >&2; exit 2 ;;
  esac
done
[ -n "$flake" ] && [ -n "$user" ] || { echo "usage: takeover.sh --flake <ref>#<host> --user <name> [--dry-run | --undo]" >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
ref=${flake%#*} host=${flake##*#}
home=$(getent passwd "$user" | cut -d: -f6)
[ -n "$home" ] || { echo "takeover: no account $user" >&2; exit 1; }
backup=/var/lib/crewship/ansible-backup
if [ -n "$undo" ]; then
  . /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh
  nix run "$ref#system-manager" -- deactivate
  (cd "$backup" && find . ! -type d) | while read -r p; do
    case $p in ./home/*) to=$home/${p#./home/} ;; *) to=/etc/${p#./etc/} ;; esac
    mkdir -p "$(dirname "$to")" && mv -f "$backup/$p" "$to"
  done
  latest_home_backup=$(find "$home/.local/state/crewship/pre-nix-backup" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | sort | tail -n 1 || true)
  if [ -n "$latest_home_backup" ]; then
    for rel in \
      ".local/share/crewship/imessage/node_modules" \
      "oss-fleet/browsers/obscura" \
      "oss-fleet/browsers/obscura-worker" \
      "oss-fleet/browsers/voxl"; do
      src_item="$latest_home_backup/$rel"
      dest="$home/$rel"
      if { [ -e "$src_item" ] || [ -L "$src_item" ]; } && [ ! -e "$dest" ] && [ ! -L "$dest" ]; then
        mkdir -p "$(dirname "$dest")" && mv "$src_item" "$dest"
      fi
    done
  fi
  [ ! -e /etc/nix/nix.conf.system-manager-backup ] || mv /etc/nix/nix.conf.system-manager-backup /etc/nix/nix.conf
  systemctl daemon-reload && systemctl restart nix-daemon && rm -rf "$backup"
  echo "takeover: undone; run ./ship.sh launch to enable the Ansible units again"
  exit 0
fi
[ ! -e "$backup" ] || { echo "takeover: $backup exists; this host was taken over before" >&2; exit 1; }
if [ -n "$dry" ]; then
  [ -d /nix/store ] || { echo "takeover: --dry-run needs Nix; run bootstrap.sh --flake $flake --user $user --nix-only first" >&2; exit 1; }
else
  "$here/bootstrap.sh" --flake "$flake" --user "$user" --nix-only
fi
. /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh
# The switch tools too, so every `max-jobs 0` step after this one only reads the store.
out=$(nix build --max-jobs 0 --no-link --print-out-paths "$ref#systemConfigs.$host" \
  "$ref#homeConfigurations.\"$user@$host\".activationPackage" "$ref#system-manager" "$ref#home-manager")
sys=$(echo "$out" | sed -n 1p) act=$(echo "$out" | sed -n 2p)
# Made only after the fetch, so a cache miss leaves the host as it was and a rerun works.
[ -n "$dry" ] || install -d -m 700 "$backup"

# A path counts as Ansible's when it is there and is not already a link into the store or system-manager's /etc/static.
ansible() {
  [ -e "$1" ] || [ -L "$1" ] || return 1
  case $(readlink "$1") in /nix/store/* | /etc/static/*) return 1 ;; esac
}
move() {
  if [ -n "$dry" ]; then echo "would move $1"; else mkdir -p "$(dirname "$2")" && mv "$1" "$2"; fi
}

# The /etc paths of the system config (system-manager's etcFiles.json; a source directory holds the full /etc path) and its units.
# nix/ stays: system-manager backs up nix.conf itself, and the switch reads it.
etc=$(python3 - "$sys" <<'EOF'
import json, os, sys
s = sys.argv[1]
for v in json.load(open(f"{s}/etcFiles/etcFiles.json"))["entries"].values():
    if not v["enable"] or v["target"].startswith("nix/"):
        continue
    if os.path.isdir(v["source"]):
        for root, _, files in os.walk(v["source"], followlinks=True):
            for f in files:
                print(os.path.relpath(os.path.join(root, f), v["source"]))
    else:
        print(v["target"])
for u in json.load(open(f"{s}/services/services.json")):
    print(f"systemd/system/{u}")
EOF
)

# A slice is disabled but not stopped: a stop kills every process in it (runner-up jobs in runnerup.slice).
# The daemon-reload below gives the live slice the limits of the Nix unit file.
echo "$etc" | sed -n 's|^systemd/system/\([^/]*\)$|\1|p' | while read -r u; do
  if ansible "/etc/systemd/system/$u"; then
    case $u in *.slice) now='' ;; *) now=--now ;; esac
    if [ -n "$dry" ]; then echo "would disable${now:+ $now} $u"; else systemctl disable $now "$u" || true; fi
  fi
done

# The loop above disabled them, so the moves below leave no unit enabled from a moved file.
echo "$etc" | sort -u | while read -r p; do
  if ansible "/etc/$p"; then move "/etc/$p" "$backup/etc/$p"; fi
done
(cd "$act/home-files" && find -L . -type f) | while read -r p; do
  p=${p#./}
  if ansible "$home/$p"; then move "$home/$p" "$backup/home/$p"; fi
done
[ -z "$dry" ] || exit 0
systemctl daemon-reload
echo "takeover: moved $(find "$backup" -type f 2>/dev/null | wc -l) Ansible files to $backup"

"$here/bootstrap.sh" --flake "$flake" --user "$user"
