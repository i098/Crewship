#!/bin/sh
# Put back what takeover.sh moved aside: each file in its backup goes back to its path (directories keep their owner),
# and each Ansible unit it disabled is enabled again. takeover.sh --undo and first-switch-undo.sh run it after the
# switched config is gone, so a failed takeover leaves no backup behind for takeover.sh to refuse a rerun on.
# Usage (as root): ansible-restore.sh --user <name>
set -eu
[ "${1:-}" = --user ] && [ -n "${2:-}" ] || { echo "usage: ansible-restore.sh --user <name>" >&2; exit 2; }
backup=${CREWSHIP_TAKEOVER_BACKUP:-/var/lib/crewship/ansible-backup}
etc=${CREWSHIP_BOOTSTRAP_ETC:-/etc}
[ -d "$backup" ] || exit 0
home=$(getent passwd "$2" | cut -d: -f6)
units=$(cat "$backup.units" 2>/dev/null || true)
(cd "$backup" && find . ! -type d) | while read -r p; do
  case $p in ./home/*) to=$home/${p#./home/} ;; *) to=$etc/${p#./etc/} ;; esac
  mkdir -p "$(dirname "$to")" && mv -f "$backup/$p" "$to"
done
systemctl daemon-reload
for u in $units; do
  case $u in *.slice) now='' ;; *) now=--now ;; esac
  systemctl enable $now "$u" || echo "ansible-restore: could not enable $u" >&2
done
rm -rf "$backup" "$backup.units"
# takeover.sh --undo: nothing else of Crewship's is left in the parent. first-switch-undo.sh removes it after its state.
rmdir "$(dirname "$backup")" 2>/dev/null || true
echo "ansible-restore: put back the files and units takeover.sh moved aside"
