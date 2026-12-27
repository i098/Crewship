import hashlib
import os
import subprocess
from pathlib import Path

import pytest
from host_path import host_path

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "blueprint/maintenance/crewship-memory-guard-install"
GUARD = ROOT / "blueprint/fleet/doctor/memory-guard.sh"


@pytest.fixture
def host(tmp_path):
    root = tmp_path / "root"
    (root / "proc").mkdir(parents=True)
    (root / "usr/bin").mkdir(parents=True)
    (root / "lib/systemd/system").mkdir(parents=True)
    stub = tmp_path / "stub"
    stub.mkdir()
    calls = stub / "calls"
    systemctl = stub / "systemctl"
    systemctl.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{calls}"\n')
    systemctl.chmod(0o755)
    earlyoom = root / "usr/bin/earlyoom"
    earlyoom.write_text("#!/bin/sh\nexit 0\n")
    earlyoom.chmod(0o755)
    (root / "lib/systemd/system/earlyoom.service").write_text("[Unit]\n")

    def write_mem(total_mib=23459, swap_mib=4096):
        (root / "proc/meminfo").write_text(
            f"MemTotal: {total_mib * 1024} kB\nSwapTotal: {swap_mib * 1024} kB\n"
        )

    def write_mounts(tmp_fstype="tmpfs", tmp_opts="rw,nosuid,nodev,noexec,size=129640952k"):
        (root / "proc/mounts").write_text(
            f"tmpfs /tmp {tmp_fstype} {tmp_opts} 0 0\n"
            "tmpfs /dev/shm tmpfs rw,nosuid,nodev 0 0\n"
        )

    write_mem()
    write_mounts()

    def go(*args, **env):
        e = {
            **os.environ,
            "PATH": host_path(stub),
            "CREWSHIP_MEMORY_GUARD_SYSTEMCTL": str(systemctl),
            **{k: str(v) for k, v in env.items()},
        }
        r = subprocess.run(
            [str(SCRIPT), *args, "--root", str(root), "--user", "crew"],
            env=e,
            capture_output=True,
            text=True,
            check=False,
        )
        go.result = r
        go.calls = calls.read_text() if calls.exists() else ""
        return r

    go.root = root
    go.stub = stub
    go.calls_file = calls
    go.write_mem = write_mem
    go.write_mounts = write_mounts
    return go


def tree(root):
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def test_installer_writes_crew_memory_guard_for_unmanaged_host(host):
    r = host("install")

    assert r.returncode == 0, r.stderr
    root = host.root
    assert (root / "etc/systemd/system/user.slice.d/60-crew-memory.conf").read_text() == (
        "[Slice]\nMemoryMax=21583M\n"
    )
    assert (root / "etc/systemd/system/system.slice.d/60-crew-memory.conf").read_text() == (
        "[Slice]\nMemoryMin=1024M\n"
    )
    for unit in ("ssh.service", "sshd.service", "crew-recovery-ssh.service"):
        assert (root / f"etc/systemd/system/{unit}.d/60-crew-memory.conf").read_text() == (
            "[Service]\nMemoryMin=256M\nOOMScoreAdjust=-900\n"
        )
    for unit in ("tailmux.service", "tailscaled.service", "crewship-tailscaled.service"):
        assert (root / f"etc/systemd/system/{unit}.d/60-crew-memory.conf").read_text() == (
            "[Service]\nMemoryMin=512M\nOOMScoreAdjust=-900\n"
        )
    for unit in ("infinitary.service", "com.getinfinitary.infinitary.run.service"):
        assert (root / f"etc/systemd/user/{unit}.d/60-crew-memory.conf").read_text() == (
            "[Service]\nMemoryMin=512M\nOOMScoreAdjust=-900\n"
        )
    assert (root / "etc/systemd/user/app.slice.d/60-crew-memory.conf").read_text() == (
        "[Slice]\nMemoryMin=512M\n"
    )
    tmp_mount = (root / "etc/systemd/system/tmp.mount.d/60-crew-memory.conf").read_text()
    assert "Options=mode=1777,strictatime,nosuid,nodev,noexec,size=3049M" in tmp_mount

    earlyoom = (root / "etc/systemd/system/crew-memory-earlyoom.service").read_text()
    assert (
        "ExecStart=/usr/bin/earlyoom -M 2445312,1921024 -s 100,100 -r 60 "
        "--ignore '^(sshd|sshd-session|ssh|tailmux|tailscaled|infinitary|systemd-journal)$'"
    ) in earlyoom
    assert "OOMScoreAdjust=-1000" in earlyoom and "Nice=-20" in earlyoom

    guard = (root / "etc/systemd/system/crew-memory-guard.service").read_text()
    for line in (
        "ExecStart=/bin/bash /usr/local/lib/crew-memory-guard/memory-guard.sh",
        "Environment=MEMORY_TMPFS_MAX_MIB=3049",
        "Environment=MEMORY_ALERT_AVAIL_MIB=3752",
        "Environment=MEMORY_RESERVE_MIB=1876",
        "Environment=MEMORY_LIMIT_MIB=21583",
        "Environment=MEMORY_TMPFS_ALERT_PCT=80",
        "Environment=MEMORY_ALERT_USER=crew",
        "Environment=MEMORY_NOTIFY_AXI=/usr/bin/infinitary-axi",
        "OOMScoreAdjust=-900",
    ):
        assert line in guard
    timer = (root / "etc/systemd/system/crew-memory-guard.timer").read_text()
    assert "OnUnitActiveSec=5s" in timer and "Unit=crew-memory-guard.service" in timer

    caps = (root / "usr/local/lib/crew-memory-guard/apply-caps.sh").read_text()
    assert "MemoryMax=21583M" in caps
    assert "MemoryMin=1024M" in caps
    assert "user_bytes=22631415808" in caps
    assert (root / "usr/local/lib/crew-memory-guard/memory-guard.sh").read_text() == GUARD.read_text()
    assert "user.slice MemoryMax=21583 MiB" in r.stdout
    assert "earlyoom -M 2445312,1921024" in r.stdout

    assert "daemon-reload" in host.calls
    assert "enable --now crew-memory-guard.timer crew-memory-earlyoom.service" in host.calls
    assert "restart crew-memory-earlyoom.service" in host.calls
    assert "enable crew-memory-caps.service" in host.calls
    assert "start crew-memory-caps.service" in host.calls
    assert "start crew-memory-guard.service" in host.calls
    assert "disable --now earlyoom.service" in host.calls
    assert "mask earlyoom.service" in host.calls
    assert (root / "var/lib/crew-memory-guard/masked-earlyoom-service").exists()
    undo = (root / "usr/local/lib/crew-memory-guard/UNDO").read_text()
    assert "systemctl set-property --runtime user.slice MemoryMax=infinity" in undo
    assert "mount -o remount,size=50% /tmp" in undo


