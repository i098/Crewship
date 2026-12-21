"""The PATH for a script under test: its stubs, then one declared toolset, then the host's system programs.

Tests run scripts with a fixed PATH so that a tool installed for one user, such as fdu or sentrux
in ~/.local/bin, cannot change the result. Each test used to write that PATH by hand as
/usr/bin:/bin, which holds every system program on Ubuntu but only env and sh on NixOS, so the
tests broke one at a time on NixOS hosts.

CREWSHIP_TEST_TOOLS names the bin folder of the pinned Nix test toolset (nix/pkgs/test-tools.nix).
CI and scripts/test-affected set it, so every host runs the same bash, coreutils, git and
util-linux. Without it, /usr/bin and /bin come next, then NixOS's /run/current-system/sw/bin,
which does not exist on Ubuntu. tests/test_host_path.py rejects a hand-written PATH in the tests.
"""

import os
from pathlib import Path

NIXOS_SYSTEM = Path("/run/current-system/sw/bin")


def host_path(*first) -> str:
    tools = os.environ.get("CREWSHIP_TEST_TOOLS")
    folders = [*map(str, first), *([tools] if tools else []), "/usr/bin", "/bin"]
    if NIXOS_SYSTEM.is_dir():
        folders.append(str(NIXOS_SYSTEM))
    return ":".join(folders)
