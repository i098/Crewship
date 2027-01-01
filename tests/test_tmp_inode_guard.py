"""Behavior and property tests for blueprint/maintenance/tmp-inode-guard.

Intent source: CREW-232 (manage the MLI-557 /tmp inode guard in Crewship's Nix config,
keeping its 60% inode threshold and only removing stale, unopened throwaway entries).
"""

import os
import random
import subprocess
import time
from pathlib import Path

from host_path import host_path

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "blueprint/maintenance/tmp-inode-guard"

MATCHING_PATHS = (
    "AbCdEfGhIjKlMnOpQrStU",
    "pytest-of-infworker/pytest-1057",
    "crew-tmp-997/job-1",
    "cf-sandbox.abc123",
    "cf-sandbox.[a+b]",
    "agents-journal-test-1",
    "TestTheAgentRun",
    "fallow-audit-snapshots-1",
    "borg-1234567890123456",
    "made-1",
    "instagram-agent-1",
    "review-bot-1",
    "fd-test-IECy0f",
)

PROTECTED_PATHS = (
    "node-compile-cache",
    ".pnpm-store",
    "claude-997",
    "systemd-private-abc",
    "short-name",
    "pytest-of-infworker/notes",
)


def _make_df_stub(bin_dir: Path, percent: str) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    stub = bin_dir / "df"
    stub.write_text(f"#!/bin/sh\necho 'IUse%'\necho '{percent}'\n", encoding="utf-8")
    stub.chmod(0o755)
    stub.chmod(0o755)


