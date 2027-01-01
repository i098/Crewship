import itertools
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from host_path import host_path

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "blueprint/fleet/doctor/memory-guard.sh"
MIB = 1048576


@pytest.fixture
def guard(tmp_path):
    stub = tmp_path / "stub"
    (stub / "bin").mkdir(parents=True)
    procs = tmp_path / "proc"
    procs.mkdir()
    cgroup = tmp_path / "cgroup"
    cgroup.mkdir()
    mounts = tmp_path / "mounts"
    meminfo = tmp_path / "meminfo"
    ps_file = tmp_path / "ps.out"
    state = tmp_path / "state"
    values = stub / "values"
    values.write_text("")

    scripts = {
        "id": 'echo "${STUB_UID:-0}"',
        "timeout": 'while [ $# -gt 0 ]; do case "$1" in -k) shift 2 ;; -s|--signal) shift 2 ;; [0-9]*) shift ;; *) break ;; esac; done; exec "$@"',
        "flock": "exit 0",
        "mount": 'echo "$*" >> "$STUB/calls"',
        "wall": 'cat >> "$STUB/wall"',
    }
    for name, body in scripts.items():
        exe = stub / "bin" / name
        exe.write_text(f"#!/bin/sh\n{body}\n")
        exe.chmod(0o755)

    def go(*args, **env):
        e = {
            **{
                k: v
                for k, v in os.environ.items()
                if not k.startswith(("MEMORY_", "FM_HOME"))
            },
            "PATH": host_path(stub / "bin"),
            "STUB": str(stub),
            "MEMORY_MEMINFO": str(meminfo),
            "MEMORY_MOUNTS": str(mounts),
            "MEMORY_PROC": str(procs),
            "MEMORY_CGROUP_ROOT": str(cgroup),
            "MEMORY_PS_FILE": str(ps_file),
            "MEMORY_TMPFS_MAX_MIB": "512",
            "MEMORY_ALERT_AVAIL_MIB": "1200",
            "MEMORY_TMPFS_ALERT_PCT": "80",
            "MEMORY_REPEAT_MIN": "30",
            "MEMORY_SYSTEM_MIN_MIB": "1024",
            "MEMORY_SSH_MIN_MIB": "256",
            "MEMORY_TAILSCALE_MIN_MIB": "512",
            "MEMORY_INFINITARY_MIN_MIB": "512",
            "MEMORY_STATE_DIR": str(state),
            **{k: str(v) for k, v in env.items()},
        }
        r = subprocess.run(
            [str(SCRIPT), *args],
            env=e,
            capture_output=True,
            text=True,
            check=False,
        )
        calls = (stub / "calls").read_text() if (stub / "calls").exists() else ""
        inbox = (stub / "inbox").read_text() if (stub / "inbox").exists() else ""
        inbox_env = (stub / "inbox-env").read_text() if (stub / "inbox-env").exists() else ""
        wall = (stub / "wall").read_text() if (stub / "wall").exists() else ""
        master = (stub / "master").read_text() if (stub / "master").exists() else ""
        go.result = r
        go.calls = calls
        go.inbox = inbox
        go.inbox_env = inbox_env
        go.wall = wall
        go.master = master
        return r

    go.stub = stub
    go.procs = procs
    go.cgroup = cgroup
    go.mounts = mounts
    go.meminfo = meminfo
    go.state = state
    go.ps_file = ps_file

    def mem(total_mib=8192, avail_mib=4096):
        meminfo.write_text(
            f"MemTotal: {total_mib * 1024} kB\nMemAvailable: {avail_mib * 1024} kB\n"
        )

    def mounts_text(tmp_size="131869852k", shm_size="131869852k", tmp_fstype="tmpfs"):
        mounts.write_text(
            f"tmpfs /tmp {tmp_fstype} rw,nosuid,nodev,size={tmp_size},nr_inodes=1048576,inode64,usrquota 0 0\n"
            f"tmpfs /dev/shm tmpfs rw,nosuid,nodev,size={shm_size} 0 0\n"
        )

    def df(tmp_kb=0, shm_kb=0):
        df = stub / "bin" / "df"
        df.write_text(
            "#!/bin/sh\n"
            'case "$*" in\n'
            f'  *"/dev/shm"*) printf "Filesystem 1K-blocks Used Available Capacity Mounted on\\ntmpfs 1 {shm_kb} 1 0%% /dev/shm\\n" ;;\n'
            f'  *) printf "Filesystem 1K-blocks Used Available Capacity Mounted on\\ntmpfs 1 {tmp_kb} 1 0%% /tmp\\n" ;;\n'
            "esac\n"
        )
        df.chmod(0o755)

    def proc(pid, comm, adj=0, cgroup=None):
        d = procs / str(pid)
        d.mkdir(parents=True, exist_ok=True)
        (d / "comm").write_text(comm + "\n")
        (d / "oom_score_adj").write_text(f"{adj}\n")
        if cgroup is not None:
            (d / "cgroup").write_text(f"0::{cgroup}\n")
        return d

    def cg(rel, minimum=0):
        d = cgroup / rel
        d.mkdir(parents=True, exist_ok=True)
        (d / "memory.min").write_text(f"{minimum}\n")
        return d / "memory.min"

    def fm_inbox(exit_code=0):
        fm = tmp_path / "firstmate"
        (fm / "bin").mkdir(parents=True, exist_ok=True)
        script = fm / "bin" / "fm-inbox.sh"
        script.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\n" "$*" >> "{stub}/inbox"\n'
            f'printf "%s\\n" "$FM_HOME" >> "{stub}/inbox-env"\n'
            f"exit {exit_code}\n"
        )
        script.chmod(0o755)
        return fm

    def ps(lines):
        ps_file.write_text("".join(lines))

    go.mem = mem
    go.mounts_text = mounts_text
    go.df = df
    go.proc = proc
    go.cg = cg
    go.fm_inbox = fm_inbox
    go.ps = ps
    go.state_dir = state
    return go