def test_installer_is_idempotent_and_uninstall_removes_every_file(host):
    r = host("install")
    assert r.returncode == 0, r.stderr
    first = tree(host.root)

    r = host("install")
    assert r.returncode == 0, r.stderr
    assert tree(host.root) == first

    host.calls_file.unlink()
    r = host("uninstall")

    assert r.returncode == 0, r.stderr
    assert not (host.root / "usr/local/lib/crew-memory-guard").exists()
    assert not (host.root / "etc/systemd/system/crew-memory-guard.service").exists()
    assert not (host.root / "etc/systemd/system/crew-memory-guard.timer").exists()
    assert not (host.root / "etc/systemd/system/crew-memory-earlyoom.service").exists()
    assert not (host.root / "etc/systemd/system/crew-memory-caps.service").exists()
    assert not (host.root / "etc/systemd/system/user.slice.d").exists()
    assert not (host.root / "etc/systemd/system/tmp.mount.d").exists()
    assert not (host.root / "etc/systemd/user/com.getinfinitary.infinitary.run.service.d").exists()
    assert not (host.root / "etc/systemd/user/infinitary.service.d").exists()
    assert not (host.root / "etc/systemd/user/app.slice.d").exists()
    assert not (host.root / "var/lib/crew-memory-guard").exists()
    assert "disable --now crew-memory-guard.timer crew-memory-earlyoom.service" in host.calls
    assert "set-property --runtime user.slice MemoryMax=infinity" in host.calls
    assert "set-property --runtime system.slice MemoryMin=0" in host.calls
    assert "unmask earlyoom.service" in host.calls
    assert "daemon-reload" in host.calls


def test_installer_skips_tmp_mount_dropin_when_tmp_is_not_tmpfs(host):
    host.write_mounts(tmp_fstype="ext4", tmp_opts="rw,relatime")

    r = host("install")

    assert r.returncode == 0, r.stderr
    assert not (host.root / "etc/systemd/system/tmp.mount.d/60-crew-memory.conf").exists()
    guard = (host.root / "etc/systemd/system/crew-memory-guard.service").read_text()
    assert "Environment=MEMORY_TMPFS_MAX_MIB=3049" in guard


def test_installer_clamps_tmpfs_for_smaller_host(host):
    host.write_mem(total_mib=16384, swap_mib=0)

    r = host("install")

    assert r.returncode == 0, r.stderr
    assert (host.root / "etc/systemd/system/user.slice.d/60-crew-memory.conf").read_text() == (
        "[Slice]\nMemoryMax=15074M\n"
    )
    assert "size=2129M" in (
        host.root / "etc/systemd/system/tmp.mount.d/60-crew-memory.conf"
    ).read_text()


def test_installer_installs_earlyoom_when_missing(host):
    (host.root / "usr/bin/earlyoom").unlink()
    apt = host.stub / "apt-get"
    apt.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{host.stub}/apt"\n'
        f'if [ "$1" = "update" ]; then touch "{host.stub}/updated"; exit 0; fi\n'
        f'if [ "$1" = "install" ] && [ ! -e "{host.stub}/updated" ]; then echo "E: Unable to locate package earlyoom" >&2; exit 100; fi\n'
        f'mkdir -p "{host.root}/usr/bin"\n'
        f'printf "#!/bin/sh\\nexit 0\\n" > "{host.root}/usr/bin/earlyoom"\n'
        f'chmod 0755 "{host.root}/usr/bin/earlyoom"\n'
    )
    apt.chmod(0o755)

    r = host("install", CREWSHIP_MEMORY_GUARD_APT_GET=str(apt))

    assert r.returncode == 0, r.stderr
    log = (host.stub / "apt").read_text()
    assert log.count("install -y --no-install-recommends earlyoom") == 2
    assert "update" in log
    assert (host.root / "var/lib/crew-memory-guard/installed-earlyoom").exists()


def test_installer_uses_avoid_flag_on_older_earlyoom(host):
    earlyoom = host.root / "usr/bin/earlyoom"
    earlyoom.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = --help ]; then printf "  --avoid REGEX  avoid killing processes\\n"; fi\n'
        "exit 0\n"
    )
    earlyoom.chmod(0o755)

    r = host("install")

    assert r.returncode == 0, r.stderr
    unit = (host.root / "etc/systemd/system/crew-memory-earlyoom.service").read_text()
    assert "--avoid '^(sshd|sshd-session|ssh|tailmux|tailscaled|infinitary|systemd-journal)$'" in unit
    assert "--ignore" not in unit
