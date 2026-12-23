
import ctypes
import errno
import getpass
import hashlib
import importlib.machinery
import importlib.util
import itertools
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml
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


def apply(tmp, home, mount, *flags):
    """Run tasks/blaze_xfs.yml against a throwaway home: stub findmnt and io_uring probe, no root, no systemd."""
    root = Path(__file__).parents[1]
    (tmp / "templates").mkdir(exist_ok=True)
    for template in (root / "blueprint/ansible/templates").glob("*blaze*.j2"):
        (tmp / "templates" / template.name).write_text(template.read_text())
    uring_stub = tmp / "bin/blaze-uring-check"
    if not uring_stub.exists():
        stub(uring_stub, "exit 0")
    playbook = tmp / "play.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars_files": [str(f) for f in sorted((root / "blueprint/ansible/group_vars/all").glob("*.yml"))],
                    "tasks": [{"ansible.builtin.import_tasks": str(root / "blueprint/ansible/tasks/blaze_xfs.yml")}],
                    "handlers": [{"name": "x", "ansible.builtin.debug": {"msg": "x"}, "listen": "reload system systemd"}],
                }
            ]
        )
    )
    variables = {
        "ansible_become": False,
        "crewship_repo": str(root),
        "crewship_become_target": False,
        "crewship_group": subprocess.run(["id", "-gn"], capture_output=True, text=True).stdout.strip(),
        "crewship_blaze_xfs_unit_dir": str(tmp / "units"),
        "crewship_blaze_xfs_clean_bin": str(tmp / "libexec/crewship-blaze-xfs-clean"),
        "crewship_blaze_xfs_uring_check": str(uring_stub),
        "crewship": {
            "user": getpass.getuser(),
            "home": str(home),
            "start_services": False,
            "runner_up": {"build_gate": True, "blaze_xfs_mount": str(mount)},
        },
    }
    result = subprocess.run(
        [Path(sys.executable).parent / "ansible-playbook", "-i", "localhost,", str(playbook), "--extra-vars", json.dumps(variables), *flags],
        cwd=tmp,
        env={**os.environ, "PATH": f"{tmp / 'bin'}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return int(result.stdout.rsplit("changed=", 1)[1].split()[0])


def test_apply_writes_the_settings_cargo_home_and_units_and_a_second_run_changes_nothing(host):
    tmp, mount, _ = host
    home = tmp / "home"
    (home / ".cargo").mkdir(parents=True)
    (tmp / "units").mkdir()
    (tmp / "libexec").mkdir()
    (home / ".cargo/config.toml").write_text(
        '[build]\nrustc-workspace-wrapper = "/x/ra-jit-rustc"\nrustc-wrapper = "/x/sccache"\njobs = 24\n\n'
        '[target.x86_64-unknown-linux-gnu]\nrustflags = ["-C", "link-arg=-fuse-ld=mold"]\n'
    )
    stub(tmp / "bin/findmnt", "echo xfs")
    assert apply(tmp, home, mount) > 0
    cargo_home = home / ".local/share/crewship/tools/blaze/cargo-home"
    assert (cargo_home / "config.toml").read_text() == (
        '[build]\njobs = 24\n\n[target.x86_64-unknown-linux-gnu]\nrustflags = ["-C", "link-arg=-fuse-ld=mold"]\n'
    )
    assert (cargo_home / "registry").readlink() == home / ".cargo/registry"
    assert (home / ".config/blaze/xfs.env").read_text() == (
        f"BLAZE_XFS_MOUNT={mount}\nBLAZE_HOME={mount}/blaze-home\nXDG_CACHE_HOME={mount}/cache\nCARGO_HOME={cargo_home}\n"
    )
    for directory in ("blaze-home", "cache", "targets"):
        assert (mount / directory).is_dir()
    service = (tmp / "units/blaze-pinned.service").read_text()
    assert f"RequiresMountsFor={mount}" in service
    assert "ExecStartPre=" in service and "/blaze-bin toolchain" in service
    assert "TimeoutStartSec=300" in service
    assert "Restart=on-failure" in service
    assert (tmp / "libexec/crewship-blaze-xfs-clean").stat().st_mode & 0o111
    assert apply(tmp, home, mount) == 0


def test_apply_refuses_a_mount_that_is_not_xfs(host):
    tmp, mount, _ = host
    stub(tmp / "bin/findmnt", "echo ext4")
    with pytest.raises(AssertionError, match="must be an XFS mount"):
        apply(tmp, tmp / "home", mount)


def test_apply_refuses_an_incompatible_io_uring_kernel(host):
    tmp, mount, _ = host
    stub(tmp / "bin/findmnt", "echo xfs")
    stub(tmp / "bin/blaze-uring-check", "echo 'linux-image-generic-hwe-24.04' >&2; exit 1")
    with pytest.raises(AssertionError, match="linux-image-generic-hwe-24.04"):
        apply(tmp, tmp / "home", mount)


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
