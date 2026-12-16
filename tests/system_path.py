"""The PATH for a script under test that may use the host's system programs and nothing else.

Tests run scripts with PATH=/usr/bin:/bin so that a tool installed for one user, such as
fdu or sentrux in ~/.local/bin, cannot change the result. Ubuntu keeps every system
program there. NixOS keeps only env and sh there and links its system programs into
/run/current-system/sw/bin, so without that folder a script finds no bash, coreutils or git.
The folder does not exist on Ubuntu, so there the PATH stays /usr/bin:/bin.
"""

from pathlib import Path

NIXOS_SYSTEM = Path("/run/current-system/sw/bin")


def system_path(*first) -> str:
    folders = [*map(str, first), "/usr/bin", "/bin"]
    if NIXOS_SYSTEM.is_dir():
        folders.append(str(NIXOS_SYSTEM))
    return ":".join(folders)