def _make_quota_stub(bin_dir: Path, used_mib: int, limit_mib: int) -> None:
    stub = bin_dir / "quota"
    used, limit = used_mib * 1024, limit_mib * 1024
    over = "*" if used >= limit > 0 else ""
    stub.write_text(
        "#!/bin/sh\n"
        "echo 'Disk quotas for user worker (uid 1): '\n"
        "echo '     Filesystem  blocks   quota   limit   grace   files   quota   limit   grace'\n"
        f"echo '          tmpfs {used}{over}  {limit} {limit}       0  694223       0       0       0'\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)


def _run_guard(
    tmp_root: Path,
    proc_root: Path,
    open_dir: Path,
    bin_dir: Path,
    *,
    percent: str = "60%",
    used_mib: int = 0,
    limit_mib: int = 32768,
    env_extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    _make_df_stub(bin_dir, percent)
    _make_quota_stub(bin_dir, used_mib, limit_mib)
    env = {
        "PATH": host_path(bin_dir),
        "TMP_ROOT": str(tmp_root),
        "PROC_ROOT": str(proc_root),
        "OPEN_TMP_DIR": str(open_dir),
    }
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [str(GUARD)],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _populate_entry(tmp_root: Path, rel: str) -> Path:
    entry = tmp_root / rel
    entry.mkdir(parents=True, exist_ok=True)
    (entry / "nested dir").mkdir(exist_ok=True)
    (entry / "nested dir" / "item").write_text("x", encoding="utf-8")
    return entry


def _add_proc_ref(proc_root: Path, pid: int, kind: str, target: str) -> None:
    pdir = proc_root / str(pid)
    (pdir / "fd").mkdir(parents=True, exist_ok=True)
    if kind == "fd":
        (pdir / "fd" / "3").symlink_to(target)
    elif kind == "fd_deleted":
        (pdir / "fd" / "4").symlink_to(f"{target} (deleted)")
    elif kind == "cwd":
        (pdir / "cwd").symlink_to(target)
    elif kind == "maps":
        (pdir / "maps").write_text(
            f"7f00-7f01 r--p 00000000 00:01 12345 {target}\n",
            encoding="utf-8",
        )


def test_default_threshold_skips_at_59_and_acts_at_60(tmp_path: Path) -> None:
    tmp_root = tmp_path / "faketmp"
    proc_root = tmp_path / "fakeproc"
    open_dir = tmp_path / "shm"
    bin_dir = tmp_path / "bin"
    for d in (tmp_root, proc_root, open_dir):
        d.mkdir()
    entry = _populate_entry(tmp_root, "cf-sandbox.limit")

    skipped = _run_guard(tmp_root, proc_root, open_dir, bin_dir, percent="59%", env_extra={"AGE_MIN": "0"})
    assert skipped.returncode == 0
    assert "use was 59%; removed 0 entries" in skipped.stdout
    assert entry.exists()

    acted = _run_guard(tmp_root, proc_root, open_dir, bin_dir, percent="60%", env_extra={"AGE_MIN": "0"})
    assert acted.returncode == 0
    assert "removed 1 entries, 3 inodes" in acted.stdout
    assert not entry.exists()
    assert list(open_dir.iterdir()) == []


def test_force_runs_below_threshold_and_dry_run_preserves_files(tmp_path: Path) -> None:
    tmp_root = tmp_path / "faketmp"
    proc_root = tmp_path / "fakeproc"
    open_dir = tmp_path / "shm"
    bin_dir = tmp_path / "bin"
    for d in (tmp_root, proc_root, open_dir):
        d.mkdir()
    entry = _populate_entry(tmp_root, "borg-1234567890123456")

    dry = _run_guard(
        tmp_root,
        proc_root,
        open_dir,
        bin_dir,
        percent="30%",
        env_extra={"FORCE": "1", "DRY_RUN": "1", "AGE_MIN": "0"},
    )
    assert dry.returncode == 0
    assert "removed 1 entries, 3 inodes (dry_run=1)" in dry.stdout
    assert entry.exists()

    real = _run_guard(
        tmp_root,
        proc_root,
        open_dir,
        bin_dir,
        percent="30%",
        env_extra={"FORCE": "1", "AGE_MIN": "0"},
    )
    assert real.returncode == 0
    assert "removed 1 entries, 3 inodes (dry_run=0)" in real.stdout
    assert not entry.exists()


def test_unreadable_df_output_fails_closed(tmp_path: Path) -> None:
    tmp_root = tmp_path / "faketmp"
    proc_root = tmp_path / "fakeproc"
    open_dir = tmp_path / "shm"
    bin_dir = tmp_path / "bin"
    for d in (tmp_root, proc_root, open_dir):
        d.mkdir()
    entry = _populate_entry(tmp_root, "cf-sandbox.keep")

    res = _run_guard(tmp_root, proc_root, open_dir, bin_dir, percent="-", env_extra={"AGE_MIN": "0"})
    assert res.returncode == 1
    assert "cannot read inode use" in res.stderr
    assert entry.exists()


def test_vanished_entry_does_not_stop_cleanup(tmp_path: Path) -> None:
    tmp_root = tmp_path / "faketmp"
    proc_root = tmp_path / "fakeproc"
    open_dir = tmp_path / "shm"
    bin_dir = tmp_path / "bin"
    for d in (tmp_root, proc_root, open_dir, bin_dir):
        d.mkdir()
    gone = tmp_root / "cf-sandbox.gone"
    gone.mkdir()
    later = _populate_entry(tmp_root, "fd-test-later")
    sort = bin_dir / "sort"
    sort.write_text(
        '#!/bin/sh\nset -eu\nPATH=${PATH#*:}\n'
        'if [ "$1" != -zu ]; then exec sort "$@"; fi\n'
        'sort "$@" -o "$OPEN_TMP_DIR/list"\n'
        'rmdir "$TMP_ROOT/cf-sandbox.gone"\n'
        'cat "$OPEN_TMP_DIR/list"\n'
    )
    sort.chmod(0o755)

    res = _run_guard(tmp_root, proc_root, open_dir, bin_dir, env_extra={"AGE_MIN": "0"})
    assert not gone.exists()
    assert res.returncode == 0, res.stderr
    assert "removed 1 entries, 3 inodes" in res.stdout
    assert not later.exists()


def test_fresh_entries_kept_under_default_age(tmp_path: Path) -> None:
    tmp_root = tmp_path / "faketmp"
    proc_root = tmp_path / "fakeproc"
    open_dir = tmp_path / "shm"
    bin_dir = tmp_path / "bin"
    for d in (tmp_root, proc_root, open_dir):
        d.mkdir()
    entry = _populate_entry(tmp_root, "fd-test-fresh")

    res = _run_guard(tmp_root, proc_root, open_dir, bin_dir, percent="80%")
    assert res.returncode == 0
    assert "removed 0 entries, 0 inodes" in res.stdout
    assert entry.exists()


def test_property_only_stale_unopened_throwaway_entries_are_removed(tmp_path: Path) -> None:
    # Seeded property check over 40 generated layouts varying pattern, open handle kind,
    # sibling prefix traps, regex metacharacters, AGE_MIN, and DRY_RUN.
    rng = random.Random(20261224)
    open_kinds = ("none", "fd", "fd_deleted", "cwd", "maps", "sibling_prefix")

    for case in range(40):
        case_dir = tmp_path / f"case-{case}"
        tmp_root = case_dir / "faketmp"
        proc_root = case_dir / "fakeproc"
        open_dir = case_dir / "shm"
        bin_dir = case_dir / "bin"
        for d in (tmp_root, proc_root, open_dir):
            d.mkdir(parents=True)

        age_min = rng.choice(["0", "720"])
        dry_run = rng.choice(["0", "1"])
        percent = rng.choice(["45%", "59%", "60%", "95%"])
        force = rng.choice(["0", "1"])
        should_act = force == "1" or int(percent[:-1]) >= 60

        chosen_match = rng.sample(MATCHING_PATHS, k=rng.randint(2, 5))
        chosen_protected = rng.sample(PROTECTED_PATHS, k=rng.randint(1, 3))
        expected_present: dict[str, bool] = {}

        pid = 100
        for rel in chosen_match:
            entry = _populate_entry(tmp_root, rel)
            kind = rng.choice(open_kinds)
            pid += 1
            if kind == "fd":
                _add_proc_ref(proc_root, pid, "fd", str(entry / "nested dir" / "item"))
            elif kind == "fd_deleted":
                _add_proc_ref(proc_root, pid, "fd_deleted", str(entry))
            elif kind == "cwd":
                _add_proc_ref(proc_root, pid, "cwd", str(entry))
            elif kind == "maps":
                _add_proc_ref(proc_root, pid, "maps", str(entry / "nested dir" / "item"))
            elif kind == "sibling_prefix":
                _add_proc_ref(proc_root, pid, "fd", f"{entry}2/other")

            is_open = kind in ("fd", "fd_deleted", "cwd", "maps")
            will_delete = should_act and dry_run == "0" and age_min == "0" and not is_open
            expected_present[rel] = not will_delete

        for rel in chosen_protected:
            _populate_entry(tmp_root, rel)
            expected_present[rel] = True

        res = _run_guard(
            tmp_root,
            proc_root,
            open_dir,
            bin_dir,
            percent=percent,
            env_extra={"AGE_MIN": age_min, "DRY_RUN": dry_run, "FORCE": force},
        )
        assert res.returncode == 0, f"case {case}: {res.stderr}"
        assert list(open_dir.iterdir()) == [], f"case {case}: leaked temp file in OPEN_TMP_DIR"
        for rel, present in expected_present.items():
            assert (tmp_root / rel).exists() == present, (
                f"case {case} ({rel}, age={age_min}, dry={dry_run}, pct={percent}, force={force}): "
                f"expected exists={present}"
            )


def test_open_temp_file_is_not_created_in_tmp_root(tmp_path: Path) -> None:
    tmp_root = tmp_path / "faketmp"
    proc_root = tmp_path / "fakeproc"
    open_dir = tmp_path / "shm"
    bin_dir = tmp_path / "bin"
    for d in (tmp_root, proc_root, open_dir):
        d.mkdir()
    # Confirm OPEN_TMP_DIR is honored even if TMPDIR points at an unusable location.
    env_extra = {"TMPDIR": str(tmp_path / "missing-tmpdir"), "AGE_MIN": "0"}
    res = _run_guard(tmp_root, proc_root, open_dir, bin_dir, percent="90%", env_extra=env_extra)
    assert res.returncode == 0
    assert os.listdir(open_dir) == []


def _dirs(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    dirs = (tmp_path / "faketmp", tmp_path / "fakeproc", tmp_path / "shm", tmp_path / "bin")
    for d in dirs:
        d.mkdir()
    return dirs


def _task_list(tmp_path: Path, *rows: tuple[str, str, int]) -> dict[str, str]:
    path = tmp_path / "task-list.tsv"
    path.write_text("".join(f"{key}\t{task_id}\t{closed}\n" for key, task_id, closed in rows), encoding="utf-8")
    return {"TASK_LIST": str(path), "AGE_MIN": "0"}


LATER = int(time.time()) + 3600
EARLIER = int(time.time()) - 3600


def test_closed_task_entries_go_below_the_threshold_and_open_ones_stay(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    closed = (
        "boa-221",
        "boa221-premr8",
        "boa55m-state.x1",
        "mach1-map468-final",
        "err.a8e5dc48",
        "run_BOA-221.log",
        "inp2-14-x",
    )
    kept = (
        "boa-679",
        "boa2210",
        "boa-62f72430",
        "boa-221-for-boa-679",
        "ina-cf69-fast",
        "infinitary-worker-62f72430",
        "node-compile-cache",
        "xboa221",
        "inp2-15-x",
    )
    for name in (*closed, *kept):
        _populate_entry(dirs[0], name)
    settings = _task_list(
        tmp_path,
        ("BOA-221", "aaaaaaa1", LATER),
        ("BOA-55", "aaaaaaa2", LATER),
        ("BOA-62", "aaaaaaa3", LATER),
        ("MAP-468", "aaaaaaa4", LATER),
        ("WHIR-3", "a8e5dc48", LATER),
        ("BOA-679", "aaaaaaa5", 0),
        ("BOA-698", "62f72430", 0),
        ("INP-2", "aaaaaaa6", LATER),
        ("INP2-14", "aaaaaaa8", LATER),
        ("INP2-15", "aaaaaaa9", 0),
        ("INP-215", "aaaaaaa7", LATER),
    )

    result = _run_guard(*dirs, percent="1%", env_extra=settings)

    assert result.returncode == 0, result.stderr
    assert sorted(p.name for p in dirs[0].iterdir()) == sorted(kept)
    assert f"removed {len(closed)} entries" in result.stdout


def test_closed_task_entry_changed_after_the_close_stays(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    entry = _populate_entry(dirs[0], "map-10-tiles")
    result = _run_guard(*dirs, percent="1%", env_extra=_task_list(tmp_path, ("MAP-10", "aaaaaaa1", EARLIER)))
    assert result.returncode == 0, result.stderr
    assert entry.exists()


def test_closed_task_entry_in_use_or_fresh_stays(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    opened = _populate_entry(dirs[0], "boa-221-open")
    _add_proc_ref(dirs[1], 100, "cwd", f"{opened}/nested dir")
    settings = _task_list(tmp_path, ("BOA-221", "aaaaaaa1", LATER))
    assert _run_guard(*dirs, percent="1%", env_extra=settings).returncode == 0
    assert opened.exists()

    fresh = _populate_entry(dirs[0], "boa-221-fresh")
    assert _run_guard(*dirs, percent="1%", env_extra={**settings, "AGE_MIN": "720"}).returncode == 0
    assert fresh.exists()


def test_task_list_covers_only_the_entries_of_its_owner(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    entry = _populate_entry(dirs[0], "boa-221")
    stat = dirs[3] / "stat"
    stat.write_text(f"#!/bin/sh\necho {os.getuid() + 1}\n", encoding="utf-8")
    stat.chmod(0o755)
    result = _run_guard(*dirs, percent="1%", env_extra=_task_list(tmp_path, ("BOA-221", "aaaaaaa1", LATER)))
    assert result.returncode == 0, result.stderr
    assert entry.exists()


def test_missing_task_list_removes_no_task_entry(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    entry = _populate_entry(dirs[0], "boa-221")
    settings = {"TASK_LIST": str(tmp_path / "absent.tsv"), "AGE_MIN": "0"}
    result = _run_guard(*dirs, percent="99%", env_extra=settings)
    assert result.returncode == 0, result.stderr
    assert entry.exists()


def _alert_settings(tmp_path: Path, bin_dir: Path, exit_code: int = 0) -> tuple[dict[str, str], Path]:
    runuser = bin_dir / "runuser"
    runuser.write_text('#!/bin/sh\necho "$2" >"$SENT.user"\nshift 3\nexec "$@"\n', encoding="utf-8")
    runuser.chmod(0o755)
    inbox = tmp_path / "fm/bin/fm-inbox.sh"
    inbox.parent.mkdir(parents=True)
    inbox.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" >>\"$SENT\"\nexit {exit_code}\n", encoding="utf-8")
    inbox.chmod(0o755)
    sent = tmp_path / "sent"
    return {"FM_HOME": str(tmp_path / "fm"), "ALERT_USER": "crew", "SENT": str(sent), "AGE_MIN": "0"}, sent


def test_warning_starts_at_80_percent_of_the_block_limit(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    _populate_entry(dirs[0], "boa-679")
    _populate_entry(dirs[0], "odd\nname $(x)")
    settings, sent = _alert_settings(tmp_path, dirs[3])

    below = _run_guard(*dirs, percent="1%", used_mib=26214, env_extra=settings)
    assert below.returncode == 0, below.stderr
    assert not sent.exists()

    at = _run_guard(*dirs, percent="1%", used_mib=26215, env_extra=settings)
    assert at.returncode == 0, at.stderr
    args = sent.read_text(encoding="utf-8").splitlines()
    assert args[:2] == ["note", "--request-id"]
    assert args[2].startswith(f"tmp-quota-{os.getuid()}-80-")
    assert args[3:5] == ["--json", "--"]
    assert len(args) == 6
    assert "26215 of 32768 MiB (80%)" in args[5]
    assert "boa-679" in args[5]
    assert "$" not in args[5]
    assert Path(f"{sent}.user").read_text(encoding="utf-8").strip() == "crew"


def test_warning_reads_an_exceeded_limit(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    _populate_entry(dirs[0], "boa-679")
    settings, sent = _alert_settings(tmp_path, dirs[3])
    assert _run_guard(*dirs, percent="1%", used_mib=32768, env_extra=settings).returncode == 0
    assert "-100-" in sent.read_text(encoding="utf-8").splitlines()[2]


def test_failed_warning_fails_the_run(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    _populate_entry(dirs[0], "boa-679")
    settings, _ = _alert_settings(tmp_path, dirs[3], exit_code=1)
    result = _run_guard(*dirs, percent="1%", used_mib=30000, env_extra=settings)
    assert result.returncode == 75
    assert "30000 of 32768 MiB" in result.stderr


def test_block_use_alone_removes_throwaway_entries(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    entry = _populate_entry(dirs[0], "cf-sandbox.blocks")
    result = _run_guard(*dirs, percent="1%", used_mib=19661, env_extra={"AGE_MIN": "0"})
    assert result.returncode == 0, result.stderr
    assert not entry.exists()


def test_entries_that_vanish_during_the_listing_do_not_stop_the_warning(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    settings, sent = _alert_settings(tmp_path, dirs[3])
    churn = subprocess.Popen(
        ["/bin/sh", "-c", 'cd "$1" && while :; do touch $(seq 1500); rm -f $(seq 1500); done', "churn", str(dirs[0])],
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(4):
            result = _run_guard(*dirs, percent="1%", used_mib=28_705, env_extra=settings)
            assert result.returncode == 0, result.stderr
    finally:
        churn.kill()
        churn.wait()
    assert "28705 of 32768 MiB (87%)" in sent.read_text(encoding="utf-8")


def test_unlimited_account_is_ignored(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    entry = _populate_entry(dirs[0], "cf-sandbox.free")
    result = _run_guard(*dirs, percent="1%", used_mib=90000, limit_mib=0, env_extra={"AGE_MIN": "0"})
    assert result.returncode == 0, result.stderr
    assert entry.exists()


def test_dry_run_sends_and_removes_nothing(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    entry = _populate_entry(dirs[0], "boa-221")
    alert, sent = _alert_settings(tmp_path, dirs[3])
    settings = {**alert, **_task_list(tmp_path, ("BOA-221", "aaaaaaa1", LATER)), "DRY_RUN": "1"}
    result = _run_guard(*dirs, percent="1%", used_mib=30000, env_extra=settings)
    assert result.returncode == 0, result.stderr
    assert "removed 1 entries" in result.stdout
    assert entry.exists()
    assert not sent.exists()


def test_throwaway_rules_keep_named_folders_and_open_tasks(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    readable_name = _populate_entry(dirs[0], "mach1-map468-repair2b")
    open_task = _populate_entry(dirs[0], "borg-map-468")
    random_id = _populate_entry(dirs[0], "1TjXTd6J0PD1a3K6VLXJo")
    settings = _task_list(tmp_path, ("MAP-468", "aaaaaaa4", 0))

    assert _run_guard(*dirs, percent="99%", env_extra=settings).returncode == 0
    assert readable_name.exists()
    assert open_task.exists()
    assert not random_id.exists()

    without_list = {"TASK_LIST": str(tmp_path / "absent.tsv"), "AGE_MIN": "0"}
    assert _run_guard(*dirs, percent="99%", env_extra=without_list).returncode == 0
    assert readable_name.exists()


def test_entry_that_cannot_be_removed_does_not_stop_the_run(tmp_path: Path) -> None:
    dirs = _dirs(tmp_path)
    locked = _populate_entry(dirs[0], "boa-221-locked")
    removable = _populate_entry(dirs[0], "boa-221-second")
    alert, sent = _alert_settings(tmp_path, dirs[3])
    rm = dirs[3] / "rm"
    rm.write_text('#!/bin/sh\ncase "$*" in *locked*) exit 1 ;; esac\nPATH=${PATH#*:}\nexec rm "$@"\n', encoding="utf-8")
    rm.chmod(0o755)
    settings = {**alert, **_task_list(tmp_path, ("BOA-221", "aaaaaaa1", LATER))}

    result = _run_guard(*dirs, percent="1%", used_mib=30000, env_extra=settings)

    assert result.returncode == 75
    assert locked.exists()
    assert not removable.exists()
    assert "removed 1 entries" in result.stdout
    assert sent.exists()
