"""site/ is the crewship.si website: it must never reach a host or an image."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
HARBOR = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "site").rglob("*") if p.is_file())


def _docker_excludes(path, patterns):
    """Docker's .dockerignore rule: the last pattern matching the path or a parent decides."""
    parts = path.split("/")
    excluded = False
    for raw in patterns:
        negate = raw.startswith("!")
        glob = raw[negate:].strip("/")
        regex = (
            re.escape(glob).replace(r"\*\*", ".*").replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
        )
        if any(re.fullmatch(regex, "/".join(parts[:i])) for i in range(1, len(parts) + 1)):
            excluded = not negate
    return excluded


def test_harbor_never_reaches_an_image_or_a_host():
    assert HARBOR, "site/ has no files"

    # Images: the Dockerfile copies the whole build context, so .dockerignore must drop site/.
    patterns = [
        line.strip()
        for line in (ROOT / ".dockerignore").read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert [p for p in HARBOR if not _docker_excludes(p, patterns)] == []

    # Hosts: the Nix modules copy the checkout's named folders (crewship.repo), never site/.
    host = (ROOT / "nix/system/host.nix").read_text()
    fileset = re.search(r"repo = lib\.fileset\.toSource \{.*?fileset = lib\.fileset\.unions \[(.*?)\];", host, re.S)
    assert fileset, "nix/system/host.nix has no crewship.repo fileset"
    parts = [p.removeprefix("../../") for p in fileset.group(1).split()]
    assert parts, "the crewship.repo fileset names no path"
    assert [p for p in parts if p in (".", "") or p == "site" or p.startswith("site/")] == []
