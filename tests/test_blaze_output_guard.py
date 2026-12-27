import fcntl
import json
import os
import random
import re
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

from host_path import host_path

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "blueprint/maintenance/blaze-output-guard"
LOCK = ROOT / "blueprint/maintenance/blaze-output-lock"
GATE = ROOT / "blueprint/maintenance/blaze-gate"
INTENT = "CREW-300: prune Blaze outputs everywhere and enforce a hard size cap without deleting active builds"


def set_age(path: Path, age_seconds: float) -> None:
    timestamp = time.time() - age_seconds
    for current, dirs, files in os.walk(path, topdown=False):
        for name in files:
            os.utime(Path(current) / name, (timestamp, timestamp), follow_symlinks=False)
        for name in dirs:
            os.utime(Path(current) / name, (timestamp, timestamp), follow_symlinks=False)
        os.utime(current, (timestamp, timestamp), follow_symlinks=False)


def make_tree(
    path: Path,
    size: int,
    age_seconds: float,
    *,
    record: bool = True,
    cachedir: bool = False,
    rustc_info: bool = False,
) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / "blob.bin").write_bytes(b"x" * size)
    if record:
        used_ns = int((time.time() - age_seconds) * 1_000_000_000)
        (path / ".blaze-record").write_text(
            json.dumps({"format": 1, "checkout": None, "used_ns": used_ns, "profiles": []}),
            encoding="utf-8",
        )
    if cachedir:
        (path / "CACHEDIR.TAG").write_bytes(b"Signature: 8a477f597d28d172789f06886806bc55\n")
    if rustc_info:
        (path / ".rustc_info.json").write_text("{}", encoding="utf-8")
    set_age(path, age_seconds)
    return path


def tree_bytes(path: Path) -> int:
    total = 0
    for current, _dirs, files in os.walk(path):
        for name in files:
            try:
                info = (Path(current) / name).lstat()
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
    return total


def guard_env(home: Path) -> dict[str, str]:
    env = {
        "HOME": str(home),
        "PATH": host_path(Path("/usr/bin")),
        "LANG": "C.UTF-8",
    }
    return env


