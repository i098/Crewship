
import getpass
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
import yaml

MAINTENANCE = Path(__file__).parents[1] / "blueprint/maintenance"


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
        "PATH": f"{bindir}:/usr/bin:/bin",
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
    """Run tasks/blaze_xfs.yml against a throwaway home: a stub findmnt, no root, no systemd."""
    root = Path(__file__).parents[1]
    (tmp / "templates").mkdir(exist_ok=True)
    for template in (root / "blueprint/ansible/templates").glob("*blaze*.j2"):
        (tmp / "templates" / template.name).write_text(template.read_text())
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
    assert "Restart=on-failure" in service
    assert (tmp / "libexec/crewship-blaze-xfs-clean").stat().st_mode & 0o111
    assert apply(tmp, home, mount) == 0


def test_apply_refuses_a_mount_that_is_not_xfs(host):
    tmp, mount, _ = host
    stub(tmp / "bin/findmnt", "echo ext4")
    with pytest.raises(AssertionError, match="must be an XFS mount"):
        apply(tmp, tmp / "home", mount)