def test_protects_services_and_caps_tmpfs(guard):
    guard.mem()
    guard.mounts_text()
    guard.df()
    guard.ps([])
    guard.cg("system.slice", 0)
    ssh = guard.cg("system.slice/crew-recovery-ssh.service", 0)
    tail = guard.cg("system.slice/tailmux.service", 0)
    inf = guard.cg(
        "user.slice/user-997.slice/user@997.service/app.slice",
        0,
    )
    inf_svc = guard.cg("system.slice/infinitary.service", 0)
    guard.proc(100, "infinitary", 500, "/user.slice/user-997.slice/user@997.service/app.slice/app-infinitary-1.scope")
    guard.proc(200, "sshd", 0)
    guard.proc(300, "tailmux", 500)
    guard.proc(400, "bash", 0)

    r = guard()

    assert r.returncode == 0, r.stderr
    assert (guard.cgroup / "system.slice/memory.min").read_text().strip() == str(1024 * MIB)
    assert ssh.read_text().strip() == str(256 * MIB)
    assert tail.read_text().strip() == str(512 * MIB)
    assert inf.read_text().strip() == str(512 * MIB)
    assert inf_svc.read_text().strip() == str(512 * MIB)
    assert (guard.procs / "100/oom_score_adj").read_text().strip() == "-900"
    assert (guard.procs / "200/oom_score_adj").read_text().strip() == "-900"
    assert (guard.procs / "300/oom_score_adj").read_text().strip() == "-900"
    assert (guard.procs / "400/oom_score_adj").read_text().strip() == "0"
    assert "remount,size=512M /tmp" in guard.calls
    assert guard.inbox == "" and guard.wall == ""


def test_tmpfs_size_is_capped_by_remount(guard):
    guard.mem()
    guard.mounts_text(tmp_size="131869852k", shm_size="131869852k")
    guard.df()
    guard.ps([])

    r = guard()

    assert r.returncode == 0, r.stderr
    assert "remount,size=512M /tmp" in guard.calls
    assert "remount,size=512M /dev/shm" in guard.calls


