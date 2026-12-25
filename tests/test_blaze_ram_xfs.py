"""infinitary-blaze-ram-xfs runs as root on <home>/.cache/blaze, a path the account controls.

Intent (follow-up to the Blaze RAM cache change): root must not follow an account symlink to
mount, chown or write outside the account's own files, or unmount another mount.

Each case runs the real helper as root of a private user namespace, with a second mapped uid
as the account. Only the loop device and mkfs are stand-ins: `mount` mounts a real tmpfs on
the target the helper passes, so a target that resolves through a symlink lands where the
kernel resolves it.
"""

import itertools
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from host_path import host_path

HELPER = Path(__file__).parents[1] / "blueprint/maintenance/infinitary-blaze-ram-xfs"
ACCOUNT = 1000


def subid_start(path):
    user = os.environ.get("USER") or subprocess.run(["id", "-un"], capture_output=True, text=True).stdout.strip()
    try:
        for line in Path(path).read_text().splitlines():
            name, start, count = line.split(":")
            if name in (user, str(os.getuid())) and int(count) > ACCOUNT:
                return int(start)
    except FileNotFoundError:
        pass
    return None


def unshare_prefix():
    uid, gid = subid_start("/etc/subuid"), subid_start("/etc/subgid")
    if uid is None or gid is None or not shutil.which("unshare"):
        return None
    prefix = [
        "unshare",
        f"--map-users=0:{os.getuid()}:1",
        f"--map-users={ACCOUNT}:{uid}:1",
        f"--map-groups=0:{os.getgid()}:1",
        f"--map-groups={ACCOUNT}:{gid}:1",
        "--setuid=0",
        "--setgid=0",
        "--mount",
        "--",
    ]
    probe = subprocess.run([*prefix, "setpriv", f"--reuid={ACCOUNT}", f"--regid={ACCOUNT}", "--clear-groups", "true"])
    return prefix if probe.returncode == 0 else None


PREFIX = unshare_prefix()
pytestmark = pytest.mark.skipif(PREFIX is None, reason="needs a user namespace with a second mapped uid (subuid)")


def stub(path, body):
    path.write_text(f"#!/bin/bash\n{body}\n")
    path.chmod(0o755)


# The account's layout of <home>/.cache and <home>/.cache/blaze before the helper runs.
CACHE_LAYOUTS = ["absent", "dir", "link-to-own-dir", "link-to-root-dir"]
BLAZE_LAYOUTS = ["absent", "dir", "link-to-own-dir", "link-to-root-dir", "link-to-root-mount", "link-to-file"]

SETUP = {
    "cache": {
        "absent": "",
        "dir": "mkdir home/.cache",
        "link-to-own-dir": "mkdir own/cache && ln -s ../own/cache home/.cache",
        "link-to-root-dir": "ln -s ../victim home/.cache",
    },
    "blaze": {
        "absent": "",
        "dir": "mkdir home/.cache/blaze",
        "link-to-own-dir": "mkdir own/blaze && ln -s $PWD/own/blaze home/.cache/blaze",
        "link-to-root-dir": "ln -s $PWD/victim home/.cache/blaze",
        "link-to-root-mount": "ln -s $PWD/victim/mnt home/.cache/blaze",
        "link-to-file": "touch own/file && ln -s $PWD/own/file home/.cache/blaze",
    },
}


# The kernel refuses to rename a mount point, but the account may rename its parent and put a
# symlink there whose blaze entry points at another mount.
SWAP_PARENT = (
    "as_account 'mv home/.cache own/oldcache && mkdir own/c2 && ln -s $PWD/victim/mnt own/c2/blaze"
    " && ln -s $PWD/own/c2 home/.cache'"
)


