#!/usr/bin/env bash
set -u

DRY=0
PROTECT_ONLY=0
case "${1:-}" in
  --dry-run) DRY=1 ;;
  --protect-only) PROTECT_ONLY=1 ;;
  '') ;;
  *) echo "usage: $0 [--dry-run|--protect-only]" >&2; exit 2 ;;
esac

MEMINFO=${MEMORY_MEMINFO:-/proc/meminfo}
MOUNTS=${MEMORY_MOUNTS:-/proc/mounts}
PROC=${MEMORY_PROC:-/proc}
CGROUP_ROOT=${MEMORY_CGROUP_ROOT:-/sys/fs/cgroup}
TMPFS_MAX_MIB=${MEMORY_TMPFS_MAX_MIB:-0}
SHM_MAX_MIB=${MEMORY_SHM_MAX_MIB:-$TMPFS_MAX_MIB}
ALERT_AVAIL_MIB=${MEMORY_ALERT_AVAIL_MIB:-0}
TMPFS_ALERT_PCT=${MEMORY_TMPFS_ALERT_PCT:-80}
REPEAT_MIN=${MEMORY_REPEAT_MIN:-30}
SYSTEM_MIN_MIB=${MEMORY_SYSTEM_MIN_MIB:-1024}
SSH_MIN_MIB=${MEMORY_SSH_MIN_MIB:-256}
TAILSCALE_MIN_MIB=${MEMORY_TAILSCALE_MIN_MIB:-512}
INFINITARY_MIN_MIB=${MEMORY_INFINITARY_MIN_MIB:-512}
RESERVE_MIB=${MEMORY_RESERVE_MIB:-}
LIMIT_MIB=${MEMORY_LIMIT_MIB:-}
STATE_DIR=${MEMORY_STATE_DIR:-/run/crewship-memory-guard}
FM=${FM_HOME:-}
ALERT_USER=${MEMORY_ALERT_USER:-}
NOTIFY_MASTER=${MEMORY_NOTIFY_MASTER:-}
NOTIFY_AXI=${MEMORY_NOTIFY_AXI:-}
PROC_PS=${MEMORY_PS_FILE:-}

for v in TMPFS_MAX_MIB SHM_MAX_MIB ALERT_AVAIL_MIB TMPFS_ALERT_PCT REPEAT_MIN SYSTEM_MIN_MIB SSH_MIN_MIB TAILSCALE_MIN_MIB INFINITARY_MIN_MIB; do
  [[ ${!v} =~ ^[0-9]+$ ]] || { echo "memory-guard: MEMORY_${v} is not a whole number" >&2; exit 2; }
done
[ "$TMPFS_ALERT_PCT" -le 100 ] || { echo "memory-guard: MEMORY_TMPFS_ALERT_PCT must be 1-100" >&2; exit 2; }
for v in RESERVE_MIB LIMIT_MIB; do
  [ -z "${!v}" ] || [[ ${!v} =~ ^[0-9]+$ ]] || { echo "memory-guard: MEMORY_${v} is not a whole number" >&2; exit 2; }
done

is_root() { [ "$(id -u)" = 0 ]; }

meminfo_kb() {
  awk -v k="$1:" '$1 == k { print $2; exit }' "$MEMINFO" 2>/dev/null
}

[ -n "$(meminfo_kb MemTotal)" ] && [ -n "$(meminfo_kb MemAvailable)" ] || {
  echo "memory-guard: cannot read MemTotal/MemAvailable from $MEMINFO" >&2
  exit 1
}

write_min() {
  local file=$1 want=$2 cur=0
  [ -e "$file" ] || return 0
  IFS= read -r cur < "$file" 2>/dev/null || [ -n "$cur" ] || cur=0
  case "$cur" in ''|*[!0-9]*) cur=0 ;; esac
  [ "$cur" -lt "$want" ] || return 0
  [ "$DRY" = 1 ] && return 0
  { printf '%s\n' "$want" > "$file"; } 2>/dev/null || true
}

