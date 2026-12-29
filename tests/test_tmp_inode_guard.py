"""Behavior and property tests for blueprint/maintenance/tmp-inode-guard.

Intent source: CREW-232 (manage the MLI-557 /tmp inode guard in Crewship's Nix config,
keeping its 60% inode threshold and only removing stale, unopened throwaway entries).
"""

import os
import random
import subprocess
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


def _run_guard(
    tmp_root: Path,
    proc_root: Path,
    open_dir: Path,
    bin_dir: Path,
    *,
    percent: str = "60%",
    env_extra: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    _make_df_stub(bin_dir, percent)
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
    assert "59% < 60%, nothing to do" in skipped.stdout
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