def run_case(tmp, cache, blaze, swap_before_mount=False, swap_before_unmount=False):
    """Build the layout as the account, run mount then unmount as root, and print what root touched."""
    bindir = tmp / "bin"
    bindir.mkdir()
    stub(bindir / "getent", f'[ "$2" = acct ] && echo "acct:x:{ACCOUNT}:"')
    stub(bindir / "losetup", 'echo "${@: -1}"')
    stub(bindir / "truncate", 'touch "${@: -1}"')
    stub(bindir / "mkfs.xfs", 'cp "$5" "$PWD/proto.used"; echo $(( $(cat mkfs.count 2>/dev/null || echo 0) + 1 )) > mkfs.count')
    # Mount a real tmpfs owned as mkfs's prototype says, on the very target the helper names.
    # Use mount from host_path() and forward --no-canonicalize so CI tests the pinned util-linux
    # (fd-based-mount) with the same target resolution the helper requests.
    # SWAP stands for the account replacing the path after the helper's check.
    stub(
        bindir / "mount",
        'if [ -n "${SWAP:-}" ]; then setpriv --reuid=1000 --regid=1000 --clear-groups sh -c '
        '"mv /mnt/home/.cache/blaze /mnt/own/old && ln -s /mnt/victim /mnt/home/.cache/blaze"; fi\n'
        'nc=(); for a in "$@"; do [ "$a" = --no-canonicalize ] && nc=(--no-canonicalize); done\n'
        f'exec {shutil.which("mount", path=host_path())} "${{nc[@]}}" -t tmpfs -o mode=0700,uid={ACCOUNT},gid={ACCOUNT} "${{@: -2:1}}" "${{@: -1}}"',
    )
    gc = tmp / "gc.json"
    gc.write_text('{"auto":true}\n')
    script = f"""
set -u
# A private tmpfs at /mnt: the account cannot pass through pytest's 0700 base folder, and /tmp may be noexec.
mount -t tmpfs -o mode=0755 case /mnt
cp -r {bindir} /mnt/bin
cp {gc} /mnt/gc.json
export PATH=/mnt/bin:$PATH
cd /mnt
mkdir -p home own victim/mnt run
chown {ACCOUNT}:{ACCOUNT} home own
mount -t tmpfs victim-mount victim/mnt
as_account() {{ setpriv --reuid={ACCOUNT} --regid={ACCOUNT} --clear-groups sh -c "$1"; }}
as_account '{SETUP["cache"][cache]}'
[ -e home/.cache ] && as_account '{SETUP["blaze"][blaze]}'
SWAP={"1" if swap_before_mount else ""} {HELPER} mount $PWD/home {ACCOUNT} acct $PWD/run/cache.xfs $PWD/gc.json
echo "mount_rc=$?"
# A second boot-time run must keep the mounted cache rather than mount a new one on top.
[ -e run/cache.xfs ] && {{ {HELPER} mount $PWD/home {ACCOUNT} acct $PWD/run/cache.xfs $PWD/gc.json; echo "second_mount_rc=$?"; }}
echo "after_mount:"; findmnt -n -r -o SOURCE,TARGET | grep -E 'cache.xfs|victim-mount' | sed "s|$PWD/||g"
echo "victim_files=$(ls -A victim | tr '\\n' ' ')"
echo "victim_owner=$(stat -c %u victim)"
echo "mnt_owner_gc=$(stat -c %u home/.cache/blaze/gc.json 2>/dev/null)"
echo "mkfs_runs=$(cat mkfs.count 2>/dev/null || echo 0)"
{SWAP_PARENT if swap_before_unmount else ""}
{HELPER} unmount $PWD/home $PWD/run/cache.xfs
echo "unmount_rc=$?"
echo "after_unmount:"; findmnt -n -r -o SOURCE,TARGET | grep -E 'cache.xfs|victim-mount' | sed "s|$PWD/||g"
echo "proto:"; cat proto.used 2>/dev/null
"""
    env = {"PATH": host_path(bindir), "HOME": str(tmp)}
    done = subprocess.run([*PREFIX, "bash", "-c", script], env=env, capture_output=True, text=True, timeout=60)
    return parse(done.stdout), done


def parse(out):
    facts, section = {}, None
    for line in out.splitlines():
        if line.endswith(":"):
            section = line[:-1]
            facts[section] = []
        elif "=" in line and " " not in line.split("=", 1)[0]:
            key, value = line.split("=", 1)
            facts[key] = value.strip()
            section = None
        elif section:
            facts[section].append(line)
    return facts


def account_owned_target(cache, blaze):
    """Where the cache may be mounted for this layout, or None when the helper must refuse."""
    if cache == "link-to-root-dir":
        return None  # the account cannot create .cache/blaze inside a root directory
    if blaze in ("link-to-root-dir", "link-to-root-mount", "link-to-file"):
        return None
    base = "own/cache" if cache == "link-to-own-dir" else "home/.cache"
    return "own/blaze" if blaze == "link-to-own-dir" else f"{base}/blaze"


LAYOUTS = [(c, b) for c, b in itertools.product(CACHE_LAYOUTS, BLAZE_LAYOUTS) if c != "absent" or b == "absent"]
LAYOUTS = [(c, b) for c, b in LAYOUTS if not (c == "link-to-root-dir" and b != "absent")]


@pytest.mark.parametrize(("cache", "blaze"), LAYOUTS)
def test_root_mounts_only_on_a_directory_the_account_owns(tmp_path, cache, blaze):
    facts, done = run_case(tmp_path, cache, blaze)
    expected = account_owned_target(cache, blaze)
    assert facts["victim_files"] == "mnt", done.stderr
    assert facts["victim_owner"] == "0"
    if expected is None:
        assert facts["mount_rc"] != "0"
        assert facts["after_mount"] == ["victim-mount victim/mnt"], done.stderr
    else:
        assert facts["mount_rc"] == "0", done.stderr
        assert facts["second_mount_rc"] == "0", done.stderr
        assert facts["mkfs_runs"] == "1"
        assert sorted(facts["after_mount"]) == sorted([f"run/cache.xfs {expected}", "victim-mount victim/mnt"])
        assert facts["mnt_owner_gc"] == str(ACCOUNT)
        assert "d--700 1000 1000" in facts["proto"]
        assert facts["unmount_rc"] == "0", done.stderr
        assert facts["after_unmount"] == ["victim-mount victim/mnt"]


def test_a_swap_after_the_check_does_not_move_the_mount_or_gc_json_to_the_new_target(tmp_path):
    facts, done = run_case(tmp_path, "dir", "dir", swap_before_mount=True)
    assert "run/cache.xfs own/old" in facts["after_mount"], done.stderr
    assert "victim-mount victim/mnt" in facts["after_mount"]
    assert len(facts["after_mount"]) == 2
    assert facts["victim_files"] == "mnt"
    assert facts["victim_owner"] == "0"


def test_unmount_removes_its_own_mount_and_leaves_the_one_the_path_now_points_at(tmp_path):
    facts, done = run_case(tmp_path, "dir", "dir", swap_before_unmount=True)
    assert facts["mount_rc"] == "0", done.stderr
    assert facts["unmount_rc"] == "0", done.stderr
    assert facts["after_unmount"] == ["victim-mount victim/mnt"]
