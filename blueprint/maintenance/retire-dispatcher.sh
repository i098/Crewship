#!/bin/sh
set -eu
cd "${HOME:?}"
unit=cf-runner-dispatch.service
units=.config/systemd/user
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
if [ -f "$units/$unit" ] && { [ "$1" = live ] || [ -S "$XDG_RUNTIME_DIR/bus" ]; }; then
    "${2:-systemctl}" --user stop "$unit"
fi
for path in "$units/default.target.wants/$unit" "$units/$unit" \
    .local/bin/cf-runner.py .local/bin/kvz-idle-check.sh \
    .local/state/cf-runner .config/cf-runner .local/share/cf-runner; do
    if [ -e "$path" ] || [ -L "$path" ]; then
        rm -rf -- "$path"
        echo "$path"
    fi
done
