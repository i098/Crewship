from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
from host_path import host_path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "blueprint/maintenance/sentrux-plugins-sync"


def _make_bundle(store_root: Path, name: str, *, valid: bool = True, via_share: bool = False) -> tuple[Path, Path]:
    pkg = store_root / name
    bin_dir = pkg / "bin"
    grammars = pkg / "share/sentrux/grammars"
    bin_dir.mkdir(parents=True, exist_ok=True)
    (bin_dir / "sentrux").write_text("#!/bin/sh\n", encoding="utf-8")
    (bin_dir / "sentrux").chmod(0o755)
    if valid:
        lang = grammars / "vlang"
        (lang / "queries").mkdir(parents=True, exist_ok=True)
        (lang / "grammars").mkdir(parents=True, exist_ok=True)
        (lang / "plugin.toml").write_text('name = "vlang"\n', encoding="utf-8")
        (lang / "queries/tags.scm").write_text("\n", encoding="utf-8")
        (lang / "grammars/linux-x86_64.so").write_bytes(b"so")
    else:
        grammars.mkdir(parents=True, exist_ok=True)
    profile = store_root.parent / f"profile-{name}{'-share' if via_share else ''}"
    (profile / "bin").mkdir(parents=True, exist_ok=True)
    (profile / "bin/sentrux").symlink_to(bin_dir / "sentrux")
    if via_share:
        (profile / "share/sentrux").mkdir(parents=True, exist_ok=True)
        (profile / "share/sentrux/grammars").symlink_to(grammars)
    return profile, grammars


