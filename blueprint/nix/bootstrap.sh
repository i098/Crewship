#!/bin/sh
# Bootstrap a systemd host onto a fleet flake (docs/agent-host-move.md):
# base tools, multi-user Nix with the fleet cache, then the system-manager and home-manager switches.
# Usage (as root): bootstrap.sh --flake <ref>#<host> --user <name> [--allow-build] [--nix-only]
# --allow-build drops `max-jobs 0` (a host without the cache builds its own config).
# --nix-only stops after the Nix install; ship.sh switch needs Nix to lock the host flake before the switches.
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
. "${CREWSHIP_BOOTSTRAP_OS_RELEASE:-/etc/os-release}"
case " ${ID:-} ${ID_LIKE:-} " in
  *" debian "* | *" ubuntu "*) apt-get update -q && DEBIAN_FRONTEND=noninteractive apt-get install -y -q curl ca-certificates xz-utils sudo ;;
  *" fedora "* | *" rhel "*) dnf install -y -q curl ca-certificates xz sudo ;;
  *" arch "*) pacman -Sy --noconfirm --needed curl ca-certificates xz sudo ;;
  *) echo "bootstrap: no package manager for ID=${ID:-} ID_LIKE=${ID_LIKE:-}" >&2; exit 1 ;;
esac

# Multi-user Nix with flakes and the fleet cache, so the first switch already substitutes.
# Keep these two values equal to nix/cache.nix; tests/test_crewship_verify.py compares them.
cache_url=https://pub-e320d05b07bb4ef7a14eb2b68889e382.r2.dev
cache_keys='crewship-nix-cache-1:ouFNR1IKQcR4oZ4UeI32Xc52pjdikveKCm5hiVNaJvw= crewship-nix-cache-2:nTks//ri3Ztbj2SOOSTmuknZLAekDhu22RSkPcozDVM='
nix_store=${CREWSHIP_BOOTSTRAP_NIX_STORE:-/nix/store}
nix_conf=${CREWSHIP_BOOTSTRAP_NIX_CONF:-/etc/nix/nix.conf}
nix_daemon_sh=${CREWSHIP_BOOTSTRAP_NIX_PROFILE:-/nix/var/nix/profiles/default/etc/profile.d/nix-daemon.sh}
if [ ! -d "$nix_store" ]; then
  curl -sSfL https://artifacts.nixos.org/nix-installer -o /tmp/nix-installer
  sh /tmp/nix-installer install --no-confirm \
    --extra-conf "experimental-features = nix-command flakes" \
    --extra-conf "extra-substituters = $cache_url" \
    --extra-conf "extra-trusted-public-keys = $cache_keys"
else
  # A host that already has a Nix store from older tooling (the agents box) has no fleet cache
  # settings; the first max-jobs 0 fetch needs them before the switch writes its own nix.conf.
  mkdir -p "$(dirname "$nix_conf")"
  [ -e "$nix_conf" ] || : > "$nix_conf"
  changed=0
  if ! grep -q '^experimental-features.*nix-command' "$nix_conf"; then
    printf '%s\n' 'experimental-features = nix-command flakes' >> "$nix_conf"
    changed=1
  fi
  if ! grep -qF "$cache_url" "$nix_conf"; then
    printf '%s\n' "extra-substituters = $cache_url" "extra-trusted-public-keys = $cache_keys" >> "$nix_conf"
    changed=1
  fi
  if [ "$changed" = 1 ]; then
    systemctl restart nix-daemon || { echo "bootstrap: nix-daemon did not restart with the fleet cache settings" >&2; exit 1; }
  fi
fi
. "$nix_daemon_sh"
[ -z "$nixonly" ] || exit 0
# Copy the flake to the store once: the account cannot open root's clone or a private repository.
ref=path:$(nix flake archive --json "$ref" | sed 's/.*"path":"\(\/nix\/store\/[^"]*\)"}$/\1/')

# System then home. nix.enable in the flake owns /etc/nix/nix.conf; the installer's nix-daemon reads it after a restart.
P=${CREWSHIP_BOOTSTRAP_SYSTEM_PROFILE:-/nix/var/nix/profiles/system-manager-profiles/system-manager}
# readlink -f prints a missing last path part too, so a host whose profile folder exists without a profile is caught.
old=''; [ ! -e "$P" ] || old=$(readlink -f "$P")
old_gen=''
if [ -n "$old" ]; then
  old_link=$(readlink "$P" 2>/dev/null || true)
  case "${old_link##*/}" in
    "${P##*/}"-*-link)
      old_cand=${old_link##*/}; old_cand=${old_cand#"${P##*/}"-}; old_cand=${old_cand%-link}
      case "$old_cand" in *[!0-9]*|"") ;; *) old_gen=$old_cand ;; esac ;;
  esac
fi
home_dir=$(getent passwd "$user" 2>/dev/null | cut -d: -f6 || true)
old_home=''
if [ -n "$home_dir" ] && [ -e "$home_dir/.local/state/nix/profiles/home-manager" ]; then
  old_home=$(readlink -f "$home_dir/.local/state/nix/profiles/home-manager" 2>/dev/null || true)
fi

