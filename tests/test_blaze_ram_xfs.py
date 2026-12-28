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


PARENT_LAYOUTS = ["root-dir", "acct-dir", "symlink-to-root"]
TARGET_LAYOUTS = ["absent", "root-dir", "acct-dir", "symlink-to-victim", "file", "other-mount"]

PARENT_SETUP = {
    "root-dir": "mkdir -p /mnt/base/parent",
    "acct-dir": f"mkdir -p /mnt/base/parent && chown {ACCOUNT}:{ACCOUNT} /mnt/base/parent",
    "symlink-to-root": "mkdir -p /mnt/base/real && ln -s /mnt/base/real /mnt/base/parent",
}

TARGET_SETUP = {
    "absent": "",
    "root-dir": "mkdir -p /mnt/base/parent/blaze",
    "acct-dir": f"mkdir -p /mnt/base/parent/blaze && chown {ACCOUNT}:{ACCOUNT} /mnt/base/parent/blaze",
    "symlink-to-victim": "ln -s /mnt/victim /mnt/base/parent/blaze",
    "file": "touch /mnt/base/parent/blaze",
    "other-mount": "mkdir -p /mnt/base/parent/blaze && mount -t tmpfs other-mount /mnt/base/parent/blaze",
}


def run_case(tmp, parent_layout, target_layout, swap_before_unmount=False):
    bindir = tmp / "bin"
    bindir.mkdir()
    stub(bindir / "getent", f'[ "$2" = acct ] && echo "acct:x:{ACCOUNT}:"')
    stub(bindir / "losetup", 'echo "${@: -1}"')
    stub(bindir / "truncate", 'touch "${@: -1}"')
    stub(bindir / "mkfs.xfs", 'cp "$5" "$PWD/proto.used"; echo $(( $(cat mkfs.count 2>/dev/null || echo 0) + 1 )) > mkfs.count')
    real_mount = shutil.which("mount", path=host_path())
    stub(
        bindir / "mount",
        'nc=(); for a in "$@"; do [ "$a" = --no-canonicalize ] && nc=(--no-canonicalize); done\n'
        f'exec {real_mount} "${{nc[@]}}" -t tmpfs -o mode=0700,uid={ACCOUNT},gid={ACCOUNT} "${{@: -2:1}}" "${{@: -1}}"',
    )
    gc = tmp / "gc.json"
    gc.write_text('{"auto":true}\n')
    script = f"""
set -u
{real_mount} -t tmpfs -o mode=0755,uid=0,gid=0 case /mnt
cp -r {bindir} /mnt/bin
cp {gc} /mnt/gc.json
export PATH=/mnt/bin:$PATH
cd /mnt
mkdir -p base victim/mnt run
{real_mount} -t tmpfs victim-mount victim/mnt
{PARENT_SETUP[parent_layout]}
{TARGET_SETUP[target_layout]}
{HELPER} mount /mnt/base/parent/blaze {ACCOUNT} acct /mnt/run/cache.xfs /mnt/gc.json
echo "mount_rc=$?"
[ -e /mnt/run/cache.xfs ] && {{ {HELPER} mount /mnt/base/parent/blaze {ACCOUNT} acct /mnt/run/cache.xfs /mnt/gc.json; echo "second_mount_rc=$?"; }}
echo "after_mount:"; findmnt -n -r -o SOURCE,TARGET | grep -E 'cache.xfs|victim-mount|other-mount' | sed "s|$PWD/||g"
echo "victim_files=$(ls -A victim | tr '\\n' ' ')"
echo "victim_owner=$(stat -c %u victim)"
echo "mnt_owner_gc=$(stat -c %u /mnt/base/parent/blaze/gc.json 2>/dev/null)"
echo "mkfs_runs=$(cat mkfs.count 2>/dev/null || echo 0)"
{"mv /mnt/base/parent /mnt/base/oldparent && mkdir -p /mnt/base/parent && ln -s /mnt/victim/mnt /mnt/base/parent/blaze" if swap_before_unmount else ""}
{HELPER} unmount /mnt/base/parent/blaze /mnt/run/cache.xfs
echo "unmount_rc=$?"
echo "after_unmount:"; findmnt -n -r -o SOURCE,TARGET | grep -E 'cache.xfs|victim-mount|other-mount' | sed "s|$PWD/||g"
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


LAYOUTS = list(itertools.product(PARENT_LAYOUTS, TARGET_LAYOUTS))


@pytest.mark.parametrize(("parent_layout", "target_layout"), LAYOUTS)
def test_bounded_root_mount_accepts_only_root_owned_non_symlink_path(
    tmp_path, parent_layout, target_layout
):
    facts, done = run_case(tmp_path, parent_layout, target_layout)
    allowed = parent_layout == "root-dir" and target_layout in ("absent", "root-dir")
    assert facts["victim_files"] == "mnt", done.stderr
    assert facts["victim_owner"] == "0"
    if not allowed:
        assert facts["mount_rc"] != "0", (parent_layout, target_layout, facts, done.stderr)
        assert not any("cache.xfs" in line for line in facts["after_mount"]), facts
    else:
        assert facts["mount_rc"] == "0", done.stderr
        assert facts["second_mount_rc"] == "0", done.stderr
        assert facts["mkfs_runs"] == "1"
        assert sorted(facts["after_mount"]) == sorted(
            ["run/cache.xfs base/parent/blaze", "victim-mount victim/mnt"]
        )
        assert facts["mnt_owner_gc"] == str(ACCOUNT)
        assert "d--700 1000 1000" in facts["proto"]
        assert facts["unmount_rc"] == "0", done.stderr
        assert facts["after_unmount"] == ["victim-mount victim/mnt"]


def test_unmount_removes_its_own_mount_after_path_swap(tmp_path):
    facts, done = run_case(tmp_path, "root-dir", "root-dir", swap_before_unmount=True)
    assert facts["mount_rc"] == "0", done.stderr
    assert facts["unmount_rc"] == "0", done.stderr
    assert facts["after_unmount"] == ["victim-mount victim/mnt"]
