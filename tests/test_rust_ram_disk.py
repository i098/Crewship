"""Tests for the Rust RAM disk pruner and conditional Cargo target-dir helper."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PRUNE_BIN = ROOT / "blueprint/maintenance/infinitary-rust-prune"
CARGO_SYNC_BIN = ROOT / "scripts/rust-ram-disk-cargo-config.py"


def _make_stub_logger(tmp_path: Path) -> tuple[dict[str, str], Path]:
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir(exist_ok=True)
    log_file = tmp_path / "logger.out"
    logger_bin = stub_dir / "logger"
    logger_bin.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log_file}"\n',
        encoding="utf-8",
    )
    logger_bin.chmod(0o755)
    env = {**os.environ, "PATH": f"{stub_dir}:{os.environ.get('PATH', '')}"}
    return env, log_file


def _touch_age(path: Path, age_minutes: int, size_bytes: int = 16) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size_bytes)
    ts = time.time() - age_minutes * 60
    os.utime(path, (ts, ts))


def test_prune_help_exits_zero() -> None:
    res = subprocess.run(
        [sys.executable, str(PRUNE_BIN), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0
    assert "infinitary-rust-prune" in res.stdout


def test_prune_missing_target_logs_nothing_to_prune(tmp_path: Path) -> None:
    mount = tmp_path / "mount"
    mount.mkdir()
    env, log_file = _make_stub_logger(tmp_path)

    res = subprocess.run(
        [sys.executable, str(PRUNE_BIN), "--mount", str(mount), "--cap-bytes", "10000"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    log_text = log_file.read_text(encoding="utf-8")
    assert "-t infinitary-rust-prune pct=0 nothing to prune" in log_text


def test_prune_age_removes_old_incremental_and_deep_files_only(tmp_path: Path) -> None:
    mount = tmp_path / "mount"
    target = mount / "target"
    env, log_file = _make_stub_logger(tmp_path)

    old_inc = target / "debug/incremental/old_crate"
    old_inc.mkdir(parents=True)
    _touch_age(old_inc / "dep-graph.bin", age_minutes=500, size_bytes=200)
    old_ts = time.time() - 500 * 60
    os.utime(old_inc, (old_ts, old_ts))

    fresh_inc = target / "debug/incremental/fresh_crate"
    fresh_inc.mkdir(parents=True)
    _touch_age(fresh_inc / "dep-graph.bin", age_minutes=5, size_bytes=200)

    old_deep = target / "debug/deps/libold.rlib"
    fresh_deep = target / "debug/deps/libfresh.rlib"
    shallow_old = target / "debug/mybin"
    _touch_age(old_deep, age_minutes=2000, size_bytes=200)
    _touch_age(fresh_deep, age_minutes=10, size_bytes=200)
    _touch_age(shallow_old, age_minutes=2000, size_bytes=200)

    res = subprocess.run(
        [
            sys.executable,
            str(PRUNE_BIN),
            "--mount",
            str(mount),
            "--age-minutes",
            "1440",
            "--incremental-minutes",
            "360",
            "--high-percent",
            "80",
            "--low-percent",
            "60",
            "--cap-bytes",
            "100000",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert not old_inc.exists()
    assert fresh_inc.exists()
    assert not old_deep.exists()
    assert fresh_deep.exists()
    # Depth 2 files (e.g. target/debug/mybin) are untouched by mindepth 3.
    assert shallow_old.exists()
    log_text = log_file.read_text(encoding="utf-8")
    assert "mode=age " in log_text


def test_prune_pressure_drops_from_high_to_low_oldest_first(tmp_path: Path) -> None:
    mount = tmp_path / "mount"
    target = mount / "target"
    env, log_file = _make_stub_logger(tmp_path)

    # Fresh incremental dir must still be removed under pressure (>=80%).
    fresh_inc = target / "debug/incremental/active"
    fresh_inc.mkdir(parents=True)
    _touch_age(fresh_inc / "state.bin", age_minutes=1, size_bytes=100)

    # Create 9 fresh files of 1000 bytes each against a 10000-byte cap (91% usage -> >=80%).
    files: list[Path] = []
    for idx in range(9):
        p = target / f"debug/deps/f{idx}.rlib"
        # Lower idx = older file (still newer than age_minutes=1440).
        _touch_age(p, age_minutes=50 - idx * 5, size_bytes=1000)
        files.append(p)

    res = subprocess.run(
        [
            sys.executable,
            str(PRUNE_BIN),
            "--mount",
            str(mount),
            "--high-percent",
            "80",
            "--low-percent",
            "60",
            "--cap-bytes",
            "10000",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stderr
    assert not fresh_inc.exists()
    # Oldest 3 files removed (9000 -> 6000 bytes = 60%), newest 6 kept.
    assert [p.exists() for p in files] == [False, False, False, True, True, True, True, True, True]
    log_text = log_file.read_text(encoding="utf-8")
    assert "mode=age+pressure " in log_text
    assert "pct_before=91 pct_after=60 " in log_text


def test_cargo_config_sync_mounted_and_unmounted(tmp_path: Path) -> None:
    mount = tmp_path / "rust-tmpfs"
    mount.mkdir()
    cargo_cfg = tmp_path / "home/.cargo/config.toml"
    mounts_file = tmp_path / "proc-mounts"

    # 1. Unmounted (smaller host <240G): does not create config.toml.
    mounts_file.write_text("/dev/sda1 / ext4 rw 0 0\n", encoding="utf-8")
    subprocess.run(
        [
            sys.executable,
            str(CARGO_SYNC_BIN),
            "--cargo-config",
            str(cargo_cfg),
            "--mount",
            str(mount),
            "--proc-mounts",
            str(mounts_file),
        ],
        check=True,
    )
    assert not cargo_cfg.exists()

    # 2. Mounted as ext4 (not tmpfs): still does not create config.toml.
    mounts_file.write_text(f"/dev/sdb1 {mount} ext4 rw 0 0\n", encoding="utf-8")
    subprocess.run(
        [
            sys.executable,
            str(CARGO_SYNC_BIN),
            "--cargo-config",
            str(cargo_cfg),
            "--mount",
            str(mount),
            "--proc-mounts",
            str(mounts_file),
        ],
        check=True,
    )
    assert not cargo_cfg.exists()

    # 3. Mounted as tmpfs: creates config.toml with [build] target-dir.
    mounts_file.write_text(f"tmpfs {mount} tmpfs rw,nosuid,nodev 0 0\n", encoding="utf-8")
    subprocess.run(
        [
            sys.executable,
            str(CARGO_SYNC_BIN),
            "--cargo-config",
            str(cargo_cfg),
            "--mount",
            str(mount),
            "--proc-mounts",
            str(mounts_file),
        ],
        check=True,
    )
    expected_target = f"{mount}/target"
    content = cargo_cfg.read_text(encoding="utf-8")
    assert f'[build]\ntarget-dir = "{expected_target}" # crewship:rust-ram-disk\n' == content

    # 4. Idempotent on second run.
    subprocess.run(
        [
            sys.executable,
            str(CARGO_SYNC_BIN),
            "--cargo-config",
            str(cargo_cfg),
            "--mount",
            str(mount),
            "--proc-mounts",
            str(mounts_file),
        ],
        check=True,
    )
    assert cargo_cfg.read_text(encoding="utf-8") == content

    # 5. Unmounted again: removes managed target-dir cleanly.
    mounts_file.write_text("/dev/sda1 / ext4 rw 0 0\n", encoding="utf-8")
    subprocess.run(
        [
            sys.executable,
            str(CARGO_SYNC_BIN),
            "--cargo-config",
            str(cargo_cfg),
            "--mount",
            str(mount),
            "--proc-mounts",
            str(mounts_file),
        ],
        check=True,
    )
    assert cargo_cfg.read_text(encoding="utf-8") == ""


def test_cargo_config_sync_preserves_existing_settings_and_custom_target_dir(
    tmp_path: Path,
) -> None:
    mount = tmp_path / "rust-tmpfs"
    mount.mkdir()
    cargo_cfg = tmp_path / "home/.cargo/config.toml"
    cargo_cfg.parent.mkdir(parents=True)
    mounts_file = tmp_path / "proc-mounts"
    mounts_file.write_text(f"tmpfs {mount} tmpfs rw 0 0\n", encoding="utf-8")

    # Existing [build] with rustc-wrapper and [target.*] section: merges target-dir in place.
    cargo_cfg.write_text(
        '[build]\nrustc-wrapper = "/home/crew/.local/bin/sccache"\n\n[target.x86_64-unknown-linux-gnu]\nrustflags = ["-C", "link-arg=-fuse-ld=mold"]\n',
        encoding="utf-8",
    )
    subprocess.run(
        [
            sys.executable,
            str(CARGO_SYNC_BIN),
            "--cargo-config",
            str(cargo_cfg),
            "--mount",
            str(mount),
            "--proc-mounts",
            str(mounts_file),
        ],
        check=True,
    )
    merged = cargo_cfg.read_text(encoding="utf-8")
    assert f'target-dir = "{mount}/target" # crewship:rust-ram-disk' in merged
    assert 'rustc-wrapper = "/home/crew/.local/bin/sccache"' in merged
    assert "[target.x86_64-unknown-linux-gnu]" in merged

    # Unmounted removes only target-dir, preserving rustc-wrapper and [target.*].
    mounts_file.write_text("/dev/sda1 / ext4 rw 0 0\n", encoding="utf-8")
    subprocess.run(
        [
            sys.executable,
            str(CARGO_SYNC_BIN),
            "--cargo-config",
            str(cargo_cfg),
            "--mount",
            str(mount),
            "--proc-mounts",
            str(mounts_file),
        ],
        check=True,
    )
    restored = cargo_cfg.read_text(encoding="utf-8")
    assert "target-dir" not in restored
    assert 'rustc-wrapper = "/home/crew/.local/bin/sccache"' in restored
    assert "[target.x86_64-unknown-linux-gnu]" in restored

    # User-chosen different target-dir is never overwritten or deleted.
    user_cfg = '[build]\ntarget-dir = "/data/my-custom-target"\n'
    cargo_cfg.write_text(user_cfg, encoding="utf-8")
    mounts_file.write_text(f"tmpfs {mount} tmpfs rw 0 0\n", encoding="utf-8")
    subprocess.run(
        [
            sys.executable,
            str(CARGO_SYNC_BIN),
            "--cargo-config",
            str(cargo_cfg),
            "--mount",
            str(mount),
            "--proc-mounts",
            str(mounts_file),
        ],
        check=True,
    )
    assert cargo_cfg.read_text(encoding="utf-8") == user_cfg