switch() { nix --option max-jobs "$maxjobs" run "$ref#system-manager" -- --nix-option max-jobs "$maxjobs" switch --flake "$ref#$host"; }
release() { sh "$(dirname "$0")/../maintenance/crewship-firewall-release" --if-unmanaged; }
# An activation can take nftables off the system profile, so the release after it uses the nft from before.
keep_nft() {
  if [ -e /run/system-manager/sw/bin/nft ]; then
    CREWSHIP_NFT_BIN=$(readlink -f /run/system-manager/sw/bin/nft)
    export CREWSHIP_NFT_BIN
  fi
}
keep_nft
# Back to the generations from before this run. The home goes back through the failed generation's crewship-home-rollback
# (nix/home/crew.nix), which also removes its links and units when the old generation is main's; a generation without
# that script goes back through the old home's activate.
rollback() {
  echo "bootstrap: $1; rolling back" >&2
  if [ -z "$old" ]; then
    systemctl stop crewship-first-switch-undo.timer 2>/dev/null || true
    sh "$undo" --user "$user"
    exit 1
  fi
  if [ -n "$old" ] && [ "$(readlink -f "$P" 2>/dev/null || true)" != "$old" ]; then
    keep_nft
    # Restore the exact pre-switch generation; --rollback steps to current - 1 and misses $old when a higher generation existed.
    # Switch to $old_gen instead of appending a new link, so a later manual --rollback does not land on the failed generation;
    # fall back to --set only if $old_gen vanished or moved.
    if [ -n "$old_gen" ]; then nix-env -p "$P" --switch-generation "$old_gen" || true; fi
    if [ "$(readlink -f "$P" 2>/dev/null || true)" != "$old" ]; then nix-env -p "$P" --set "$old" || true; fi
    if [ "$(readlink -f "$P" 2>/dev/null || true)" != "$old" ]; then
      echo "bootstrap: rollback did not reach $old" >&2
      exit 1
    fi
    "$old/bin/activate"
    systemctl restart nix-daemon
    release || echo "bootstrap: firewall release failed" >&2
  fi
  home_dir=$(getent passwd "$user" 2>/dev/null | cut -d: -f6 || true)
  failed_home=$(readlink -f "$home_dir/.local/state/nix/profiles/home-manager" 2>/dev/null || true)
  if [ -n "$old_home" ] && [ -n "$home_dir" ] && [ "$failed_home" != "$old_home" ]; then
    # The switch's job count: the old activate's nix-env builds its user-environment again when the store lacks it.
    sudo -u "$user" -H sh -c '. "$3" && export NIX_CONFIG="max-jobs = $4" && if [ -x "$1/crewship-home-rollback" ]; then exec "$1/crewship-home-rollback" "$1" "$2"; fi; exec "$2/activate"' \
      sh "$failed_home" "$old_home" "$nix_daemon_sh" "${hjobs:-1}"
  fi
  # Root reads the script and the account runs it from stdin: the account cannot open root's clone.
  [ -z "$home_dir" ] || sudo -u "$user" -H sh -s "$home_dir" < "$(dirname "$0")/../maintenance/crewship-restore-pre-nix-paths"
  exit 1
}
# A first switch has no generation to roll back to, so first-switch-undo.sh takes it back: now if a step below fails,
# and from a timer if this run dies first (a cut SSH session ends it). The timer stops once verify passes.
undo=$(cd "$(dirname "$0")" && pwd)/first-switch-undo.sh
if [ -z "$old" ]; then
  sh "$undo" --user "$user" --save
  systemd-run --unit crewship-first-switch-undo --on-active="${CREWSHIP_FIRST_SWITCH_UNDO_AFTER:-30min}" \
    /bin/sh "$undo" --user "$user"
fi
# system-manager waits 30 s for systemd jobs; a slow restart (journald on a loaded host) outlasts that.
# Wait up to 10 min for the job queue to empty, then switch once more: the second switch reuses the generation.
switch || { timeout 600 sh -c 'while [ -n "$(systemctl list-jobs --no-legend)" ]; do sleep 5; done'; switch; }
systemctl restart nix-daemon
release
# logind reads its linger folder only at boot, so an account that this switch created gets no user manager from the
# tmpfiles linger file, and the home switch and verify find no user bus. enable-linger starts it now.
linger=${CREWSHIP_BOOTSTRAP_LINGER_DIR:-/var/lib/systemd/linger}
[ ! -e "$linger/$user" ] || loginctl enable-linger "$user" || rollback "loginctl enable-linger $user failed"
# Fetch the home under the same max-jobs first. The switch then builds one thing: nix-env's user-environment,
# which never comes from a cache (allowSubstitutes = false), so it gets one local job.
nix build --max-jobs "$maxjobs" --no-link "$ref#homeConfigurations.\"$user@$host\".activationPackage" "$ref#home-manager" ||
  rollback "the home build failed"
hjobs=$maxjobs; [ "$hjobs" != 0 ] || hjobs=1
sudo -u "$user" -H sh -c '. "$5" && NIX_CONFIG="max-jobs = $4" exec nix run "$1#home-manager" -- switch -b crewship-bak --flake "$1#$2@$3" --max-jobs "$4"' \
  sh "$ref" "$user" "$host" "$hjobs" "$nix_daemon_sh" || rollback "the home switch failed"
# The home switch's activation reloads the user manager and starts the enabled sockets and timers (nix/home/crew.nix).

# crewship-sysctl loads its files only at boot or when they change, but a hand-run `ufw enable` loads
# /etc/ufw/sysctl.conf (log_martians 0) behind systemd: load them again, so verify sees the declared values.
if systemctl is-active --quiet crewship-sysctl.service && ! systemctl restart crewship-sysctl.service; then
  rollback "crewship-sysctl failed"
fi
# Run post-switch verification; roll back both generations if crewship-verify fails.
systemctl start crewship-verify.service || rollback "crewship-verify failed"
[ -n "$old" ] || { systemctl stop crewship-first-switch-undo.timer; sh "$undo" --user "$user" --keep; }
