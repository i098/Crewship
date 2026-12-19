"""A configured data mount and test data location for the usage tests."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def usage_mount():
    """Return a separate filesystem mount above the checkout, and a directory for test data.

    usage.py requires the data directory to sit on the configured mount's filesystem.
    A sandbox bind mount between the checkout and the host root, such as the private
    HOME over the real HOME, is not that filesystem, so only an ancestor with the
    checkout's device qualifies. On a root-backed checkout, /dev/shm is a writable
    separate mount, as in CI.
    """
    mount = next(
        (path for path in ROOT.parents
         if path.is_mount() and path != Path("/")
         and path.stat().st_dev == ROOT.stat().st_dev),
        None,
    )
    if mount is not None:
        return mount, ROOT
    if os.path.ismount("/dev/shm") and os.access("/dev/shm", os.W_OK):
        return Path("/dev/shm"), Path("/dev/shm")
    return None, None