def test_each_tmpfs_limit_acts_on_its_own_mount_and_zero_means_none(guard):
    # CREW-307's card: a host keeps the /tmp limit with no limit on /dev/shm.
    guard.mem()
    guard.ps([])
    limits = (0, 512, 1024)
    for tmp_max, shm_max, size_mib, used_mib in itertools.product(
        limits, limits, (256, 2048), (100, 900)
    ):
        case = f"tmp={tmp_max} shm={shm_max} size={size_mib} used={used_mib}"
        for name in ("calls", "wall"):
            (guard.stub / name).unlink(missing_ok=True)
        shutil.rmtree(guard.state, ignore_errors=True)
        guard.mounts_text(tmp_size=f"{size_mib}m", shm_size=f"{size_mib}m")
        guard.df(shm_kb=used_mib * 1024)

        r = guard(MEMORY_TMPFS_MAX_MIB=tmp_max, MEMORY_SHM_MAX_MIB=shm_max)

        assert r.returncode == 0, (case, r.stderr)
        expected = [
            f"-o remount,size={limit}M {mount}"
            for mount, limit in (("/tmp", tmp_max), ("/dev/shm", shm_max))
            if 0 < limit < size_mib
        ]
        assert guard.calls.splitlines() == expected, case
        assert bool(guard.wall) == (shm_max > 0 and used_mib >= shm_max * 0.8), case


def test_tmpfs_already_at_or_below_cap_and_non_tmpfs_are_left_alone(guard):
    guard.mem()
    guard.mounts_text(tmp_size="524288k", shm_size="524288k", tmp_fstype="ext4")
    guard.df()
    guard.ps([])

    r = guard()

    assert r.returncode == 0, r.stderr
    assert guard.calls == ""


def test_low_memory_alert_names_largest_runs_tmpfs_and_limit(guard):
    guard.mem(total_mib=2000, avail_mib=900)
    guard.mounts_text()
    guard.df(tmp_kb=1024 * 100, shm_kb=1024 * 32)
    guard.ps(
        [
            "111 1048576 /opt/bin/matlab -batch run\n",
            "222 524288 python train.py\n",
            "333 262144 /usr/bin/blaze build //big\n",
            "444 1024 bash\n",
            "555 512 vim notes.txt\n",
        ]
    )
    guard.proc(111, "MATLAB", 0, "/user.slice/user-997.slice/session-123.scope")
    guard.proc(222, "python", 500, "/user.slice/user-997.slice/user@997.service/infinitary.slice/infinitary-crew.slice/infinitary-crew-a.slice/infinitary-task-a-1.scope")
    guard.fm_inbox()
    fm = guard.stub.parent / "firstmate"

    r = guard(FM_HOME=str(fm), MEMORY_RESERVE_MIB="1024", MEMORY_LIMIT_MIB="7168")

    assert r.returncode == 0, r.stderr
    assert "note --request-id memory-guard-" in guard.inbox
    assert "--json -- memory-guard:" in guard.inbox
    assert guard.inbox_env.strip() == str(fm)
    assert "1.1 GiB used of 2.0 GiB" in guard.inbox
    assert "900 MiB available" in guard.inbox
    assert "user.slice limit 7.0 GiB" in guard.inbox
    assert "tmpfs /tmp 100 MiB/512 MiB, /dev/shm 32 MiB/512 MiB" in guard.inbox
    assert "largest: 1.0 GiB MATLAB (pid 111, /opt/bin/matlab -batch run) [session-123.scope]" in guard.inbox
    assert "512 MiB python (pid 222, python train.py) [infinitary-task-a-1.scope]" in guard.inbox
    assert "blaze" in guard.inbox and "pid 444" in guard.inbox and "pid 555" not in guard.inbox
    assert (guard.state / "last-alert").exists()


def test_tmpfs_over_alert_share_alerts_even_when_ram_is_free(guard):
    guard.mem(total_mib=8192, avail_mib=6000)
    guard.mounts_text()
    guard.df(tmp_kb=1024 * 430)
    guard.ps(["1 1048576 init\n"])
    guard.proc(1, "init")
    guard.fm_inbox()
    fm = guard.stub.parent / "firstmate"

    r = guard(FM_HOME=str(fm))

    assert r.returncode == 0, r.stderr
    assert "tmpfs /tmp 430 MiB/512 MiB" in guard.inbox


def test_tmpfs_alert_ignores_non_tmpfs_mount(guard):
    guard.mem(total_mib=8192, avail_mib=6000)
    guard.mounts_text(tmp_fstype="ext4")
    guard.df(tmp_kb=1024 * 500)
    guard.ps([])

    r = guard()

    assert r.returncode == 0, r.stderr
    assert guard.inbox == "" and guard.wall == ""


