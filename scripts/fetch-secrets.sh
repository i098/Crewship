#!/usr/bin/env bash
# Fetch the dedicated fleet export without overwriting local administrative credentials.
# With NAME, print only that secret to stdout and leave ~/super.env alone; the Worker serves
# the name in FLEET_SECRETS_READABLE.
# Credentials: FLEET_SECRETS_ACCESS_CLIENT_ID and FLEET_SECRETS_ACCESS_CLIENT_SECRET as NAME=value
# lines in ~/.config/fleet-secrets.env (mode 600); never arguments or the environment.
# Usage: scripts/fetch-secrets.sh [NAME]      See docs/secrets.md.
set -euo pipefail
umask 077

url=${FLEET_SECRETS_URL:-https://fleet-secrets.iterative.sh/}
if [[ $url != https://* && ! $url =~ ^http://127\.0\.0\.1:[0-9]+/?$ ]]; then
  echo "The fleet endpoint must use HTTPS." >&2
  exit 2
fi
dest=$HOME/.config/crewship/credentials/fleet.env
creds=$HOME/.config/fleet-secrets.env
name=${1:-}
if [[ $# -gt 1 || ! $name =~ ^[A-Za-z0-9_]*$ ]]; then
  echo "usage: scripts/fetch-secrets.sh [NAME]   (NAME: letters, digits, _)" >&2
  exit 2
fi
if [[ ! -f $creds || -L $creds || ! -O $creds || $(stat -c %a "$creds" 2>/dev/null || stat -f %Lp "$creds") != 600 ]]; then
  echo "Write FLEET_SECRETS_ACCESS_CLIENT_ID and _SECRET to $creds (mode 600)." >&2
  exit 1
fi
unset FLEET_SECRETS_ACCESS_CLIENT_ID FLEET_SECRETS_ACCESS_CLIENT_SECRET
while IFS='=' read -r key value || [[ -n $key ]]; do
  case $key in
  FLEET_SECRETS_ACCESS_CLIENT_ID | FLEET_SECRETS_ACCESS_CLIENT_SECRET) printf -v "$key" %s "$value" ;;
  esac
done <"$creds"

mkdir -p "$(dirname "$dest")"
tmp=$(mktemp "$dest.XXXXXX")
headers=$(mktemp)
trap 'rm -f "$tmp" "$headers"' EXIT
printf 'CF-Access-Client-Id: %s\nCF-Access-Client-Secret: %s\n' \
  "${FLEET_SECRETS_ACCESS_CLIENT_ID:?}" "${FLEET_SECRETS_ACCESS_CLIENT_SECRET:?}" >"$headers"
status=$(curl -q -sS -H @"$headers" -o "$tmp" -w '%{http_code}' "${url%/}/$name")
if [[ $status != 200 || ! -s $tmp ]]; then
  echo "fetch failed: HTTP $status from ${url%/}/$name; $dest left unchanged." >&2
  exit 1
fi
if [[ -n $name ]]; then
  cat "$tmp"
  exit
fi
mv -f "$tmp" "$dest"
echo "wrote $dest ($(sha256sum <"$dest" | cut -d' ' -f1))"
