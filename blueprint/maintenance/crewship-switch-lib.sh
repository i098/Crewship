#!/bin/sh

crewship_read_generation() {
  _cs_profile=$1
  CREWSHIP_OLD_PATH=''
  CREWSHIP_OLD_GEN=''
  [ -e "$_cs_profile" ] || return 0
  CREWSHIP_OLD_PATH=$(readlink -f "$_cs_profile")
  _cs_base=${_cs_profile##*/}
  _cs_link=$(readlink "$_cs_profile" 2>/dev/null || true)
  _cs_name=${_cs_link##*/}
  case "$_cs_name" in
    "${_cs_base}"-*-link)
      _cs_cand=${_cs_name#"${_cs_base}"-}
      _cs_cand=${_cs_cand%-link}
      case "$_cs_cand" in
        *[!0-9]*|"") ;;
        *) CREWSHIP_OLD_GEN=$_cs_cand ;;
      esac
      ;;
  esac
}

crewship_restore_generation() {
  _cs_profile=$1
  _cs_old=$2
  _cs_old_gen=$3
  [ -n "$_cs_old" ] || return 1
  if [ "$(readlink -f "$_cs_profile" 2>/dev/null || true)" != "$_cs_old" ]; then
    if [ -n "$_cs_old_gen" ]; then
      nix-env -p "$_cs_profile" --switch-generation "$_cs_old_gen" || true
    fi
    if [ "$(readlink -f "$_cs_profile" 2>/dev/null || true)" != "$_cs_old" ]; then
      nix-env -p "$_cs_profile" --set "$_cs_old" || true
    fi
  fi
  [ "$(readlink -f "$_cs_profile" 2>/dev/null || true)" = "$_cs_old" ]
}

crewship_as_user() {
  _cs_runner=$1
  _cs_user=$2
  shift 2
  case "$_cs_runner" in
    runuser) runuser -u "$_cs_user" -- env -u STATE_DIRECTORY "$@" ;;
    sudo) sudo -u "$_cs_user" -H env -u STATE_DIRECTORY "$@" ;;
    *) echo "crewship-switch-lib: unknown runner $_cs_runner" >&2; return 2 ;;
  esac
}

crewship_restore_home() {
  _cs_runner=$1
  _cs_user=$2
  _cs_home_dir=$3
  _cs_old_home=$4
  _cs_nix_daemon_sh=$5
  _cs_hjobs=$6
  [ -n "$_cs_old_home" ] && [ -n "$_cs_home_dir" ] || return 0
  _cs_failed_home=$(readlink -f "$_cs_home_dir/.local/state/nix/profiles/home-manager" 2>/dev/null || true)
  [ "$_cs_failed_home" != "$_cs_old_home" ] || return 0
  crewship_as_user "$_cs_runner" "$_cs_user" env \
    "NIX_CONFIG=max-jobs = $_cs_hjobs" \
    "NIX_DAEMON_SH=$_cs_nix_daemon_sh" \
    sh -c 'if [ -r "$NIX_DAEMON_SH" ]; then . "$NIX_DAEMON_SH"; fi
      if [ -x "$1/crewship-home-rollback" ]; then exec "$1/crewship-home-rollback" "$1" "$2"; fi
      mkdir -p "$3/.local/state/home-manager/gcroots"
      ln -sfn "$1" "$3/.local/state/home-manager/gcroots/current-home"
      exec "$2/activate"' sh "$_cs_failed_home" "$_cs_old_home" "$_cs_home_dir"
}

crewship_reload_sysctl() {
  if systemctl is-active --quiet crewship-sysctl.service && ! systemctl restart crewship-sysctl.service; then
    return 1
  fi
  return 0
}
