#!/bin/sh
# Take over an Ansible-provisioned host in place with its fleet config (docs/agent-host-move.md#take-over-an-ansible-host-with-nix).
# Usage (as root, on an idle host): takeover.sh --flake <ref>#<host> --user <name>
# 1. Install Nix (bootstrap.sh --nix-only) and fetch the host's system and home configs from the cache (max-jobs 0).
# 2. Stop and disable each Ansible unit that the system config replaces.
# 3. Move each Ansible file the configs replace (/etc and the home) to /var/lib/crewship/ansible-backup/.
# 4. Switch system and home with bootstrap.sh (max-jobs 0).
# Undo: system-manager deactivate; cp -a the backup back; systemctl daemon-reload.
set -eu
flake='' user=''
while [ $# -gt 0 ]; do
  case $1 in
    --flake) flake=$2; shift 2 ;;
    --user) user=$2; shift 2 ;;
    *) echo "takeover: unknown argument $1" >&2; exit 2 ;;
  esac
done
[ -n "$flake" ] && [ -n "$user" ] || { echo "usage: takeover.sh --flake <ref>#<host> --user <name>" >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
ref=${flake%#*} host=${flake##*#}
home=$(getent passwd "$user" | cut -d: -f6)
[ -n "$home" ] || { echo "takeover: no account $user" >&2; exit 1; }
backup=/var/lib/crewship/ansible-backup
[ ! -e "$backup" ] || { echo "takeover: $backup exists; this host was taken over before" >&2; exit 1; }
install -d -m 700 "$backup"

"$here/bootstrap.sh" --flake "$flake" --user "$user" --nix-only
. /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh
out=$(nix build --max-jobs 0 --no-link --print-out-paths \
  "$ref#systemConfigs.$host" "$ref#homeConfigurations.\"$user@$host\".activationPackage")
sys=$(echo "$out" | sed -n 1p) act=$(echo "$out" | sed -n 2p)

# A path counts as Ansible's when it is there and is not already a link into the store or system-manager's /etc/static.
ansible() {
  [ -e "$1" ] || [ -L "$1" ] || return 1
  case $(readlink "$1") in /nix/store/* | /etc/static/*) return 1 ;; esac
}

for f in "$sys"/etc/systemd/system/*; do
  u=$(basename "$f")
  case $u in *.d | *.wants | *.requires) continue ;; esac
  if ansible "/etc/systemd/system/$u"; then systemctl disable --now "$u" || true; fi
done

# Ansible ran `systemctl disable`, so the moves below leave no unit enabled from a moved file.
(cd "$sys/etc" && find -L . -type f) | while read -r p; do
  p=${p#./}
  if ansible "/etc/$p"; then mkdir -p "$backup/etc/$(dirname "$p")" && mv "/etc/$p" "$backup/etc/$p"; fi
done
(cd "$act/home-files" && find -L . -type f) | while read -r p; do
  p=${p#./}
  if ansible "$home/$p"; then mkdir -p "$backup/home/$(dirname "$p")" && mv "$home/$p" "$backup/home/$p"; fi
done
systemctl daemon-reload
echo "takeover: moved $(find "$backup" -type f 2>/dev/null | wc -l) Ansible files to $backup"

"$here/bootstrap.sh" --flake "$flake" --user "$user"
