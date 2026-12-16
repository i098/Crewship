#!/usr/bin/env python3
"""Wire or remove Cargo target-dir in ~/.cargo/config.toml based on tmpfs mount state."""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path

MARKER = "# crewship:rust-ram-disk"
SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*(?:#.*)?$")
TARGET_DIR_RE = re.compile(r'^\s*target-dir\s*=\s*"([^"]*)"(.*)$')


def _is_tmpfs_mounted(mount: Path, proc_mounts: Path) -> bool:
    if not proc_mounts.is_file():
        return False
    want = os.path.normpath(str(mount))
    try:
        lines = proc_mounts.read_text(encoding="utf-8").splitlines()
    except OSError:
        return False
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        # /proc/mounts escapes spaces as \040.
        mp = os.path.normpath(parts[1].replace("\\040", " "))
        fstype = parts[2]
        if mp == want and fstype == "tmpfs":
            return mount.is_dir() and os.access(mount, os.W_OK | os.X_OK)
    return False


def _find_build_section(lines: list[str]) -> tuple[int, int] | None:
    start = None
    for idx, line in enumerate(lines):
        m = SECTION_RE.match(line)
        if m:
            name = m.group(1).strip()
            if start is not None:
                return start, idx
            if name == "build":
                start = idx
    if start is not None:
        return start, len(lines)
    return None


def _is_managed_or_same_target(line: str, target_dir: str) -> tuple[bool, bool]:
    """Return (is_target_dir_line, is_owned_by_crewship)."""
    m = TARGET_DIR_RE.match(line)
    if not m:
        return False, False
    value, rest = m.group(1), m.group(2)
    owned = MARKER in rest or value == target_dir
    return True, owned


def _write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".toml.tmp")
    tmp.write_text(content, encoding="utf-8")
    os.chmod(tmp, 0o644)
    tmp.replace(path)


def _apply_mounted(
    lines: list[str],
    section: tuple[int, int] | None,
    target_dir: str,
    desired_line: str,
) -> list[str] | None:
    new_lines = list(lines)
    if section is None:
        if new_lines and new_lines[-1].strip() != "":
            new_lines.append("")
        new_lines.extend(["[build]", desired_line])
        return new_lines

    start, end = section
    for idx in range(start + 1, end):
        is_td, owned = _is_managed_or_same_target(new_lines[idx], target_dir)
        if is_td:
            if not owned or new_lines[idx] == desired_line:
                return None
            new_lines[idx] = desired_line
            return new_lines
    new_lines.insert(start + 1, desired_line)
    return new_lines


def _apply_unmounted(
    lines: list[str],
    section: tuple[int, int] | None,
    target_dir: str,
) -> list[str] | None:
    if section is None:
        return None
    start, end = section
    new_lines = list(lines)
    removed = False
    for idx in range(end - 1, start, -1):
        is_td, owned = _is_managed_or_same_target(new_lines[idx], target_dir)
        if is_td and owned:
            del new_lines[idx]
            end -= 1
            removed = True
    if not removed:
        return None
    # Drop an empty [build] header if nothing remains inside it.
    if not any(line.strip() for line in new_lines[start + 1 : end]):
        del new_lines[start:end]
        while new_lines and new_lines[-1].strip() == "":
            new_lines.pop()
    return new_lines


def sync_cargo_config(cargo_config: Path, mount: Path, target_dir: str, proc_mounts: Path) -> bool:
    mounted = _is_tmpfs_mounted(mount, proc_mounts)
    desired_line = f'target-dir = "{target_dir}" {MARKER}'

    if not cargo_config.exists():
        if not mounted:
            return False
        _write_atomic(cargo_config, f"[build]\n{desired_line}\n")
        return True

    orig = cargo_config.read_text(encoding="utf-8")
    lines = orig.splitlines()
    section = _find_build_section(lines)
    new_lines = (
        _apply_mounted(lines, section, target_dir, desired_line)
        if mounted
        else _apply_unmounted(lines, section, target_dir)
    )
    if new_lines is None:
        return False

    updated = ("\n".join(new_lines) + "\n") if new_lines else ""
    if updated == orig:
        return False
    _write_atomic(cargo_config, updated)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync ~/.cargo/config.toml target-dir with the Rust RAM disk mount state.",
    )
    parser.add_argument("--cargo-config", required=True, help="Path to Cargo config.toml.")
    parser.add_argument(
        "--mount",
        default="/var/cache/infinitary-rust-build",
        help="Mount point of the Rust build tmpfs.",
    )
    parser.add_argument(
        "--target-dir", default=None, help="Cargo target-dir path (default: <mount>/target)."
    )
    parser.add_argument(
        "--proc-mounts",
        default="/proc/mounts",
        help="Path to mounts table (default: /proc/mounts).",
    )
    args = parser.parse_args(argv)

    mount = Path(args.mount)
    target_dir = args.target_dir or f"{mount}/target"
    sync_cargo_config(Path(args.cargo_config), mount, target_dir, Path(args.proc_mounts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
