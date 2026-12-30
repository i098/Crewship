#!/usr/bin/env bash
set -u -o pipefail

REQUIRED_SKIPS=(/root/backups-archive /home/administrator/ops-secrets /opt/secrets)

LIB=$(cd "$(dirname "$0")" && pwd)
STATE=${STATE_DIRECTORY:-/var/lib/crew-key-sweep}

canonical() {
  case "$1" in
    /?*) ;;
    *) return 1 ;;
  esac
  case "$1" in
    */ | *//* | */./* | */../* | */. | */..) return 1 ;;
  esac
}

load_skips() {
  local s
  SKIPS=()
  [ -r "$1" ] && mapfile -t SKIPS < "$1" || return 1
  for s in "${SKIPS[@]}"; do canonical "$s" || return 1; done
  [ "${#SKIPS[@]}" -gt 0 ]
}

has_required_skips() {
  local r s
  for r in "${REQUIRED_SKIPS[@]}"; do
    for s in "${SKIPS[@]}" ""; do
      [ "$s" = "$r" ] && break
      [ -z "$s" ] && return 1
    done
  done
}

is_skipped() {
  local s
  for s in "${SKIPS[@]}"; do
    case "$1" in "$s" | "$s"/*) return 0 ;; esac
  done
  return 1
}

must_open() {
  local s
  [ -e "$1/.gitleaksignore" ] || [ -L "$1/.gitleaksignore" ] && return 0
  for s in "${SKIPS[@]}"; do
    case "$s" in "$1"/*) return 0 ;; esac
  done
  return 1
}

expand() {
  local p=$1 c
  [ -L "$p" ] && return 0
  is_skipped "$p" && return 0
  if [ -d "$p" ] && must_open "$p"; then
    for c in "$p"/* "$p"/.[!.]* "$p"/..?*; do
      [ -e "$c" ] || [ -L "$c" ] || continue
      expand "$c"
    done
    return 0
  fi
  [ -e "$p" ] && printf '%s\0' "$p"
  return 0
}

outermost() {
  sort -zu | awk -v RS='\0' -v ORS='\0' '{ for (i = 1; i <= n; i++) if (index($0, kept[i] "/") == 1) next; kept[++n] = $0; print }'
}

roots() {
  load_skips "$1" || { echo "skip list $1 is missing, empty or holds a path that is not canonical" >&2; return 1; }
  shift
  local r
  for r in "$@"; do canonical "$r" || { echo "scan root is not a canonical path" >&2; return 1; }; done
  printf '%s\0' "$@" | outermost | while IFS= read -r -d '' r; do expand "$r"; done
}

box_roots() {
  awk -F: '{ print $6 }' | while IFS= read -r h; do
    case "$h" in / | /bin | /bin/* | /sbin | /sbin/* | /usr | /usr/* | /dev | /dev/* | /run | /run/* | /proc | /proc/* | /sys | /sys/* | /nonexistent) continue ;; esac
    printf '%s\0' "$h"
  done
  printf '%s\0' /root /home /etc /srv /var/log
}

go_quote() {
  local s=$1 out='' c i
  case "$s" in
    *[\\\"[:cntrl:]]*) ;;
    *) REPLY=$s; return ;;
  esac
  local LC_ALL=C
  for ((i = 0; i < ${#s}; i++)); do
    c=${s:i:1}
    case "$c" in
      \\) out+='\\' ;;
      \") out+='\"' ;;
      $'\a') out+='\a' ;;
      $'\b') out+='\b' ;;
      $'\f') out+='\f' ;;
      $'\n') out+='\n' ;;
      $'\r') out+='\r' ;;
      $'\t') out+='\t' ;;
      $'\v') out+='\v' ;;
      [[:cntrl:]]) printf -v c '\\x%02x' "'$c"; out+=$c ;;
      *) out+=$c ;;
    esac
  done
  REPLY=$out
}

mask_paths() {
  local -a out=()
  local i
  [ "${#files[@]}" -gt 0 ] || return 0
  if mapfile -t -d '' out < <(
    { printf '%s\0' "${#values[@]}"; printf '%s\0' "${values[@]}" "${files[@]}"; } |
      LC_ALL=C awk -v RS='\0' -v ORS='\0' '
        NR == 1 { n = $0 + 0; next }
        NR <= n + 1 {
          if ($0 == "" || ($0 in seen)) next
          seen[$0] = 1
          if (length($0) < 8) short[++ns] = $0
          else { p = substr($0, 1, 8); keys[p] = keys[p] "\034" $0 }
          next
        }
        {
          s = $0; len = length(s); split("", end)
          for (i = 1; i + 7 <= len; i++) {
            p = substr(s, i, 8)
            if (!(p in keys)) continue
            m = split(substr(keys[p], 2), cand, "\034")
            for (k = 1; k <= m; k++) {
              x = length(cand[k])
              if (substr(s, i, x) == cand[k] && (!(i in end) || i + x > end[i])) end[i] = i + x
            }
          }
          for (k = 1; k <= ns; k++) {
            x = length(short[k]); from = 1
            while ((j = index(substr(s, from), short[k])) > 0) {
              i = from + j - 1
              if (!(i in end) || i + x > end[i]) end[i] = i + x
              from = i + 1
            }
          }
          r = ""; i = 1
          while (i <= len) {
            if (i in end) {
              stop = end[i]
              for (q = i + 1; q < stop; q++) if ((q in end) && end[q] > stop) stop = end[q]
              r = r "[key]"; i = stop
            } else { r = r substr(s, i, 1); i++ }
          }
          print r
        }'
  ) && wait $! && [ "${#out[@]}" -eq "${#files[@]}" ]; then
    files=("${out[@]}")
    return 0
  fi
  for i in "${!files[@]}"; do files[i]='[path withheld]'; done
  printf '<3>masking failed: every path below is withheld\n'
  return 1
}

record_issue() {
  local reason=$1
  counts[$reason]=$(( ${counts[$reason]:-0} + 1 ))
  if [ "$reason" != vanished-file ] || [ "$ordinal" = paths ]; then
    failed=$((failed + 1))
    [ "$ordinal" = paths ] && hits=(fail)
  fi
}

classify_issue() {
  local row=$1
  case "$row" in
    *" WRN leaks found: "*) return ;;
    *" ERR skipping file: could not get info "*"no such file or directory"*)
      [ "$ordinal" != paths ] && record_issue vanished-file || record_issue missing-path ;;
    *"permission denied"*) record_issue permission-denied ;;
    *"input/output error"*) record_issue io-error ;;
    *"stale file handle"*) record_issue stale-handle ;;
    *"no such file or directory"*) record_issue missing-path ;;
    *"issue reading file"*) record_issue read-error ;;
    *"partial scan"*) record_issue partial-scan ;;
    *" FTL "*) record_issue fatal ;;
    *" WRN "*) record_issue warning ;;
    *" ERR "*) record_issue error ;;
    *) [ -n "$row" ] && record_issue unexpected-output ;;
  esac
}

report_issues() {
  local reason
  for reason in "${!counts[@]}"; do
    printf '<%s>sweep target=%s reason=%s count=%s\n' "$([ "$reason" = vanished-file ] && echo 6 || echo 3)" "$ordinal" "$reason" "${counts[$reason]}"
  done
  counts=()
}

scan_target() {
  local target=$1 out row prefix file line rule secret match
  go_quote "$target"
  prefix=$REPLY
  if [ -d "$target" ]; then
    prefix="$REPLY/"
    out=$(cd -P -- "$target" 2>/dev/null && exec "$LIB/gitleaks" dir "${opts[@]}" . < /dev/null 2>&1) || record_issue scanner-exit
  elif [ -f "$target" ]; then
    out=$({ exec < "$target"; } 2>/dev/null && exec "$LIB/gitleaks" stdin "${opts[@]}" 2>&1) || record_issue scanner-exit
  else
    return 0
  fi
  while IFS= read -r row; do
    case "$row" in
      \"*)
        IFS=$'\t' read -r file line rule secret match < <(printf '%s\n' "$row")
        if [[ ! $line =~ ^[1-9][0-9]{0,9}$ || $file != \"*\" || $rule != \"*\" || $secret != \"*\" || $match != \"*\" ]]; then
          record_issue invalid-report
          continue
        fi
        files+=("\"$prefix${file:1:-1}\"") lines+=("$line") rules+=("$rule")
        values+=("${secret:1:-1}" "${match:1:-1}")
        ;;
      *) classify_issue "$row" ;;
    esac
  done < <(printf '%s\n' "$out")
  report_issues
}

check_paths() {
  local i out row file line rule secret match n
  [ "${#files[@]}" -gt 0 ] || return 0
  for i in "${!files[@]}"; do
    [ "${#files[i]}" -le 6000 ] || files[i]='[path withheld]'
  done
  if ! out=$(printf '%s\n\n' "${files[@]}" | "$LIB/gitleaks" stdin "${opts[@]}" 2>&1); then
    record_issue scanner-exit
    hits=(fail)
  fi
  while IFS= read -r row; do
    case "$row" in
      \"*)
        IFS=$'\t' read -r file line rule secret match < <(printf '%s\n' "$row")
        if [[ ! $line =~ ^[1-9][0-9]{0,9}$ || $file != \"*\" || $rule != \"*\" || $secret != \"*\" || $match != \"*\" ]]; then
          record_issue invalid-report
          hits=(fail)
          continue
        fi
        hits+=("$line" "${secret:1:-1}" "${match:1:-1}")
        [ "$line" -ge 1 ] && [ "$line" -lt $((2 * ${#files[@]})) ] && [ $((line % 2)) -eq 1 ] || hits=(fail)
        ;;
      *) classify_issue "$row" ;;
    esac
    [ "${hits[0]:-}" = fail ] && break
  done < <(printf '%s\n' "$out")
  if [ "${hits[0]:-}" = fail ]; then
    for i in "${!files[@]}"; do files[i]='[path withheld]'; done
    printf '<3>path check failed: every path below is withheld\n'
    failed=$((failed + 1))
  else
    for ((i = 0; i < ${#hits[@]}; i += 3)); do
      n=$(((hits[i] - 1) / 2))
      case "${files[n]}" in
        *"${hits[i + 1]}"*) ;;
        *) files[n]='[path withheld]' ;;
      esac
      values+=("${hits[@]:i+1:2}")
    done
    mask_paths || failed=$((failed + 1))
    values=()
  fi
  hits=()
}

write_findings() {
  local i
  : > "$findings" || failed=$((failed + 1))
  for i in "${!files[@]}"; do
    printf '%s\t%s\t%s\n' "${files[i]}" "${lines[i]}" "${rules[i]}" >> "$findings" || failed=$((failed + 1))
  done
  if [ "${#files[@]}" -gt 0 ]; then
    printf '<1>plain-text keys found: %s\n' "${#files[@]}"
  fi
  printf '<6>sweep end targets=%s errors=%s\n' "${#targets[@]}" "$failed"
  if [ "$failed" -gt 0 ]; then
    printf '<3>sweep incomplete: %s of %s scans failed\n' "$failed" "${#targets[@]}"
    return 1
  fi
  [ "${#files[@]}" -eq 0 ] && printf '<6>no plain-text keys found in %s scan roots\n' "${#targets[@]}"
  return 0
}

run() {
  local findings=$STATE/last-findings.tsv target out row v file line rule secret match i failed=0 prefix n target_number=0 ordinal=0
  local -A counts=()
  local -a asked=() targets=() files=() lines=() rules=() values=() hits=()
  local -a opts=(--no-banner --no-color --ignore-gitleaks-allow --config "$LIB/gitleaks.toml"
    --gitleaks-ignore-path "$LIB" --exit-code 0 --log-level warn --report-format template
    --report-template "$LIB/report.tmpl" --report-path -)
  [ $# -gt 0 ] && findings=$STATE/check-findings.tsv
  if ! load_skips "$LIB/skip.list" || ! has_required_skips; then
    printf '<3>sweep did not run: skip.list does not name all three decoys\n'
    return 1
  fi
  if [ $# -gt 0 ]; then
    asked=("$@")
  elif ! out=$(getent passwd) || ! mapfile -t -d '' asked < <(printf '%s\n' "$out" | box_roots) || ! wait $!; then
    printf '<3>sweep did not run: it could not list the folders to scan\n'
    return 1
  fi
  if ! mapfile -t -d '' targets < <(roots "$LIB/skip.list" "${asked[@]}") || ! wait $! ||
    [ "${#targets[@]}" -eq 0 ] || ! cd "$LIB"; then
    printf '<3>sweep did not run: it could not list the folders to scan\n'
    return 1
  fi
  printf '<6>sweep start targets=%s\n' "${#targets[@]}"
  for target in "${targets[@]}"; do
    target_number=$((target_number + 1))
    ordinal=$target_number
    scan_target "$target"
  done
  ordinal=paths
  mask_paths || failed=$((failed + 1))
  report_issues
  check_paths
  report_issues
  write_findings
}

case "${1:-}" in
  run) shift; run "$@" ;;
  roots) shift; roots "$@" ;;
  box-roots) box_roots ;;
  check-skips) load_skips "$2" && has_required_skips ;;
  *) echo "usage: $0 run [ROOT...] | roots SKIPFILE ROOT... | box-roots < PASSWD | check-skips SKIPFILE" >&2; exit 2 ;;
esac
