"""The quality job's pinned-tool install in ci.yml, run with local stand-ins.

Intent: CI's quality job installs sentrux 0.5.7's standard language plugins
(plugin.toml and queries/tags.scm beside each grammar) without downloading
grammars, and fails if those plugin files are missing.
"""
import hashlib
import io
import json
import os
import subprocess
import tarfile
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]

SENTRUX_STAND_IN = """#!/usr/bin/env bash
set -euo pipefail
printf '%s|%s\\n' "$*" "${SENTRUX_SKIP_GRAMMAR_DOWNLOAD:-unset}" >> "$CALLS"
if [ "${FAIL_PLUGIN_INSTALL:-0}" = 1 ]; then
  exit 0
fi
if [ "$*" != "plugin add-standard" ]; then
  echo "unexpected sentrux call: $*" >&2
  exit 2
fi
if [ "${SENTRUX_SKIP_GRAMMAR_DOWNLOAD:-}" != 1 ]; then
  echo "sentrux would download grammars without SENTRUX_SKIP_GRAMMAR_DOWNLOAD" >&2
  exit 3
fi
for grammar in "$HOME"/.sentrux/plugins/*/grammars/*.so; do
  [ -e "$grammar" ] || continue
  plugin=$(dirname "$(dirname "$grammar")")
  printf '[plugin]\\nname = "%s"\\n' "$(basename "$plugin")" > "$plugin/plugin.toml"
  mkdir -p "$plugin/queries"
  printf '; tags\\n' > "$plugin/queries/tags.scm"
done
"""


def make_tar(path: Path, entries: dict[str, bytes], modes: dict[str, int] | None = None) -> None:
    with tarfile.open(path, "w:gz") as archive:
        for name, data in entries.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = (modes or {}).get(name, 0o644)
            info.mtime = 0
            archive.addfile(info, io.BytesIO(data))


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_install_step(tmp_path: Path, *, fail_plugin_install: bool = False):
    job = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())["jobs"]["quality-gate"]
    step = next(s for s in job["steps"] if s.get("name") == "Install pinned quality tools")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    curl_log = tmp_path / "curl.log"
    calls = tmp_path / "calls"
    (bin_dir / "curl").write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        'url="${@: -3:1}"\n'
        'out="${@: -1:1}"\n'
        'printf "%s\\n" "$url" >> "$CURLS"\n'
        'cp "$url" "$out"\n'
    )
    (bin_dir / "curl").chmod(0o755)
    (bin_dir / "sudo").write_text("#!/usr/bin/env bash\nexit 0\n")
    (bin_dir / "sudo").chmod(0o755)

    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    fallow = artifacts / "fallow"
    fallow.write_bytes(b"#!/bin/sh\nexit 0\n")
    sentrux = artifacts / "sentrux"
    sentrux.write_text(SENTRUX_STAND_IN)
    grammars = artifacts / "sentrux-grammars"
    make_tar(
        grammars,
        {"python/grammars/linux-x86_64.so": b"grammar"},
        {
            "python": 0o755,
            "python/grammars": 0o755,
            "python/grammars/linux-x86_64.so": 0o755,
        },
    )
    ratchet = artifacts / "ratchet"
    make_tar(
        ratchet,
        {"ratchet-v1/ratchet": b"#!/bin/sh\nexit 0\n"},
        {"ratchet-v1/ratchet": 0o755},
    )

    pins = {
        "tools": {
            "fallow": {"url": str(fallow), "sha256": digest(fallow)},
            "sentrux": {"url": str(sentrux), "sha256": digest(sentrux)},
            "sentrux-grammars": {"url": str(grammars), "sha256": digest(grammars)},
            "ratchet": {"url": str(ratchet), "sha256": digest(ratchet)},
        }
    }
    work = tmp_path / "work"
    (work / "nix/pkgs").mkdir(parents=True)
    (work / "nix/pkgs/pins.json").write_text(json.dumps(pins))
    runner_temp = tmp_path / "runner-temp"
    runner_temp.mkdir()
    home = tmp_path / "home"
    home.mkdir()
    github_path = tmp_path / "github-path"
    env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOME": str(home),
        "RUNNER_TEMP": str(runner_temp),
        "GITHUB_PATH": str(github_path),
        "CALLS": str(calls),
        "CURLS": str(curl_log),
        "FAIL_PLUGIN_INSTALL": "1" if fail_plugin_install else "0",
        "SENTRUX_SKIP_GRAMMAR_DOWNLOAD": job["env"]["SENTRUX_SKIP_GRAMMAR_DOWNLOAD"],
        "DO_NOT_TRACK": job["env"]["DO_NOT_TRACK"],
    }
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
    )
    return result, home, calls, curl_log, work, runner_temp


def test_quality_install_adds_plugins_beside_every_grammar(tmp_path):
    result, home, calls, curls, _, _ = run_install_step(tmp_path)
    assert result.returncode == 0, result.stderr
    plugin = home / ".sentrux/plugins/python"
    assert (plugin / "plugin.toml").is_file()
    assert (plugin / "queries/tags.scm").is_file()
    assert (plugin / "grammars/linux-x86_64.so").read_bytes() == b"grammar"
    assert calls.read_text().splitlines() == ["plugin add-standard|1"]
    assert len(curls.read_text().splitlines()) == 4


def test_quality_install_fails_when_standard_plugins_are_missing(tmp_path):
    result, home, _, _, _, _ = run_install_step(tmp_path, fail_plugin_install=True)
    assert result.returncode != 0
    assert not (home / ".sentrux/plugins/python/plugin.toml").exists()
