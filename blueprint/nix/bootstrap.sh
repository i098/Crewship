#!/bin/sh
# Bootstrap a systemd host onto a fleet flake (docs/agent-host-move.md#take-over-an-ansible-host-with-nix):
# base tools, multi-user Nix with the fleet cache, then the system-manager and home-manager switches.
# Usage (as root): bootstrap.sh --flake <ref>#<host> --user <name> [--allow-build] [--nix-only]
# --allow-build drops `max-jobs 0` (a host without the cache builds its own config).
# --nix-only stops after the Nix install; takeover.sh moves the Ansible files aside before the switches.
set -eu
flake='' user='' maxjobs=0 nixonly=''
while [ $# -gt 0 ]; do
  case $1 in
    --flake) flake=$2; shift 2 ;;
    --user) user=$2; shift 2 ;;
    --allow-build) maxjobs=auto; shift ;;
    --nix-only) nixonly=1; shift ;;
    *) echo "bootstrap: unknown argument $1" >&2; exit 2 ;;
  esac
done
[ -n "$flake" ] && [ -n "$user" ] || { echo "usage: bootstrap.sh --flake <ref>#<host> --user <name> [--allow-build] [--nix-only]" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "bootstrap: run as root" >&2; exit 1; }
command -v systemctl >/dev/null || { echo "bootstrap: no systemctl, not a systemd host" >&2; exit 1; }
ref=${flake%#*} host=${flake##*#}

# Base tools from the distro package manager.
. /etc/os-release
case " ${ID:-} ${ID_LIKE:-} " in
  *" debian "* | *" ubuntu "*) apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -y -q curl ca-certificates xz-utils sudo ;;
  *" fedora "* | *" rhel "*) dnf install -y -q curl ca-certificates xz sudo ;;
  *" arch "*) pacman -Sy --noconfirm --needed curl ca-certificates xz sudo ;;
  *) echo "bootstrap: no package manager for ID=${ID:-} ID_LIKE=${ID_LIKE:-}" >&2; exit 1 ;;
esac

# Multi-user Nix with flakes and the fleet cache (nix/cache.nix), so the first switch already substitutes.
if [ ! -d /nix/store ]; then
  curl -sSfL https://artifacts.nixos.org/nix-installer -o /tmp/nix-installer
  sh /tmp/nix-installer install --no-confirm \
    --extra-conf "experimental-features = nix-command flakes" \
    --extra-conf "extra-substituters = https://pub-e320d05b07bb4ef7a14eb2b68889e382.r2.dev" \
    --extra-conf "extra-trusted-public-keys = crewship-nix-cache-1:ouFNR1IKQcR4oZ4UeI32Xc52pjdikveKCm5hiVNaJvw= crewship-nix-cache-2:nTks//ri3Ztbj2SOOSTmuknZLAekDhu22RSkPcozDVM="
fi
. /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh
[ -z "$nixonly" ] || exit 0
# Copy the flake to the store once: the account cannot open root's clone or a private repository.
ref=path:$(nix flake archive --json "$ref" | sed 's/.*"path":"\(\/nix\/store\/[^"]*\)"}$/\1/')

# System then home. nix.enable in the flake owns /etc/nix/nix.conf; the installer's nix-daemon reads it after a restart.
switch() { nix --option max-jobs "$maxjobs" run "$ref#system-manager" -- --nix-option max-jobs "$maxjobs" switch --flake "$ref#$host"; }
# system-manager waits 30 s for systemd jobs; a slow restart (journald on a loaded host) outlasts that.
# Wait up to 10 min for the job queue to empty, then switch once more: the second switch reuses the generation.
switch || { timeout 600 sh -c 'while [ -n "$(systemctl list-jobs --no-legend)" ]; do sleep 5; done'; switch; }
systemctl restart nix-daemon
# Fetch the home under the same max-jobs first. The switch then builds one thing: nix-env's user-environment,
# which never comes from a cache (allowSubstitutes = false), so it gets one local job.
nix build --max-jobs "$maxjobs" --no-link "$ref#homeConfigurations.\"$user@$host\".activationPackage" "$ref#home-manager"
hjobs=$maxjobs; [ "$hjobs" != 0 ] || hjobs=1
sudo -u "$user" -H sh -c '. /nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh && NIX_CONFIG="max-jobs = $4" exec nix run "$1#home-manager" -- switch --flake "$1#$2@$3" --max-jobs "$4"' \
  sh "$ref" "$user" "$host" "$hjobs"
# The home switch stops no user unit (nix/home/crew.nix); load the new unit files, then start every enabled timer and
# service (not instance templates). Starting an active unit changes nothing, so a rerun is a no-op.
# No user manager (no linger yet) means nothing to start.
uid=$(id -u "$user")
if [ -S "/run/user/$uid/bus" ]; then
  sudo -u "$user" -H env XDG_RUNTIME_DIR="/run/user/$uid" sh -c '
    systemctl --user daemon-reload
    systemctl --user list-unit-files --type=timer,service --state=enabled --no-legend | cut -d" " -f1 | grep -v "@" | xargs -r systemctl --user start --no-block'
fi