def run_guard(
    tmp_path: Path,
    *args: str,
    cache_roots: list[Path] | None = None,
    scan_roots: list[Path] | None = None,
    registry: Path | None = None,
    proc_root: Path | None = None,
    home: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    home_dir = home or (tmp_path / "home")
    home_dir.mkdir(parents=True, exist_ok=True)
    command = [sys.executable, str(GUARD)]
    for cache_root in cache_roots or []:
        if cache_root.exists():
            command.extend(["--cache-root", str(cache_root)])
    for scan_root in scan_roots or []:
        command.extend(["--scan-root", str(scan_root)])
    if registry is not None:
        command.extend(["--registry", str(registry)])
    if proc_root is not None:
        command.extend(["--proc-root", str(proc_root)])
    command.extend(args)
    return subprocess.run(
        command,
        env=guard_env(home_dir),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


STANDIN_DAEMON = r"""
import os
import signal
import sys
import time

pid = os.getpid()
status = os.path.join(os.environ["STANDIN_FAKE_PROC"], str(pid), "status")


def stop(*_args):
    try:
        with open(status, encoding="utf-8") as handle:
            text = handle.read()
        with open(status, "w", encoding="utf-8") as handle:
            handle.write(text.replace("State:\tS", "State:\tZ"))
    except OSError:
        pass
    sys.exit(0)


signal.signal(signal.SIGTERM, stop)
print("ready", flush=True)
time.sleep(300)
"""


def write_blaze_stub(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" != stop ]; then exit 2; fi\n"
        "if [ -f \"$BLAZE_HOME/.stop-fails\" ]; then exit 1; fi\n"
        "if [ -f \"$BLAZE_HOME/.stop-silent\" ]; then exit 0; fi\n"
        "pid=$(cat \"$BLAZE_HOME/v2/serve.lock\" 2>/dev/null) || exit 1\n"
        "kill -TERM \"$pid\" 2>/dev/null || exit 1\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def make_proc_entry(
    proc_root: Path,
    pid: int,
    cmdline: list[str],
    environ: list[str],
    *,
    state: str = "S",
    ppid: int = 1,
    cwd: Path | None = None,
    fds: list[Path] | None = None,
) -> Path:
    entry = proc_root / str(pid)
    (entry / "fd").mkdir(parents=True, exist_ok=True)
    (entry / "cmdline").write_bytes(b"\0".join(item.encode() for item in cmdline) + b"\0")
    (entry / "environ").write_bytes(b"\0".join(item.encode() for item in environ) + b"\0")
    (entry / "status").write_text(
        f"Name:\tblaze\nState:\t{state}\nPPid:\t{ppid}\n", encoding="utf-8"
    )
    if cwd is not None:
        (entry / "cwd").symlink_to(cwd)
    for index, target in enumerate(fds or []):
        (entry / "fd" / str(index + 3)).symlink_to(target)
    return entry


def make_private_home(path: Path, pid: int) -> None:
    (path / "v2").mkdir(parents=True, exist_ok=True)
    (path / "v2" / "serve.lock").write_text(f"{pid}\n", encoding="utf-8")
    (path / "v2.sock").touch()
    (path / ".blaze-collector").write_text("blaze serve\n", encoding="utf-8")
    (path / "v2" / "state.bin").write_bytes(b"x" * 4096)


def start_standin_daemon(
    tmp_path: Path,
    proc_root: Path,
    home: Path,
    stub: Path,
    *,
    extra_cmdline: list[str] | None = None,
    create_home: bool = True,
    cmdline_prefix: list[str] | None = None,
) -> subprocess.Popen[str]:
    script = tmp_path / "standin_daemon.py"
    script.write_text(STANDIN_DAEMON, encoding="utf-8")
    process = subprocess.Popen(
        [sys.executable, str(script)],
        env={**os.environ, "STANDIN_FAKE_PROC": str(proc_root)},
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    assert process.stdout is not None
    assert process.stdout.readline().strip() == "ready"
    if create_home:
        make_private_home(home, process.pid)
    prefix = cmdline_prefix if cmdline_prefix is not None else [str(stub)]
    cmdline = [*prefix, "serve", "--socket", str(home / "v2.sock")]
    make_proc_entry(
        proc_root,
        process.pid,
        cmdline + (extra_cmdline or []),
        [f"BLAZE_HOME={home}"],
        ppid=1,
        cwd=home,
    )
    return process


def finish_standin(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def daemon_guard(
    tmp_path: Path,
    private_root: Path,
    proc_root: Path,
    *args: str,
    scan_root: Path | None = None,
    cache_roots: list[Path] | None = None,
) -> subprocess.CompletedProcess[str]:
    scan = scan_root or (tmp_path / "empty-scan")
    scan.mkdir(parents=True, exist_ok=True)
    return run_guard(
        tmp_path,
        "--max-bytes",
        "1000000000",
        "--private-daemon-root",
        str(private_root),
        "--daemon-stop-timeout",
        "2",
        *args,
        cache_roots=cache_roots or [],
        scan_roots=[scan],
        registry=tmp_path / "registry.txt",
        proc_root=proc_root,
        home=tmp_path / "home",
    )


def test_crew_329_idle_private_daemon_stops_and_home_is_removed(tmp_path: Path) -> None:
    proc_root = tmp_path / "proc"
    proc_root.mkdir()
    private = tmp_path / "private"
    private.mkdir()
    stub = tmp_path / "bin/blaze"
    write_blaze_stub(stub)
    home = private / "task-home"
    process = start_standin_daemon(tmp_path, proc_root, home, stub)
    try:
        result = daemon_guard(tmp_path, private, proc_root, "--active-seconds", "0")
        assert result.returncode == 0, result.stderr
        assert not home.exists()
        assert process.wait(timeout=5) == 0
        assert f"stop_private_daemon pid={process.pid}" in result.stdout
        assert f"remove_private_home home={home}" in result.stdout
    finally:
        finish_standin(process)


def test_crew_329_private_daemon_waits_for_idle_window_before_stopping(
    tmp_path: Path,
) -> None:
    proc_root = tmp_path / "proc"
    proc_root.mkdir()
    private = tmp_path / "private"
    private.mkdir()
    stub = tmp_path / "bin/blaze"
    write_blaze_stub(stub)
    home = private / "task-home"
    process = start_standin_daemon(tmp_path, proc_root, home, stub)
    try:
        first = daemon_guard(tmp_path, private, proc_root, "--active-seconds", "300")
        assert first.returncode == 0, first.stderr
        assert home.exists()
        assert process.poll() is None
        assert "reason=idle_wait" in first.stdout
        state_path = tmp_path / "blaze-private-daemons.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        assert state[str(home)]["pid"] == process.pid
        state[str(home)]["since"] = time.time() - 400
        state_path.write_text(json.dumps(state), encoding="utf-8")
        second = daemon_guard(tmp_path, private, proc_root, "--active-seconds", "300")
        assert second.returncode == 0, second.stderr
        assert not home.exists()
        assert process.wait(timeout=5) == 0
        assert f"stop_private_daemon pid={process.pid}" in second.stdout
    finally:
        finish_standin(process)


def test_crew_329_shared_daemon_homes_are_never_stopped(tmp_path: Path) -> None:
    proc_root = tmp_path / "proc"
    proc_root.mkdir()
    stub = tmp_path / "bin/blaze"
    write_blaze_stub(stub)
    shared = tmp_path / "home/blaze-home"
    cache = tmp_path / "home/.cache/blaze"
    shared.mkdir(parents=True)
    cache.mkdir(parents=True)
    first = start_standin_daemon(tmp_path, proc_root, shared, stub)
    second = start_standin_daemon(tmp_path, proc_root, cache, stub)
    try:
        result = daemon_guard(tmp_path, tmp_path, proc_root, "--active-seconds", "0")
        assert result.returncode == 0, result.stderr
        assert shared.exists() and cache.exists()
        assert first.poll() is None and second.poll() is None
        assert "stop_private_daemon" not in result.stdout
    finally:
        finish_standin(first)
        finish_standin(second)


def test_crew_329_other_tools_and_undeclared_folders_are_never_stopped(
    tmp_path: Path,
) -> None:
    proc_root = tmp_path / "proc"
    proc_root.mkdir()
    private = tmp_path / "private"
    private.mkdir()
    stub = tmp_path / "bin/blaze"
    write_blaze_stub(stub)
    other_home = private / "other-tool"
    other = start_standin_daemon(
        tmp_path,
        proc_root,
        other_home,
        stub,
        cmdline_prefix=[str(tmp_path / "bin/other-daemon")],
    )
    stale_home = private / "stale-lock"
    stale = start_standin_daemon(tmp_path, proc_root, stale_home, stub)
    (stale_home / "v2/serve.lock").write_text("999999\n", encoding="utf-8")
    missing_home = private / "missing-lock"
    missing = start_standin_daemon(tmp_path, proc_root, missing_home, stub)
    (missing_home / "v2/serve.lock").unlink()
    try:
        result = daemon_guard(tmp_path, private, proc_root, "--active-seconds", "0")
        assert result.returncode == 0, result.stderr
        assert other_home.exists() and stale_home.exists() and missing_home.exists()
        assert other.poll() is None and stale.poll() is None and missing.poll() is None
        assert "stop_private_daemon" not in result.stdout
    finally:
        finish_standin(other)
        finish_standin(stale)
        finish_standin(missing)


def test_crew_329_daemon_with_client_holding_folder_open_is_kept(
    tmp_path: Path,
) -> None:
    proc_root = tmp_path / "proc"
    proc_root.mkdir()
    private = tmp_path / "private"
    private.mkdir()
    stub = tmp_path / "bin/blaze"
    write_blaze_stub(stub)
    home = private / "task-home"
    process = start_standin_daemon(tmp_path, proc_root, home, stub)
    make_proc_entry(
        proc_root,
        4242,
        ["blaze", "build", "--release"],
        ["PATH=/bin"],
        ppid=1,
        fds=[home / "v2/state.bin"],
    )
    try:
        result = daemon_guard(tmp_path, private, proc_root, "--active-seconds", "0")
        assert result.returncode == 0, result.stderr
        assert home.exists()
        assert process.poll() is None
        assert "reason=busy" in result.stdout
        assert "stop_private_daemon" not in result.stdout
    finally:
        finish_standin(process)


def test_crew_329_daemon_with_child_build_process_is_kept(tmp_path: Path) -> None:
    proc_root = tmp_path / "proc"
    proc_root.mkdir()
    private = tmp_path / "private"
    private.mkdir()
    stub = tmp_path / "bin/blaze"
    write_blaze_stub(stub)
    home = private / "task-home"
    process = start_standin_daemon(tmp_path, proc_root, home, stub)
    make_proc_entry(
        proc_root,
        4243,
        ["rustc", "--version"],
        ["PATH=/bin"],
        ppid=process.pid,
    )
    try:
        result = daemon_guard(tmp_path, private, proc_root, "--active-seconds", "0")
        assert result.returncode == 0, result.stderr
        assert home.exists()
        assert process.poll() is None
        assert "reason=child" in result.stdout
        assert "stop_private_daemon" not in result.stdout
    finally:
        finish_standin(process)


def test_crew_329_failed_stop_keeps_daemon_and_home(tmp_path: Path) -> None:
    proc_root = tmp_path / "proc"
    proc_root.mkdir()
    private = tmp_path / "private"
    private.mkdir()
    stub = tmp_path / "bin/blaze"
    write_blaze_stub(stub)
    failing_home = private / "failing-stop"
    failing = start_standin_daemon(tmp_path, proc_root, failing_home, stub)
    (failing_home / ".stop-fails").write_text("1", encoding="utf-8")
    silent_home = private / "silent-stop"
    silent = start_standin_daemon(tmp_path, proc_root, silent_home, stub)
    (silent_home / ".stop-silent").write_text("1", encoding="utf-8")
    try:
        result = daemon_guard(
            tmp_path,
            private,
            proc_root,
            "--active-seconds",
            "0",
            "--daemon-stop-timeout",
            "0.2",
        )
        assert result.returncode == 0, result.stderr
        assert failing_home.exists() and silent_home.exists()
        assert failing.poll() is None and silent.poll() is None
        assert "reason=stop_exit_1" in result.stdout
        assert "reason=still_running" in result.stdout
    finally:
        finish_standin(failing)
        finish_standin(silent)


def test_crew_329_dry_run_reports_without_stopping_daemon(tmp_path: Path) -> None:
    proc_root = tmp_path / "proc"
    proc_root.mkdir()
    private = tmp_path / "private"
    private.mkdir()
    stub = tmp_path / "bin/blaze"
    write_blaze_stub(stub)
    home = private / "task-home"
    process = start_standin_daemon(tmp_path, proc_root, home, stub)
    try:
        result = daemon_guard(
            tmp_path, private, proc_root, "--active-seconds", "0", "--dry-run"
        )
        assert result.returncode == 0, result.stderr
        assert home.exists()
        assert process.poll() is None
        assert f"would_stop_private_daemon pid={process.pid}" in result.stdout
        assert not (tmp_path / "blaze-private-daemons.json").exists()
    finally:
        finish_standin(process)


def test_crew_329_bounded_safety_rules_keep_protected_daemons(tmp_path: Path) -> None:
    proc_root = tmp_path / "proc"
    proc_root.mkdir()
    stub = tmp_path / "bin/blaze"
    write_blaze_stub(stub)
    flags = ("shared", "other_tool", "stale_lock", "busy", "child")
    cases: list[tuple[int, dict[str, bool], subprocess.Popen[str], Path, int]] = []
    shared_roots: list[Path] = []
    try:
        for mask in range(1 << len(flags)):
            case = {name: bool(mask & (1 << bit)) for bit, name in enumerate(flags)}
            home = (
                tmp_path / "shared" / f"home-{mask}"
                if case["shared"]
                else tmp_path / "private" / f"home-{mask}"
            )
            if case["shared"]:
                shared_roots.append(home)
            prefix = [str(tmp_path / "bin/other-daemon")] if case["other_tool"] else None
            process = start_standin_daemon(
                tmp_path, proc_root, home, stub, cmdline_prefix=prefix
            )
            if case["stale_lock"]:
                (home / "v2/serve.lock").write_text("999999\n", encoding="utf-8")
            if case["busy"]:
                make_proc_entry(
                    proc_root,
                    900000 + mask,
                    ["blaze", "build"],
                    ["PATH=/bin"],
                    ppid=1,
                    fds=[home / "v2/state.bin"],
                )
            if case["child"]:
                make_proc_entry(
                    proc_root,
                    950000 + mask,
                    ["rustc", "--version"],
                    ["PATH=/bin"],
                    ppid=process.pid,
                )
            cases.append((mask, case, process, home, process.pid))
        result = daemon_guard(
            tmp_path,
            tmp_path,
            proc_root,
            "--active-seconds",
            "0",
            "--daemon-stop-timeout",
            "1",
            cache_roots=shared_roots,
        )
        assert result.returncode == 0, result.stderr
        for mask, case, process, home, pid in cases:
            protected = any(case.values())
            stopped = f"stop_private_daemon pid={pid} home={home}" in result.stdout
            assert stopped == (not protected), (mask, case, result.stdout)
            assert home.exists() == protected, (mask, case)
            if protected:
                assert process.poll() is None, (mask, case)
    finally:
        for _mask, _case, process, _home, _pid in cases:
            finish_standin(process)


def test_crew_300_age_prune_covers_cache_sources_tmp_and_registry(tmp_path: Path) -> None:
    home = tmp_path / "home"
    cache = home / ".cache/blaze"
    old_build = make_tree(cache / "build/old-build", 500, 7200)
    old_std = make_tree(cache / "std/old-std", 400, 7200)
    old_sandbox = make_tree(cache / "sandbox/old-sandbox", 300, 7200)
    old_source = make_tree(cache / "sources/registry/src/index-1/crate-old", 600, 7200)
    fresh_build = make_tree(cache / "build/fresh-build", 500, 30)
    tmp_scan = tmp_path / "tmp"
    scanned_old = make_tree(
        tmp_scan / "task/target/debug",
        700,
        7200,
        record=False,
        cachedir=True,
        rustc_info=True,
    )
    scanned_fresh = make_tree(
        tmp_scan / "task2/target/debug",
        700,
        30,
        record=False,
        cachedir=True,
        rustc_info=True,
    )
    registry_dir = tmp_path / "registered-target"
    registered_old = make_tree(registry_dir, 800, 7200, record=False)
    registry = tmp_path / "blaze-outputs.txt"
    registry.write_text(f"{registered_old}\n", encoding="utf-8")
    proc_root = tmp_path / "proc"
    proc_root.mkdir()

    result = run_guard(
        tmp_path,
        "--max-bytes",
        str(10**9),
        "--max-age-minutes",
        "60",
        cache_roots=[cache],
        scan_roots=[tmp_scan],
        registry=registry,
        proc_root=proc_root,
        home=home,
    )
    assert result.returncode == 0, result.stderr
    assert not old_build.exists()
    assert not old_std.exists()
    assert not old_sandbox.exists()
    assert old_source.exists()
    assert not scanned_old.exists()
    assert not registered_old.exists()
    assert fresh_build.exists()
    assert scanned_fresh.exists()
    assert "removed_units=5" in result.stdout
    assert "reason=expired" in result.stdout


def test_crew_300_hard_cap_removes_oldest_unused_outputs_across_locations(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    cache = home / ".cache/blaze"
    oldest = make_tree(cache / "build/oldest", 4000, 5000)
    second = make_tree(cache / "build/second", 4000, 4000)
    third = make_tree(tmp_path / "tmp/third/target", 4000, 3000, record=False, cachedir=True)
    (tmp_path / "tmp/third/target/.rustc_info.json").write_text("{}", encoding="utf-8")
    set_age(third, 3000)
    newest = make_tree(cache / "build/newest", 4000, 1000)
    proc_root = tmp_path / "proc"
    proc_root.mkdir()

    result = run_guard(
        tmp_path,
        "--max-bytes",
        "8300",
        "--max-age-minutes",
        "720",
        cache_roots=[cache],
        scan_roots=[tmp_path / "tmp"],
        registry=tmp_path / "missing-registry",
        proc_root=proc_root,
        home=home,
    )
    assert result.returncode == 0, result.stderr
    assert not oldest.exists()
    assert not second.exists()
    assert third.exists()
    assert newest.exists()
    assert "removed_units=2" in result.stdout
    assert "over_cap_bytes=0" in result.stdout
    summary = re.search(r"total_bytes=(\d+) cap_bytes=(\d+)", result.stdout)
    assert summary is not None
    assert int(summary.group(1)) <= 8300
    assert int(summary.group(2)) == 8300


def test_crew_300_running_builds_and_locked_or_recent_outputs_are_never_removed(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    cache = home / ".cache/blaze"
    leased = make_tree(cache / "build/leased", 1000, 5000)
    open_ref = make_tree(cache / "build/open-ref", 1000, 5000)
    recent = make_tree(cache / "build/recent", 1000, 10)
    record_recent = make_tree(cache / "build/record-recent", 1000, 5000)
    (record_recent / ".blaze-record").write_text(
        json.dumps({"format": 1, "used_ns": int(time.time() * 1_000_000_000)}),
        encoding="utf-8",
    )
    set_age(record_recent, 5000)
    lease_fd = os.open(leased / ".blaze-lease", os.O_CREAT | os.O_RDWR, 0o600)
    os.close(lease_fd)
    set_age(leased, 5000)
    lease_fd = os.open(leased / ".blaze-lease", os.O_RDWR)
    fcntl.flock(lease_fd, fcntl.LOCK_SH)
    proc_root = tmp_path / "proc"
    fd_dir = proc_root / "4242/fd"
    fd_dir.mkdir(parents=True)
    (fd_dir / "3").symlink_to(open_ref / "blob.bin")
    try:
        result = run_guard(
            tmp_path,
            "--max-bytes",
            "1500",
            "--max-age-minutes",
            "60",
            cache_roots=[cache],
            scan_roots=[],
            registry=tmp_path / "missing-registry",
            proc_root=proc_root,
            home=home,
        )
        assert result.returncode == 0, result.stderr
        assert leased.exists()
        assert open_ref.exists()
        assert recent.exists()
        assert record_recent.exists()
        assert "reason=locked" in result.stdout
        assert "reason=open" in result.stdout
        assert "reason=recent" in result.stdout
        over_cap = re.search(r"over_cap_bytes=(\d+)", result.stdout)
        assert over_cap is not None
        assert int(over_cap.group(1)) > 0
    finally:
        fcntl.flock(lease_fd, fcntl.LOCK_UN)
        os.close(lease_fd)

    result = run_guard(
        tmp_path,
        "--max-bytes",
        "1500",
        "--max-age-minutes",
        "60",
        cache_roots=[cache],
        scan_roots=[],
        registry=tmp_path / "missing-registry",
        proc_root=tmp_path / "empty-proc",
        home=home,
    )
    assert result.returncode == 0, result.stderr
    assert not leased.exists()
    assert not open_ref.exists()
    assert recent.exists()
    assert record_recent.exists()


def test_crew_300_dry_run_reports_without_deleting(tmp_path: Path) -> None:
    home = tmp_path / "home"
    cache = home / ".cache/blaze"
    old = make_tree(cache / "build/old", 1000, 7200)
    result = run_guard(
        tmp_path,
        "--dry-run",
        "--max-bytes",
        "1",
        "--max-age-minutes",
        "60",
        cache_roots=[cache],
        scan_roots=[],
        registry=tmp_path / "missing-registry",
        proc_root=tmp_path / "proc",
        home=home,
    )
    assert result.returncode == 0, result.stderr
    assert old.exists()
    assert "would_remove" in result.stdout
    assert "dry_run=1" in result.stdout


def test_crew_300_lock_helper_registers_target_holds_lock_and_protects_unsafe_paths(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    target = tmp_path / "worker-target"
    env = guard_env(home)
    held = subprocess.run(
        [
            str(LOCK),
            str(target),
            "sh",
            "-c",
            'if flock -n "$1" true; then exit 9; fi; echo lock-held',
            "sh",
            str(target / ".blaze-guard-lock"),
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert held.returncode == 0, held.stderr
    assert "lock-held" in held.stdout
    registry = home / ".local/state/crewship/blaze-outputs.txt"
    assert registry.read_text(encoding="utf-8").splitlines() == [str(target)]
    assert (target / ".blaze-guard-lock").exists()

    make_tree(target, 2000, 7200, record=False)
    lock_fd = os.open(target / ".blaze-guard-lock", os.O_RDWR)
    fcntl.flock(lock_fd, fcntl.LOCK_SH)
    try:
        result = run_guard(
            tmp_path,
            "--max-bytes",
            str(10**9),
            "--max-age-minutes",
            "60",
            cache_roots=[],
            scan_roots=[],
            registry=registry,
            proc_root=tmp_path / "proc",
            home=home,
        )
        assert result.returncode == 0, result.stderr
        assert target.exists()
        assert "reason=locked" in result.stdout
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)

    result = run_guard(
        tmp_path,
        "--max-bytes",
        str(10**9),
        "--max-age-minutes",
        "60",
        cache_roots=[],
        scan_roots=[],
        registry=registry,
        proc_root=tmp_path / "proc",
        home=home,
    )
    assert result.returncode == 0, result.stderr
    assert not target.exists()

    fresh_home = tmp_path / "fresh-home"
    fresh_home.mkdir()
    for unsafe in ("/tmp", str(fresh_home), str(fresh_home / ".cache/blaze")):
        ran = subprocess.run(
            [str(LOCK), unsafe, "sh", "-c", "echo ran"],
            env=guard_env(fresh_home),
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        assert ran.returncode == 0, ran.stderr
        assert "ran" in ran.stdout
        assert "not locking protected target" in ran.stderr
    assert not (fresh_home / ".local/state/crewship/blaze-outputs.txt").exists()


def test_crew_300_gate_wraps_build_subcommands_with_lock_helper(tmp_path: Path) -> None:
    bindir = tmp_path / "bin"
    realbin = tmp_path / "realbin"
    bindir.mkdir()
    realbin.mkdir()
    shutil.copy(GATE, bindir / "blaze")
    (bindir / "blaze").chmod(0o755)
    shutil.copy(LOCK, bindir / "blaze-output-lock")
    (bindir / "blaze-output-lock").chmod(0o755)
    (bindir / "build-gate").write_text('#!/bin/sh\nexec "$@"\n', encoding="utf-8")
    (bindir / "build-gate").chmod(0o755)
    (realbin / "blaze").write_text(
        '#!/bin/sh\necho "target=${CARGO_TARGET_DIR-} args=$*"\n', encoding="utf-8"
    )
    (realbin / "blaze").chmod(0o755)
    home = tmp_path / "home"
    home.mkdir()
    target = tmp_path / "custom-target"
    env = guard_env(home)
    env["PATH"] = host_path(bindir, realbin)
    env["BLAZE_XFS_ENV"] = str(tmp_path / "no-xfs.env")
    env["BUILD_GATE_WORKER_SLOTS_FILE"] = str(tmp_path / "unused")
    done = subprocess.run(
        [str(bindir / "blaze"), "build", "--target-dir", str(target)],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert f"args=build --target-dir {target}" in done.stdout
    registry = home / ".local/state/crewship/blaze-outputs.txt"
    assert str(target) in registry.read_text(encoding="utf-8").splitlines()
    assert (target / ".blaze-guard-lock").exists()

    protected = subprocess.run(
        [str(bindir / "blaze"), "build", "--target-dir", "/tmp"],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert protected.returncode == 0, protected.stderr
    assert "args=build --target-dir /tmp" in protected.stdout
    assert "/tmp" not in registry.read_text(encoding="utf-8").splitlines()


def test_crew_300_property_protected_outputs_survive_and_cap_holds(tmp_path: Path) -> None:
    rng = random.Random(0x300)
    reasons = {
        "locked": "locked",
        "open": "open",
        "recent": "recent",
        "record": "recent",
    }
    for case in range(10):
        base = tmp_path / f"case-{case}"
        home = base / "home"
        cache = home / ".cache/blaze"
        tmp_scan = base / "tmp"
        proc = base / "proc"
        registry = base / "registry.txt"
        lines: list[str] = []
        units: list[dict[str, object]] = []
        handles: list[int] = []
        for index in range(rng.randint(4, 7)):
            kind = rng.choice(["cache", "target", "registered"])
            protection = rng.choice(["none", "none", "locked", "open", "recent", "record"])
            age_kind = "recent" if protection == "recent" else rng.choice(["expired", "candidate"])
            age = 10 if age_kind == "recent" else (5000 if age_kind == "expired" else 1000)
            size = rng.randint(300, 2400)
            if kind == "cache":
                path = make_tree(cache / f"build/unit-{index}", size, age, record=False)
            elif kind == "target":
                path = make_tree(
                    tmp_scan / f"task{index}/target",
                    size,
                    age,
                    record=False,
                    cachedir=True,
                    rustc_info=True,
                )
            else:
                path = make_tree(base / f"registered-{index}", size, age, record=False)
                lines.append(str(path))
            if protection == "locked":
                lease = path / ".blaze-lease"
                os.close(os.open(lease, os.O_CREAT | os.O_RDWR, 0o600))
                set_age(path, age)
                fd = os.open(lease, os.O_RDWR)
                fcntl.flock(fd, fcntl.LOCK_SH)
                handles.append(fd)
            elif protection == "open":
                fd_dir = proc / str(4242 + index) / "fd"
                fd_dir.mkdir(parents=True)
                (fd_dir / "3").symlink_to(path / "blob.bin")
            elif protection == "record":
                (path / ".blaze-record").write_text(
                    json.dumps({"format": 1, "used_ns": int(time.time() * 1_000_000_000)}),
                    encoding="utf-8",
                )
                set_age(path, age)
            units.append(
                {
                    "path": path,
                    "protection": protection,
                    "age_kind": age_kind,
                }
            )
        registry.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        cap = rng.choice([1200, 2500, 4000, 6500])
        try:
            result = run_guard(
                base,
                "--max-bytes",
                str(cap),
                "--max-age-minutes",
                "60",
                "--active-seconds",
                "300",
                cache_roots=[cache],
                scan_roots=[tmp_scan],
                registry=registry,
                proc_root=proc,
                home=home,
            )
        finally:
            for fd in handles:
                fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)
        assert result.returncode == 0, result.stderr
        total = 0
        unprotected_survivors: list[dict[str, object]] = []
        for unit in units:
            path = unit["path"]
            assert isinstance(path, Path)
            protection = unit["protection"]
            assert isinstance(protection, str)
            if path.exists():
                total += tree_bytes(path)
                if protection in reasons:
                    expected = f"keep path={path} reason={reasons[protection]} "
                    assert expected in result.stdout
                else:
                    unprotected_survivors.append(unit)
            else:
                assert protection not in reasons
                assert f"remove path={path} " in result.stdout
        summary = re.search(
            r"total_bytes=(\d+) cap_bytes=(\d+) units=(\d+) removed_units=(\d+) "
            r"removed_bytes=(\d+) active_units=(\d+) over_cap_bytes=(\d+)",
            result.stdout,
        )
        assert summary is not None
        assert int(summary.group(1)) == total
        assert int(summary.group(2)) == cap
        assert int(summary.group(3)) == len(units)
        assert int(summary.group(7)) == max(0, total - cap)
        if total > cap:
            assert unprotected_survivors == []
        expired = [unit for unit in unprotected_survivors if unit["age_kind"] == "expired"]
        assert expired == []
