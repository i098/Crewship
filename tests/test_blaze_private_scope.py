import hashlib
import itertools
import os
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path

import pytest
from host_path import host_path

SCOPE = Path(__file__).resolve().parent.parent / "blueprint/maintenance/blaze-private-scope"


def _write_stub(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    path.chmod(0o755)


def _base_env(bindir: Path, runtime_dir: Path, blaze_home: str, private_root: Path) -> dict[str, str]:
    return {
        "PATH": host_path(bindir),
        "HOME": str(runtime_dir.parent / "home"),
        "XDG_RUNTIME_DIR": str(runtime_dir),
        "BLAZE_HOME": blaze_home,
        "BLAZE_PRIVATE_ROOTS": str(private_root),
        "LANG": "C.UTF-8",
    }


def test_bounded_scope_decision_matrix(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    shared_root = tmp_path / "shared"
    private_root.mkdir()
    shared_root.mkdir()
    bindir_bus = tmp_path / "bin-bus"
    bindir_nobus = tmp_path / "bin-nobus"
    bindir_bus.mkdir()
    bindir_nobus.mkdir()
    log = tmp_path / "systemd-run.log"
    _write_stub(bindir_bus / "systemd-run", f'printf "%s\\n" "$*" > "{log}"; shift; while [ "$1" != "--" ]; do shift; done; shift; exec "$@"')
    _write_stub(bindir_bus / "systemctl", "exit 0")
    _write_stub(bindir_nobus / "systemctl", "exit 0")
    target_cmd = tmp_path / "echo-arg"
    _write_stub(target_cmd, 'echo "ran:$*"')

    subcmds = ("build", "test", "check", "run", "bench", "serve", "version", "stop")
    homes = (
        ("empty", ""),
        ("root-itself", str(private_root)),
        ("shared", str(shared_root / "blaze-home")),
        ("private", str(private_root / "task-home")),
    )
    buses = (False, True)

    for (home_kind, home_val), subcmd, bus in itertools.product(homes, subcmds, buses):
        if log.exists():
            log.unlink()
        runtime = Path(tempfile.mkdtemp(dir="/tmp", prefix="bs-"))
        try:
            if bus:
                sock = socket.socket(socket.AF_UNIX)
                sock.bind(str(runtime / "bus"))
                sock.close()
            bindir = bindir_bus if bus else bindir_nobus
            env = _base_env(bindir, runtime, home_val, private_root)
            result = subprocess.run(
                [str(SCOPE), subcmd, str(target_cmd), "arg1"],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        finally:
            shutil.rmtree(runtime, ignore_errors=True)
        assert result.returncode == 0, result.stderr
        assert "ran:arg1" in result.stdout
        should_scope = home_kind == "private" and subcmd in ("build", "test", "check", "run", "bench", "serve") and bus
        assert log.exists() == should_scope, (home_kind, subcmd, bus, result.stdout, result.stderr)
        if should_scope:
            scope_line = log.read_text(encoding="utf-8").strip()
            expected_hash = hashlib.sha256(os.path.realpath(home_val).encode()).hexdigest()[:16]
            assert "--user --scope --quiet --collect" in scope_line
            assert f"--unit=blaze-private-{expected_hash}-" in scope_line
            assert "--property=MemoryHigh=12G" in scope_line
            assert "--property=MemoryMax=16G" in scope_line
            assert "--property=MemorySwapMax=0" in scope_line
            assert "--property=TasksMax=1024" in scope_line
            assert "--property=RuntimeMaxSec=7200s" in scope_line


def test_symlink_out_of_private_root_is_not_scoped(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    shared = tmp_path / "shared/blaze-home"
    private_root.mkdir()
    shared.mkdir(parents=True)
    link = private_root / "escape"
    link.symlink_to(shared)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    log = tmp_path / "systemd-run.log"
    _write_stub(bindir / "systemd-run", f'echo called > "{log}"; exit 9')
    runtime = tmp_path / "rt"
    runtime.mkdir()
    env = _base_env(bindir, runtime, str(link), private_root)
    env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/nonexistent"
    cmd = tmp_path / "ok"
    _write_stub(cmd, "echo direct")
    result = subprocess.run(
        [str(SCOPE), "build", str(cmd)],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0
    assert "direct" in result.stdout
    assert not log.exists()


def test_stop_stops_only_matching_private_scopes(tmp_path: Path) -> None:
    private_root = tmp_path / "private"
    private_root.mkdir()
    home = private_root / "task-a"
    scope_hash = hashlib.sha256(os.path.realpath(home).encode()).hexdigest()[:16]
    bindir = tmp_path / "bin"
    bindir.mkdir()
    stopped = tmp_path / "stopped.log"
    _write_stub(
        bindir / "systemctl",
        f'if [ "$2" = list-units ]; then '
        f'echo "blaze-private-{scope_hash}-101-abcd.scope loaded active running"; '
        f'elif [ "$2" = stop ]; then echo "$3" >> "{stopped}"; fi',
    )
    cmd = tmp_path / "stop-cmd"
    _write_stub(cmd, "exit 7")
    runtime = tmp_path / "rt"
    runtime.mkdir()
    env = _base_env(bindir, runtime, str(home), private_root)
    env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/tmp/fake-bus"
    result = subprocess.run(
        [str(SCOPE), "stop", str(cmd)],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 7
    assert stopped.read_text(encoding="utf-8").splitlines() == [
        f"blaze-private-{scope_hash}-101-abcd.scope"
    ]


def test_live_systemd_user_scope_applies_limits(tmp_path: Path) -> None:
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    if not shutil.which("systemd-run") or not (runtime / "bus").exists():
        pytest.skip("requires live systemd user bus")
    private_root = tmp_path / "private"
    private_root.mkdir()
    home = private_root / "live-home"
    scope_hash = hashlib.sha256(os.path.realpath(home).encode()).hexdigest()[:16]
    env = {
        **os.environ,
        "BLAZE_HOME": str(home),
        "BLAZE_PRIVATE_ROOTS": str(private_root),
        "BLAZE_PRIVATE_MEMORY_HIGH": "256M",
        "BLAZE_PRIVATE_MEMORY_MAX": "512M",
        "BLAZE_PRIVATE_MEMORY_SWAP_MAX": "0",
        "BLAZE_PRIVATE_TASKS_MAX": "64",
        "BLAZE_PRIVATE_RUNTIME_MAX": "120s",
    }
    probe = subprocess.run(
        [
            str(SCOPE),
            "serve",
            "sh",
            "-c",
            'cg=$(cat /proc/self/cgroup); unit=${cg##*/}; echo "$unit"; '
            'systemctl --user show "$unit" -p MemoryMax -p MemoryHigh -p MemorySwapMax -p TasksMax -p RuntimeMaxUSec',
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr
    lines = probe.stdout.strip().splitlines()
    assert lines[0].startswith(f"blaze-private-{scope_hash}-")
    props = dict(line.split("=", 1) for line in lines[1:] if "=" in line)
    assert props["MemoryHigh"] == str(256 * 1024 * 1024)
    assert props["MemoryMax"] == str(512 * 1024 * 1024)
    assert props["MemorySwapMax"] == "0"
    assert props["TasksMax"] == "64"
    assert props["RuntimeMaxUSec"] == "2min"
