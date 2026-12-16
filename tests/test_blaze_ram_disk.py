"""Tests for the offline Blaze toolchain shelf seeder and store warmer."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEED_BIN = ROOT / "blueprint/maintenance/infinitary-blaze-seed"


def _make_stub_env(tmp_path: Path, blaze_script: str) -> tuple[dict[str, str], Path, Path, Path]:
    stub_dir = tmp_path / "bin"
    stub_dir.mkdir(exist_ok=True)
    log_file = tmp_path / "logger.out"
    blaze_log = tmp_path / "blaze.out"

    logger_bin = stub_dir / "logger"
    logger_bin.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$*" >> "{log_file}"\n',
        encoding="utf-8",
    )
    logger_bin.chmod(0o755)

    blaze_bin = stub_dir / "blaze"
    blaze_bin.write_text(
        f"#!/bin/sh\n{blaze_script}\n",
        encoding="utf-8",
    )
    blaze_bin.chmod(0o755)

    env = {
        **os.environ,
        "PATH": f"{stub_dir}:{os.environ.get('PATH', '')}",
        "STUB_BLAZE_LOG": str(blaze_log),
    }
    return env, log_file, blaze_log, blaze_bin


def _make_shelf(tmp_path: Path, files: dict[str, bytes]) -> Path:
    shelf = tmp_path / "shelf"
    shelf.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = shelf / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content)
    return shelf


def test_seed_help_exits_zero() -> None:
    """Intent: Crewship Nix CI runs `<pkg> --help` on every packaged tool."""
    res = subprocess.run(
        [sys.executable, str(SEED_BIN), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0
    assert "infinitary-blaze-seed" in res.stdout


def test_seed_copies_shelf_privately_and_warms_offline(tmp_path: Path) -> None:
    """Intent: SCR-901 offline boot seeding populates ~/.blaze/toolchain and runs blaze warm-toolchain --offline."""
    home = tmp_path / "worker-home"
    home.mkdir()
    shelf = _make_shelf(
        tmp_path,
        {
            "ff5f7d635cadc83cd60296e92c7144f0a5133b27baf5dd420ac66e8b37761fa6": b"manifest-bytes",
            "0123456789abcdef": b"pack-bytes",
        },
    )
    env, log_file, blaze_log, blaze_bin = _make_stub_env(
        tmp_path,
        'printf "HOME=%s MAX=%s ARGS=%s\\n" "$HOME" "$BLAZE_STORE_MAX_GB" "$*" >> "$STUB_BLAZE_LOG"',
    )

    first = subprocess.run(
        [
            sys.executable,
            str(SEED_BIN),
            "--home",
            str(home),
            "--shelf",
            str(shelf),
            "--blaze",
            str(blaze_bin),
            "--store-max-gb",
            "12",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert first.returncode == 0, first.stderr
    assert stat.S_IMODE((home / ".blaze").stat().st_mode) == 0o700
    assert stat.S_IMODE((home / ".blaze/toolchain").stat().st_mode) == 0o700
    assert (home / ".blaze/toolchain/0123456789abcdef").read_bytes() == b"pack-bytes"
    assert f"HOME={home} MAX=12 ARGS=warm-toolchain --offline\n" == blaze_log.read_text(
        encoding="utf-8"
    )
    assert "shelf_seeded=2 shelf_kept=0 warm=ok" in log_file.read_text(encoding="utf-8")

    # Second run is idempotent: keeps identical shelf files without rewriting them.
    second = subprocess.run(
        [
            sys.executable,
            str(SEED_BIN),
            "--home",
            str(home),
            "--shelf",
            str(shelf),
            "--blaze",
            str(blaze_bin),
            "--store-max-gb",
            "12",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert second.returncode == 0, second.stderr
    assert "shelf_seeded=0 shelf_kept=2 warm=ok" in log_file.read_text(encoding="utf-8")


def test_seed_updates_changed_shelf_file_atomically(tmp_path: Path) -> None:
    """Intent: Nix package upgrades replace stale toolchain shelf files in place."""
    home = tmp_path / "worker-home"
    home.mkdir()
    shelf = _make_shelf(tmp_path, {"manifest": b"v1"})
    env, log_file, _blaze_log, blaze_bin = _make_stub_env(tmp_path, "exit 0")

    res1 = subprocess.run(
        [
            sys.executable,
            str(SEED_BIN),
            "--home",
            str(home),
            "--shelf",
            str(shelf),
            "--blaze",
            str(blaze_bin),
            "--skip-warm",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res1.returncode == 0, res1.stderr

    (shelf / "manifest").write_bytes(b"v2-updated")
    res2 = subprocess.run(
        [
            sys.executable,
            str(SEED_BIN),
            "--home",
            str(home),
            "--shelf",
            str(shelf),
            "--blaze",
            str(blaze_bin),
            "--skip-warm",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res2.returncode == 0, res2.stderr
    assert (home / ".blaze/toolchain/manifest").read_bytes() == b"v2-updated"
    assert "shelf_seeded=1 shelf_kept=0 warm=skipped" in log_file.read_text(encoding="utf-8")


def test_seed_propagates_warm_failure_and_logs_error(tmp_path: Path) -> None:
    """Intent: Captain rule 'always run blaze' - offline warm failure must fail the seed unit cleanly."""
    home = tmp_path / "worker-home"
    home.mkdir()
    shelf = _make_shelf(tmp_path, {"manifest": b"bytes"})
    env, log_file, _blaze_log, blaze_bin = _make_stub_env(
        tmp_path,
        'echo "error: store full" >&2; exit 75',
    )

    res = subprocess.run(
        [
            sys.executable,
            str(SEED_BIN),
            "--home",
            str(home),
            "--shelf",
            str(shelf),
            "--blaze",
            str(blaze_bin),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 75
    assert "error: store full" in res.stderr
    assert "warm=failed rc=75" in log_file.read_text(encoding="utf-8")


def test_seed_refuses_missing_or_empty_shelf_and_symlink_blaze_dir(tmp_path: Path) -> None:
    """Intent: Guard against missing/empty shelf or symlinked ~/.blaze directory."""
    home = tmp_path / "worker-home"
    home.mkdir()
    env, log_file, _blaze_log, blaze_bin = _make_stub_env(tmp_path, "exit 0")

    missing = subprocess.run(
        [
            sys.executable,
            str(SEED_BIN),
            "--home",
            str(home),
            "--shelf",
            str(tmp_path / "absent"),
            "--blaze",
            str(blaze_bin),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing.returncode == 1
    assert "shelf missing" in log_file.read_text(encoding="utf-8")

    empty_shelf = tmp_path / "empty-shelf"
    empty_shelf.mkdir()
    empty = subprocess.run(
        [
            sys.executable,
            str(SEED_BIN),
            "--home",
            str(home),
            "--shelf",
            str(empty_shelf),
            "--blaze",
            str(blaze_bin),
            "--skip-warm",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert empty.returncode == 1
    assert "shelf empty" in log_file.read_text(encoding="utf-8")

    real_shelf = _make_shelf(tmp_path, {"manifest": b"ok"})
    sym_home = tmp_path / "sym-home"
    sym_home.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (sym_home / ".blaze").symlink_to(outside)
    sym = subprocess.run(
        [
            sys.executable,
            str(SEED_BIN),
            "--home",
            str(sym_home),
            "--shelf",
            str(real_shelf),
            "--blaze",
            str(blaze_bin),
            "--skip-warm",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert sym.returncode == 1
    assert "refusing symlink directory" in log_file.read_text(encoding="utf-8")
