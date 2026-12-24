#!/usr/bin/env bash
# Bootstrap repository tooling only; no host change without ./ship.sh switch.
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
command -v python3 >/dev/null 2>&1 || { echo 'Install Python 3.12+ (Ubuntu 24.04/26.04) first.' >&2; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else "Python 3.12+ required")'
export PATH="$HOME/.local/bin:$PATH"
# The latest uv release, checksum-verified; a no-op when it is already installed. After the first
# switch the Nix home config owns ~/.local/bin/uv (nix/home/tools.nix), and provisions refuses to
# replace a link it did not make, so a rerun or an update keeps the Nix uv.
if [[ $(readlink "$HOME/.local/bin/uv" 2>/dev/null) != /nix/store/* ]]; then
  python3 "$ROOT/scripts/provisions.py" --home "$HOME" --tools uv >/dev/null
fi
uv sync --project "$ROOT" --locked
REPO_PYTHON="$(uv run --project "$ROOT" --no-sync python -c 'import sys; print(sys.executable)')"
python3 "$ROOT/scripts/provisions.py" --home "$HOME" --python-env "$REPO_PYTHON" >/dev/null
if (($#)); then
  exec "$ROOT/ship.sh" "$@"
fi
printf '%s\n' 'Repository tooling installed. Next: ./ship.sh dock; review .local/host.yml; ./ship.sh plan; ./ship.sh switch.'