write_adj() {
  local file=$1 cur=0
  [ -e "$file" ] || return 0
  IFS= read -r cur < "$file" 2>/dev/null || [ -n "$cur" ] || cur=0
  case "$cur" in ''|*[!0-9-]*) cur=0 ;; esac
  [ "$cur" -gt -900 ] || return 0
  [ "$DRY" = 1 ] && return 0
  { printf '%s\n' -900 > "$file"; } 2>/dev/null || true
}

protect_services() {
  is_root || return 0
  local unit inf_bytes ssh_bytes tail_bytes sys_bytes
  sys_bytes=$((SYSTEM_MIN_MIB * 1048576))
  ssh_bytes=$((SSH_MIN_MIB * 1048576))
  tail_bytes=$((TAILSCALE_MIN_MIB * 1048576))
  inf_bytes=$((INFINITARY_MIN_MIB * 1048576))
  write_min "$CGROUP_ROOT/system.slice/memory.min" "$sys_bytes"
  for unit in crew-recovery-ssh.service ssh.service sshd.service; do
    write_min "$CGROUP_ROOT/system.slice/$unit/memory.min" "$ssh_bytes"
  done
  for unit in tailmux.service tailscaled.service crewship-tailscaled.service; do
    write_min "$CGROUP_ROOT/system.slice/$unit/memory.min" "$tail_bytes"
  done
  write_min "$CGROUP_ROOT/system.slice/infinitary.service/memory.min" "$inf_bytes"
  local d comm cg line slice
  for d in "$PROC"/[0-9]*; do
    [ -d "$d" ] || continue
    comm=
    IFS= read -r comm < "$d/comm" 2>/dev/null || [ -n "$comm" ] || continue
    case "$comm" in
      sshd|sshd-session|ssh|tailmux|tailscaled|infinitary)
        write_adj "$d/oom_score_adj"
        ;;
    esac
    [ "$comm" = infinitary ] || continue
    cg=
    if [ -r "$d/cgroup" ]; then
      while IFS= read -r line || [ -n "$line" ]; do
        case "$line" in
          0::*) cg=${line#0::}; break ;;
        esac
      done < "$d/cgroup"
    fi
    case "$cg" in
      */app.slice|*/app.slice/*) slice=${cg%%/app.slice*}/app.slice ;;
      */infinitary.service) slice=$cg ;;
      *) slice= ;;
    esac
    [ -n "$slice" ] && write_min "$CGROUP_ROOT$slice/memory.min" "$inf_bytes"
  done
}

