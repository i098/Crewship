
import ctypes
import errno
import hashlib
import importlib.machinery
import importlib.util
import itertools
import os
import subprocess
import time
from pathlib import Path

import pytest
from host_path import host_path

MAINTENANCE = Path(__file__).parents[1] / "blueprint/maintenance"


def load_uring_check():
    path = MAINTENANCE / "blaze-uring-check"
    loader = importlib.machinery.SourceFileLoader("blaze_uring_check", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def stub(path, body):
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


@pytest.fixture
def host(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "blaze").write_text((MAINTENANCE / "blaze-gate").read_text())
    (bindir / "blaze").chmod(0o755)
    stub(bindir / "blaze-bin", 'echo "home=$BLAZE_HOME cache=$XDG_CACHE_HOME cargo=$CARGO_HOME target=${CARGO_TARGET_DIR-} args=$*"')
    stub(bindir / "build-gate", 'exec "$@"')
    stub(bindir / "mountpoint", '[ -e "$2/.mounted" ]')
    stub(bindir / "fstrim", 'echo "fstrim $*"')
    mount = tmp_path / "mnt"
    mount.mkdir()
    (mount / ".mounted").touch()
    env_file = tmp_path / "xfs.env"
    env_file.write_text(
        f"BLAZE_XFS_MOUNT={mount}\nBLAZE_HOME={mount}/blaze-home\nXDG_CACHE_HOME={mount}/cache\nCARGO_HOME={tmp_path}/cargo-home\n"
    )
    env = {
        "PATH": host_path(bindir),
        "BLAZE_XFS_ENV": str(env_file),
        "BUILD_GATE_WORKER_SLOTS_FILE": str(tmp_path / "unused"),
    }
    return tmp_path, mount, env


def run(args, env, cwd, script="bin/blaze", root=None):
    return subprocess.run(
        [str((root or cwd) / script), *args], env=env, cwd=cwd, capture_output=True, text=True, timeout=20
    )


def test_a_build_gets_its_own_target_on_the_mount_even_when_the_caller_sets_one(host):
    tmp, mount, env = host
    work = tmp / "lane/apps/crewboard"
    work.mkdir(parents=True)
    done = run(["build", "--release"], {**env, "CARGO_TARGET_DIR": "/elsewhere"}, work, root=tmp)
    name = hashlib.sha256(str(work.resolve()).encode()).hexdigest()[:16]
    target = mount / "targets" / name
    assert done.returncode == 0, done.stderr
    assert f"target={target} " in done.stdout
    assert f"home={mount}/blaze-home cache={mount}/cache cargo={tmp}/cargo-home " in done.stdout
    assert (target / "source").read_text() == f"{work.resolve()}\n"


def test_other_subcommands_find_the_daemon_without_a_target(host):
    tmp, mount, env = host
    done = run(["status"], env, tmp)
    assert f"home={mount}/blaze-home " in done.stdout
    assert "target= " in done.stdout
    assert not (mount / "targets").exists()


def test_a_build_fails_when_the_mount_is_missing_and_nothing_is_written_under_it(host):
    tmp, mount, env = host
    (mount / ".mounted").unlink()
    done = run(["build"], env, tmp)
    assert done.returncode == 1
    assert "is not mounted" in done.stderr
    assert not (mount / "targets").exists()


def test_only_real_builds_wait_in_the_build_line_and_only_help_skips_the_output_lock(host):
    tmp, _, env = host
    stub(tmp / "bin/build-gate", 'echo queued\nexec "$@"')
    stub(tmp / "bin/blaze-output-lock", 'echo locked\nshift\nexec "$@"')

    def check(args, queued, locked):
        done = run(list(args), env, tmp)
        assert done.returncode == 0, done.stderr
        *marks, last = done.stdout.splitlines()
        assert ("queued" in marks, "locked" in marks) == (queued, locked), args
        assert last.endswith(f"args={' '.join(args)}"), args

    words = ["build", "run", "foo", "--bin", "--help", "-h", "--", "--helper"]
    for length in range(4):
        for args in itertools.product(words, repeat=length):
            own = list(itertools.takewhile(lambda word: word != "--", args))
            # run's first bare word is its program argument, unless `--bin` takes it as its value.
            if own[:1] == ["run"]:
                for at in range(1, len(own)):
                    if not own[at].startswith("-") and own[at - 1] != "--bin":
                        own = own[:at]
                        break
            helps = any(word in ("-h", "--help") for word in own)
            sub = args[0] if args else ""
            check(args, sub == "build" and not helps, sub in ("build", "run") and not helps)

    check(["run", "--bin", "foo", "--help"], queued=False, locked=False)
    check(["run", "--bin", "x", "foo", "--help"], queued=False, locked=True)


def test_without_the_settings_file_the_shim_leaves_the_environment_alone(host):
    tmp, mount, env = host
    done = run(["build"], {**env, "BLAZE_XFS_ENV": str(tmp / "absent")}, tmp)
    assert done.stdout.startswith("home= cache= cargo= target= ")
    assert not (mount / "targets").exists()


def lane_target(mount, name, source, age_hours):
    target = mount / "targets" / name
    target.mkdir(parents=True)
    if source is not None:
        (target / "source").write_text(f"{source}\n")
        stamp = time.time() - age_hours * 3600
        os.utime(target / "source", (stamp, stamp))
    return target


def clean(mount, env):
    return subprocess.run(
        [str(MAINTENANCE / "blaze-xfs-clean"), str(mount)], env=env, capture_output=True, text=True, timeout=20
    )


def test_clean_removes_only_old_targets_whose_source_is_gone_then_trims(host):
    tmp, mount, env = host
    alive = tmp / "pool/1/app"
    alive.mkdir(parents=True)
    returned = tmp / "pool/2/app"  # parent pool/2 exists, the copy is gone
    (tmp / "pool/2").mkdir()
    gone_disk = tmp / "unmounted/3/app"  # parent missing too: maybe an unmounted disk
    kept = {
        "alive": lane_target(mount, "a", alive, 72),
        "recent": lane_target(mount, "c", returned, 1),
        "no-source-file": lane_target(mount, "d", None, 72),
        "disk-gone": lane_target(mount, "e", gone_disk, 72),
    }
    orphan = lane_target(mount, "b", returned, 72)
    done = clean(mount, env)
    assert done.returncode == 0, done.stderr
    assert not orphan.exists()
    assert all(path.exists() for path in kept.values())
    assert f"fstrim -v {mount}" in done.stdout


def test_clean_does_nothing_when_the_image_is_not_mounted(host):
    tmp, mount, env = host
    (mount / ".mounted").unlink()
    orphan = lane_target(mount, "b", tmp / "gone", 72)
    done = clean(mount, env)
    assert done.returncode == 1
    assert orphan.exists()
    assert "fstrim" not in done.stdout


def _assert_setup_error(mod, setup_err: int, kernel: str) -> None:
    last_errno = 0
    closed = []

    def fake_syscall(nr, *args):
        nonlocal last_errno
        assert nr == mod.SYS_IO_URING_SETUP
        last_errno = setup_err
        return -1

    code, msg = mod.check_io_uring(
        syscall=fake_syscall,
        get_errno=lambda: last_errno,
        close_fd=closed.append,
        release=kernel,
    )
    assert closed == [] and kernel in msg
    if setup_err == errno.ENOMEM:
        assert code == 0 and "warning" in msg
        return
    assert code == 1
    expected = {errno.EPERM: "kernel.io_uring_disabled=0", errno.ENOSYS: "io_uring is unavailable", errno.EOPNOTSUPP: "io_uring is unavailable"}
    if setup_err in expected:
        assert expected[setup_err] in msg


def _register_syscall(mod, reg_err: int, zero_err: int, one_err: int, state: dict):
    def fake_syscall(nr, *args):
        if nr == mod.SYS_IO_URING_SETUP:
            return 7
        fd, opcode, reg_ref, nr_args = args
        assert nr == mod.SYS_IO_URING_REGISTER and fd == 7 and nr_args == 1
        reg = ctypes.cast(reg_ref, ctypes.POINTER(mod.IoUringBufReg)).contents
        if opcode == mod.IORING_REGISTER_PBUF_RING:
            assert reg.ring_addr != 0 and reg.ring_addr % 4096 == 0
            assert reg.ring_entries == mod.PBUF_RING_ENTRIES and reg.bgid == mod.PBUF_BGID
            assert reg.flags == 0 and tuple(reg.resv) == (0, 0, 0)
            state["errno"] = reg_err
            return 0 if reg_err == 0 else -1
        assert opcode == mod.IORING_UNREGISTER_PBUF_RING
        resv = tuple(reg.resv)
        state["unreg"].append(resv)
        state["errno"] = zero_err if resv == (0, 0, 0) else one_err
        return 0 if state["errno"] == 0 else -1

    return fake_syscall


def _assert_register_outcome(mod, reg_err: int, zero_err: int, one_err: int, kernel: str) -> None:
    state = {"errno": 0, "unreg": []}
    closed = []
    code, msg = mod.check_io_uring(
        syscall=_register_syscall(mod, reg_err, zero_err, one_err, state),
        get_errno=lambda: state["errno"],
        close_fd=closed.append,
        release=kernel,
    )
    assert closed == [7]
    if reg_err == 0:
        assert code == 0 and msg == "" and state["unreg"] == []
    elif reg_err == errno.ENOMEM:
        assert code == 0 and "warning" in msg and kernel in msg and state["unreg"] == []
    elif reg_err == errno.EINVAL:
        inverted = zero_err == errno.EINVAL and one_err == errno.ENOENT
        assert code == 1 and kernel in msg and "linux-image-generic-hwe-24.04" in msg
        assert state["unreg"] == [(0, 0, 0), (1, 0, 0)]
        assert ("rejects zeroed reserved fields" in msg) == inverted
    else:
        assert code == 1 and kernel in msg and state["unreg"] == []


def test_blaze_uring_check_rule_accepts_only_ok_or_transient_enomem():
    """Bounded check: blaze-uring-check exits 0 iff IORING_REGISTER_PBUF_RING succeeds or returns ENOMEM."""
    mod = load_uring_check()
    kernel = "6.8.0-155-generic"
    for setup_err in (errno.ENOMEM, errno.EPERM, errno.ENOSYS, errno.EOPNOTSUPP, errno.EINVAL, errno.EACCES):
        _assert_setup_error(mod, setup_err, kernel)
    reg_errors = (0, errno.ENOMEM, errno.EINVAL, errno.EFAULT, errno.EEXIST)
    unreg_errors = (0, errno.ENOENT, errno.EINVAL, errno.EPERM)
    for reg_err, zero_err, one_err in itertools.product(reg_errors, unreg_errors, unreg_errors):
        _assert_register_outcome(mod, reg_err, zero_err, one_err, kernel)