def _run_sync(
    home: Path,
    profile: Path,
    store_root: Path,
    *,
    account: str | None = None,
    bin_dir: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    env = {
        "PATH": host_path(bin_dir) if bin_dir else host_path(),
        "SENTRUX_PLUGINS_STORE_PREFIX": str(store_root) + "/",
    }
    args = [str(SCRIPT)]
    if account is not None:
        args.extend(["--account", account])
    else:
        args.extend(["--home", str(home)])
    args.extend(["--profile", str(profile)])
    return subprocess.run(args, env=env, capture_output=True, text=True, timeout=30, check=False)


def _setup_initial_state(home: Path, state: str, old_bundle: Path) -> None:
    sentrux_dir = home / ".sentrux"
    plugins = sentrux_dir / "plugins"
    if state == "no-sentrux-dir":
        return
    sentrux_dir.mkdir(parents=True, exist_ok=True)
    if state == "missing":
        return
    if state == "symlink-old":
        plugins.symlink_to(old_bundle)
    elif state == "symlink-dangling":
        plugins.symlink_to(old_bundle / "gone")
    elif state == "real-dir":
        (plugins / "custom").mkdir(parents=True)
        (plugins / "custom/keep.txt").write_text("preserved\n", encoding="utf-8")
    elif state == "regular-file":
        plugins.write_text("not-a-dir\n", encoding="utf-8")


@pytest.mark.parametrize(
    "initial_state",
    ["no-sentrux-dir", "missing", "symlink-old", "symlink-dangling", "real-dir", "regular-file"],
)
@pytest.mark.parametrize(
    "profile_kind",
    ["missing", "no-sentrux", "dangling-profile", "empty-grammars", "outside-store", "valid-bin", "valid-share"],
)
def test_bounded_state_matrix(tmp_path: Path, initial_state: str, profile_kind: str) -> None:
    store_root = tmp_path / "store"
    outside_root = tmp_path / "outside"
    store_root.mkdir()
    outside_root.mkdir()
    _, old_bundle = _make_bundle(store_root, "sentrux-old")
    home = tmp_path / "home"
    home.mkdir()
    _setup_initial_state(home, initial_state, old_bundle)
    plugins = home / ".sentrux/plugins"
    before_is_symlink = plugins.is_symlink()
    before_target = os.readlink(plugins) if before_is_symlink else None
    before_exists = plugins.exists()

    expected_bundle: Path | None = None
    if profile_kind == "missing":
        profile = tmp_path / "absent-profile"
        expected_rc = 0
    elif profile_kind == "no-sentrux":
        profile = tmp_path / "empty-profile"
        (profile / "bin").mkdir(parents=True)
        expected_rc = 0
    elif profile_kind == "dangling-profile":
        profile = tmp_path / "dangling-profile"
        profile.symlink_to(tmp_path / "does-not-exist")
        expected_rc = 1
    elif profile_kind == "empty-grammars":
        profile, _ = _make_bundle(store_root, "sentrux-empty", valid=False)
        expected_rc = 1
    elif profile_kind == "outside-store":
        profile, _ = _make_bundle(outside_root, "sentrux-outside", valid=True)
        expected_rc = 1
    elif profile_kind == "valid-bin":
        profile, expected_bundle = _make_bundle(store_root, "sentrux-new", valid=True, via_share=False)
        expected_rc = 0
    else:
        profile, expected_bundle = _make_bundle(store_root, "sentrux-share", valid=True, via_share=True)
        expected_rc = 0

    result = _run_sync(home, profile, store_root)
    assert result.returncode == expected_rc, result.stderr + result.stdout

    if expected_bundle is not None:
        assert plugins.is_symlink()
        assert Path(os.readlink(plugins)) == expected_bundle
        if initial_state == "real-dir":
            backups = list((home / ".local/state/crewship").glob("sentrux-plugins-backup-*/plugins/custom/keep.txt"))
            assert len(backups) == 1
            assert backups[0].read_text(encoding="utf-8") == "preserved\n"
        if initial_state == "regular-file":
            backups = list((home / ".local/state/crewship").glob("sentrux-plugins-backup-*/plugins"))
            assert len(backups) == 1
            assert backups[0].read_text(encoding="utf-8") == "not-a-dir\n"
        second = _run_sync(home, profile, store_root)
        assert second.returncode == 0, second.stderr + second.stdout
        assert Path(os.readlink(plugins)) == expected_bundle
        backup_dirs = list((home / ".local/state/crewship").glob("sentrux-plugins-backup-*"))
        assert len(backup_dirs) == (1 if initial_state in {"real-dir", "regular-file"} else 0)
    else:
        assert plugins.is_symlink() == before_is_symlink
        if before_is_symlink:
            assert os.readlink(plugins) == before_target
        else:
            assert plugins.exists() == before_exists


def test_updates_across_profile_switch_and_resolves_account(tmp_path: Path) -> None:
    store_root = tmp_path / "store"
    store_root.mkdir()
    profile_v1, bundle_v1 = _make_bundle(store_root, "sentrux-1")
    profile_v2, bundle_v2 = _make_bundle(store_root, "sentrux-2")
    active = tmp_path / "agents-tools"
    active.symlink_to(profile_v1)

    home = tmp_path / "worker-home"
    home.mkdir()
    stub_bin = tmp_path / "bin"
    stub_bin.mkdir()
    getent = stub_bin / "getent"
    getent.write_text(f"#!/bin/sh\necho 'worker:x:997:982::{home}:/bin/bash'\n", encoding="utf-8")
    getent.chmod(0o755)

    first = _run_sync(home, active, store_root, account="worker", bin_dir=stub_bin)
    assert first.returncode == 0, first.stderr + first.stdout
    assert Path(os.readlink(home / ".sentrux/plugins")) == bundle_v1

    next_link = tmp_path / "agents-tools.next"
    next_link.symlink_to(profile_v2)
    os.replace(next_link, active)

    second = _run_sync(home, active, store_root, account="worker", bin_dir=stub_bin)
    assert second.returncode == 0, second.stderr + second.stdout
    assert Path(os.readlink(home / ".sentrux/plugins")) == bundle_v2


def test_refuses_symlinked_sentrux_dir(tmp_path: Path) -> None:
    store_root = tmp_path / "store"
    store_root.mkdir()
    profile, _ = _make_bundle(store_root, "sentrux-1")
    home = tmp_path / "home"
    home.mkdir()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (home / ".sentrux").symlink_to(outside)

    result = _run_sync(home, profile, store_root)
    assert result.returncode != 0
    assert not (outside / "plugins").exists()
