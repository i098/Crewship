log() { printf '[%s] %s\n' "$(date -u +%FT%TZ)" "$*" >> "$LOG"; }
say() { if [ "$DRY" = 1 ]; then printf '%s\n' "$*"; else log "$*"; fi; }
comms() { printf '\n## [%s -> orchestrator] %s %s\n' "$GUARD" "$(date '+%Y-%m-%d %H:%M')" "$*" >> "$COMMS"; }
notify() { [ -x "$HERE/notify-master.sh" ] && "$HERE/notify-master.sh" "$1" "$GUARD" >/dev/null 2>&1; return 0; }