cap_mount() {
  local mp=$1 max_mib=$2 want_kb line fstype opts size cur_kb n
  [ "$max_mib" -gt 0 ] || return 0
  want_kb=$((max_mib * 1024))
  line=$(awk -v p="$mp" '$2 == p { print $0; exit }' "$MOUNTS" 2>/dev/null)
  [ -n "$line" ] || return 0
  read -r _ _ fstype opts _ <<<"$line"
  [ "$fstype" = tmpfs ] || return 0
  size=$(tr ',' '\n' <<<"$opts" | awk -F= '$1 == "size" { print $2; exit }')
  case "$size" in
    ''|*%) cur_kb=$((want_kb + 1)) ;;
    *[kK]) n=${size%?}; cur_kb=$((10#$n)) ;;
    *[mM]) n=${size%?}; cur_kb=$((10#$n * 1024)) ;;
    *[gG]) n=${size%?}; cur_kb=$((10#$n * 1048576)) ;;
    *) n=$size; cur_kb=$((10#$n / 1024)) ;;
  esac
  [ "$cur_kb" -gt "$want_kb" ] || return 0
  if [ "$DRY" = 1 ]; then
    echo "memory-guard: would remount $mp size=${max_mib}M"
  elif is_root; then
    mount -o remount,size="${max_mib}M" "$mp" 2>/dev/null || echo "memory-guard: could not remount $mp size=${max_mib}M" >&2
  fi
}

cap_tmpfs() {
  cap_mount /tmp "$TMPFS_MAX_MIB"
  cap_mount /dev/shm "$SHM_MAX_MIB"
}

is_tmpfs() {
  awk -v p="$1" '$2 == p && $3 == "tmpfs" { found = 1 } END { exit !found }' "$MOUNTS" 2>/dev/null
}

tmpfs_used_mib() {
  local path=$1
  is_tmpfs "$path" || { printf '0'; return 0; }
  local used
  used=$(df -Pk -- "$path" 2>/dev/null | awk 'NR == 2 { print $3; exit }')
  case "$used" in ''|*[!0-9]*) printf '0' ;; *) printf '%s' $((used / 1024)) ;; esac
}

fmt_mib() {
  awk -v m="$1" 'BEGIN { if (m >= 1024) printf "%.1f GiB", m / 1024; else printf "%d MiB", m }'
}

largest_runs() {
  local out="" n=0 pid rss cmd comm cg rel rss_txt line
  while read -r pid rss cmd; do
    [ -n "${pid:-}" ] || continue
    [ "$n" -lt 4 ] || break
    rss=${rss:-0}
    comm=$(cat "$PROC/$pid/comm" 2>/dev/null | tr -d '\n')
    [ -n "$comm" ] || comm=${cmd%% *}
    cg=$(awk -F'::' '$1 == "0" { print $2; exit }' "$PROC/$pid/cgroup" 2>/dev/null)
    rel=${cg##*/}
    rss_txt=$(fmt_mib $((rss / 1024)))
    cmd=${cmd:0:48}
    line="${rss_txt} ${comm} (pid ${pid}, ${cmd})"
    [ -z "$rel" ] || line+=" [${rel}]"
    out+="${out:+; }${line}"
    n=$((n + 1))
  done < <(if [ -n "$PROC_PS" ]; then cat "$PROC_PS"; else ps -eo pid=,rss=,args= --sort=-rss 2>/dev/null; fi)
  printf '%s' "${out:-none}"
}

build_message() {
  local total_kb avail_kb total_mib avail_mib used_mib
  total_kb=$(meminfo_kb MemTotal)
  avail_kb=$(meminfo_kb MemAvailable)
  [ -n "$total_kb" ] && [ -n "$avail_kb" ] || { echo "memory-guard: cannot read MemTotal/MemAvailable from $MEMINFO" >&2; exit 1; }
  total_mib=$((total_kb / 1024))
  avail_mib=$((avail_kb / 1024))
  used_mib=$((total_mib - avail_mib))
  local tmp_used shm_used msg
  tmp_used=$(tmpfs_used_mib /tmp)
  shm_used=$(tmpfs_used_mib /dev/shm)
  msg="memory-guard: $(fmt_mib "$used_mib") used of $(fmt_mib "$total_mib"), $(fmt_mib "$avail_mib") available"
  [ "$ALERT_AVAIL_MIB" -gt 0 ] && msg+=" (alert below $(fmt_mib "$ALERT_AVAIL_MIB"))"
  [ -n "$LIMIT_MIB" ] && msg+=", user.slice limit $(fmt_mib "$LIMIT_MIB")"
  [ -n "$RESERVE_MIB" ] && msg+=", reserve $(fmt_mib "$RESERVE_MIB")"
  if is_tmpfs /tmp || is_tmpfs /dev/shm; then
    msg+="; tmpfs /tmp $(fmt_mib "$tmp_used")"
    [ "$TMPFS_MAX_MIB" -gt 0 ] && msg+="/$(fmt_mib "$TMPFS_MAX_MIB")"
    msg+=", /dev/shm $(fmt_mib "$shm_used")"
    [ "$SHM_MAX_MIB" -gt 0 ] && msg+="/$(fmt_mib "$SHM_MAX_MIB")"
  fi
  msg+="; largest: $(largest_runs)"
  printf '%s' "$msg"
}

alert_triggered() {
  local total_kb avail_kb tmp_used shm_used
  total_kb=$(meminfo_kb MemTotal)
  avail_kb=$(meminfo_kb MemAvailable)
  [ -n "$total_kb" ] && [ -n "$avail_kb" ] || return 1
  if [ "$ALERT_AVAIL_MIB" -gt 0 ] && [ "$avail_kb" -le $((ALERT_AVAIL_MIB * 1024)) ]; then
    return 0
  fi
  tmp_used=$(tmpfs_used_mib /tmp)
  shm_used=$(tmpfs_used_mib /dev/shm)
  [ "$TMPFS_MAX_MIB" -gt 0 ] && [ $((tmp_used * 100)) -ge $((TMPFS_MAX_MIB * TMPFS_ALERT_PCT)) ] && return 0
  [ "$SHM_MAX_MIB" -gt 0 ] && [ $((shm_used * 100)) -ge $((SHM_MAX_MIB * TMPFS_ALERT_PCT)) ] && return 0
  return 1
}

send_alert() {
  local id=$1 msg=$2 fm=${FM%/}
  if [ -n "$fm" ] && [ -x "$fm/bin/fm-inbox.sh" ]; then
    if [ -n "$ALERT_USER" ] && is_root && command -v runuser >/dev/null 2>&1; then
      runuser -u "$ALERT_USER" -- env FM_HOME="$fm" timeout -k 2 5 "$fm/bin/fm-inbox.sh" note --request-id "$id" --json -- "$msg" >/dev/null 2>&1
    else
      FM_HOME="$fm" timeout -k 2 5 "$fm/bin/fm-inbox.sh" note --request-id "$id" --json -- "$msg" >/dev/null 2>&1
    fi
    return
  fi
  if [ -n "$NOTIFY_AXI" ] && [ -x "$NOTIFY_AXI" ]; then
    if [ -n "$ALERT_USER" ] && is_root && command -v runuser >/dev/null 2>&1; then
      local home uid
      home=$(getent passwd "$ALERT_USER" 2>/dev/null | cut -d: -f6)
      uid=$(id -u "$ALERT_USER" 2>/dev/null || true)
      runuser -u "$ALERT_USER" -- env HOME="${home:-/home/$ALERT_USER}" XDG_RUNTIME_DIR="/run/user/${uid:-0}" timeout -k 2 5 "$NOTIFY_AXI" note --json --request-id "$id" --source memory-guard -- "$msg" >/dev/null 2>&1
    else
      timeout -k 2 5 "$NOTIFY_AXI" note --json --request-id "$id" --source memory-guard -- "$msg" >/dev/null 2>&1
    fi
    return
  fi
  if [ -n "$NOTIFY_MASTER" ] && [ -x "$NOTIFY_MASTER" ]; then
    if [ -n "$ALERT_USER" ] && is_root && command -v runuser >/dev/null 2>&1; then
      runuser -u "$ALERT_USER" -- timeout -k 1 3 "$NOTIFY_MASTER" "$msg" memory-guard >/dev/null 2>&1
    else
      timeout -k 1 3 "$NOTIFY_MASTER" "$msg" memory-guard >/dev/null 2>&1
    fi
    return
  fi
  printf '%s\n' "$msg" | timeout -k 1 3 wall -t 2
}

protect_services
cap_tmpfs
[ "$PROTECT_ONLY" = 1 ] && exit 0
[ "$DRY" = 1 ] && { alert_triggered || exit 0; build_message; echo; exit 0; }
alert_triggered || exit 0
msg=$(build_message) || exit 1
echo "$msg"
umask 077
if mkdir -p "$STATE_DIR" 2>/dev/null; then
  exec 9>>"$STATE_DIR/lock"
  if command -v flock >/dev/null 2>&1; then flock -n 9 || exit 0; fi
  last=$(cat "$STATE_DIR/last-alert" 2>/dev/null || echo 0)
  [[ $last =~ ^[0-9]+$ ]] || last=0
  now=$(date +%s)
  [ $((now - last)) -ge $((REPEAT_MIN * 60)) ] || exit 0
  window=$((REPEAT_MIN * 60)); [ "$window" -gt 0 ] || window=1
  id=memory-guard-$((now / window))
  if send_alert "$id" "$msg"; then
    date +%s > "$STATE_DIR/last-alert"
  fi
else
  now=$(date +%s)
  window=$((REPEAT_MIN * 60)); [ "$window" -gt 0 ] || window=1
  send_alert "memory-guard-$((now / window))" "$msg"
fi