def test_alert_repeats_only_after_the_interval(guard):
    guard.mem(total_mib=2000, avail_mib=900)
    guard.mounts_text()
    guard.df()
    guard.ps([])
    guard.fm_inbox()
    fm = guard.stub.parent / "firstmate"

    guard(FM_HOME=str(fm))
    first = guard.inbox
    guard(FM_HOME=str(fm))
    assert guard.inbox == first
    (guard.state / "last-alert").write_text(str(int(time.time()) - 1801))
    guard(FM_HOME=str(fm))
    assert guard.inbox.count("memory-guard:") == 2


def test_failed_inbox_send_is_retried_next_tick(guard):
    guard.mem(total_mib=2000, avail_mib=900)
    guard.mounts_text()
    guard.df()
    guard.ps([])
    guard.fm_inbox(exit_code=1)
    fm = guard.stub.parent / "firstmate"

    guard(FM_HOME=str(fm))

    assert not (guard.state / "last-alert").exists()


def test_notify_master_and_wall_fallbacks(guard):
    guard.mem(total_mib=2000, avail_mib=900)
    guard.mounts_text()
    guard.df()
    guard.ps([])
    master = guard.stub / "notify-master.sh"
    master.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{guard.stub}/master"\n')
    master.chmod(0o755)

    guard(MEMORY_NOTIFY_MASTER=str(master))
    assert "memory-guard:" in guard.master and "largest: none" in guard.master
    guard(MEMORY_STATE_DIR=str(guard.state_dir) + "-wall")
    assert "memory-guard:" in guard.wall


def test_dry_run_reports_without_changing_or_alerting(guard):
    guard.mem(total_mib=2000, avail_mib=900)
    guard.mounts_text()
    guard.df()
    guard.ps(["1 1048576 init\n"])
    guard.proc(1, "infinitary", 500, "/user.slice/user-997.slice/user@997.service/app.slice/app-infinitary-1.scope")
    app = guard.cg("user.slice/user-997.slice/user@997.service/app.slice", 0)
    guard.fm_inbox()
    fm = guard.stub.parent / "firstmate"

    r = guard("--dry-run", FM_HOME=str(fm))

    assert r.returncode == 0, r.stderr
    assert "would remount /tmp size=512M" in r.stdout
    assert "memory-guard:" in r.stdout and "largest: 1.0 GiB" in r.stdout
    assert app.read_text().strip() == "0"
    assert (guard.procs / "1/oom_score_adj").read_text().strip() == "500"
    assert guard.calls == "" and guard.inbox == "" and guard.wall == ""


def test_protect_only_never_alerts(guard):
    guard.mem(total_mib=2000, avail_mib=900)
    guard.mounts_text()
    guard.df()
    guard.ps([])
    guard.fm_inbox(exit_code=1)
    fm = guard.stub.parent / "firstmate"

    r = guard("--protect-only", FM_HOME=str(fm))

    assert r.returncode == 0, r.stderr
    assert guard.inbox == ""


def test_invalid_threshold_is_rejected(guard):
    r = guard(MEMORY_ALERT_AVAIL_MIB="lots")
    assert r.returncode == 2 and "not a whole number" in r.stderr


def test_missing_meminfo_is_an_error(guard):
    r = guard()
    assert r.returncode == 1 and "cannot read MemTotal" in r.stderr


def test_low_memory_alert_uses_infinitary_axi_when_fm_home_is_absent(guard):
    guard.mem(total_mib=2000, avail_mib=900)
    guard.mounts_text()
    guard.df()
    guard.ps([])
    axi = guard.stub / "bin" / "infinitary-axi"
    axi.write_text(f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{guard.stub}/axi"\n')
    axi.chmod(0o755)

    r = guard(MEMORY_NOTIFY_AXI=str(axi))

    assert r.returncode == 0, r.stderr
    log = (guard.stub / "axi").read_text()
    assert "note --json --request-id memory-guard-" in log
    assert "--source memory-guard -- memory-guard:" in log
    assert "largest: none" in log
    assert (guard.state / "last-alert").exists()
