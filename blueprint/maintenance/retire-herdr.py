"""Retire this account's Crewship-managed Herdr files after Rex is ready."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HOME = Path.home()
UNITS = HOME / ".config/systemd/user"
BIN = HOME / ".local/bin"
SHARE = HOME / ".local/share/crewship"
STATE = HOME / ".local/state/crewship"


def local_homes(primary):
    yield primary
    registry = primary / "data/secondmates.md"
    if not registry.is_file():
        return
    for line in registry.read_text().splitlines():
        entry = re.match(r"- ([\w.-]+) - .*?\(home:\s*(/[^;]+);", line)
        if not entry or "remote:" in line:
            continue
        home = Path(entry[2].strip())
        marker = home / ".fm-secondmate-home"
        if marker.is_file() and marker.read_text().strip() == entry[1]:
            yield home


def units():
    for stem in ("herdr", "herdr-spaces", "herdr-prune-empty", "fm-main-stall-nudge"):
        for kind in ("service", "timer"):
            unit = UNITS / f"{stem}.{kind}"
            if unit.is_file() and not unit.is_symlink() and "Crewship managed" in unit.read_text():
                yield unit


def managed_files(homes, old_units):
    files = list(old_units)
    for unit in old_units:
        for wants in ("default.target.wants", "timers.target.wants"):
            link = UNITS / wants / unit.name
            if link.is_symlink() and link.resolve() == unit:
                files.append(link)
    binary = BIN / "herdr"
    managed_bin = binary.is_symlink() and binary.resolve().is_relative_to(SHARE / "tools/herdr")
    if managed_bin:
        files.append(binary)
    if managed_bin or old_units:
        files.extend(BIN / name for name in (
            "herdr-owner-guard", "herdr-patch", "herdr-spaces.py", "herdr-prune-empty.py",
            "herdr-sidebar-to-client.py", "fm-main-stall-nudge",
        ))
        files.extend(HOME / ".omp/agent/extensions" / name for name in (
            "herdr-omp-agent-state.ts", "crewship-herdr-sidebar.ts",
        ))
        for home in homes:
            files.append(home / "config/herdr-presentation-spaces")
            check = home / "state/stuck-composer.check.sh"
            if check.is_file() and not check.is_symlink() and "# Managed by Crewship" in check.read_text():
                files.append(check)
    return files


def backend_files(homes):
    backends = []
    for home in homes:
        backend = home / "config/backend"
        if backend.is_symlink():
            if backend.read_text().strip() in ("", "herdr"):
                sys.exit(f"Update the linked backend to rex before retrying: {backend}")
            continue
        if not backend.exists() or backend.read_text().strip() in ("", "herdr"):
            backends.append(backend)
    return backends


def replace_backend(backend, backup):
    backend.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if backend.exists():
        saved = backup / backend.relative_to("/")
        saved.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(backend, saved)
    with tempfile.NamedTemporaryFile("w", dir=backend.parent, delete=False) as stream:
        stream.write("rex\n")
    os.replace(stream.name, backend)


def retire(primary):
    homes = [h for h in local_homes(primary) if (h / ".git").exists()]
    old_units = list(units())
    files = managed_files(homes, old_units)
    backends = backend_files(homes)
    if not files and not backends:
        return False
    active = subprocess.run(["pgrep", "-u", str(os.getuid()), "-x", "herdr"], stdout=subprocess.DEVNULL)
    if active.returncode != 1:
        sys.exit("Herdr is active or its state is unknown. Finish live work, close Herdr sessions, "
                 "stop the old herdr.service, then rerun launch. No sessions were stopped.")
    if "--check" in sys.argv:
        return True
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix="before-rex-", dir=STATE))
    print(f"Previous Herdr files saved under {backup}", file=sys.stderr)
    for unit in old_units:
        if unit.suffix == ".timer" and "--offline" not in sys.argv:
            subprocess.run(["systemctl", "--user", "stop", unit.name], check=True)
    for backend in backends:
        replace_backend(backend, backup)
    for file in files:
        if file.is_file() or file.is_symlink():
            saved = backup / file.relative_to("/")
            saved.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(file, saved)
    return True


if __name__ == "__main__":
    print(json.dumps({"changed": retire(Path(sys.argv[1]))}))
