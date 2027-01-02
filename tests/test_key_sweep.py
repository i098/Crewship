"""Behavior tests for blueprint/maintenance/key-sweep.

Intent source: CREW-342, SCR-3657 and SCR-4422. The daily sweep scans home
folders, configuration, logs and services but not generated build caches or
skipped folders, alerts once for each new likely key, names the place and never
the key, and stays quiet for a listed key in its owner-only place.
"""

from __future__ import annotations

import grp
import os
import pwd
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from host_path import host_path

ROOT = Path(__file__).resolve().parent.parent
SWEEP_DIR = ROOT / "blueprint/maintenance/key-sweep"
RULES = SWEEP_DIR / "excludes.rules"
DECOYS = [
    "/root/backups-archive",
    "/home/administrator/ops-secrets",
    "/opt/secrets",
]
KEY = "ghp_" + "Rk7mQ2vX9pLc4TfW8nYb3HsJ6dGa1ZeU5oKi"
OTHER_KEY = "ghp_" + "Wd2nHq8sLx5Pv3Kt7Jm1Bc9Fz4Gr6Ya0UeNo"


def _gitleaks() -> str | None:
    configured = os.environ.get("GITLEAKS")
    if configured and Path(configured).is_file():
        return configured
    return shutil.which("gitleaks", path=host_path()) or shutil.which("gitleaks")


needs_gitleaks = pytest.mark.skipif(_gitleaks() is None, reason="needs gitleaks")


def _prefixed_rules(tree: Path, extra: list[str] | None = None) -> str:
    rules = [
        f"{tree}{line}"
        for line in RULES.read_text(encoding="utf-8").splitlines()
        if line
    ]
    return "\n".join(rules + (extra or [])) + "\n"


def _generate(tmp_path: Path, rules_text: str) -> tuple[list[str], subprocess.CompletedProcess[str]]:
    rules = tmp_path / "rules"
    rules.write_text(rules_text, encoding="utf-8")
    result = subprocess.run(
        [str(SWEEP_DIR / "crew-key-sweep-excludes"), str(rules)],
        env={"PATH": host_path()},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    lines = result.stdout.splitlines()
    assert result.returncode == 0, result.stderr
    assert lines and lines[0] == "[Service]"
    paths = []
    for line in lines[1:]:
        assert line.startswith("InaccessiblePaths=-"), line
        paths.append(line.removeprefix("InaccessiblePaths=-"))
    return paths, result


def _install_lib(tmp_path: Path, expected: str = "", skipped: tuple[Path, ...] = ()) -> Path:
    gitleaks = _gitleaks()
    assert gitleaks is not None
    lib = tmp_path / "lib"
    lib.mkdir()
    for name in ("crew-key-sweep.py", "gitleaks.toml", "report.tmpl", "skip.list"):
        shutil.copy(SWEEP_DIR / name, lib / name)
    with (lib / "skip.list").open("a", encoding="utf-8") as skips:
        skips.writelines(f"{path}\n" for path in skipped)
    (lib / "expected.list").write_text(expected, encoding="utf-8")
    (lib / "gitleaks").symlink_to(gitleaks)
    return lib


def _sweep(lib: Path, root: Path) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    state = lib.parent / "state"
    state.mkdir(exist_ok=True)
    result = subprocess.run(
        [sys.executable, "-I", str(lib / "crew-key-sweep.py"), "run", str(root)],
        env={"PATH": host_path(), "STATE_DIRECTORY": str(state)},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    output = result.stdout + result.stderr
    kept = output + "".join(path.read_bytes().decode(errors="replace") for path in state.iterdir())
    assert KEY not in kept and OTHER_KEY not in kept
    return result, result.stdout.splitlines()


def test_excludes_expand_rules_each_start_and_keep_home_config_logs_and_services(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    protected = [
        tree / "root/.ssh/authorized_keys",
        tree / "home/crew/.bashrc",
        tree / "home/crew/.config/app/config.env",
        tree / "etc/systemd/system/demo.service",
        tree / "etc/app/settings.ini",
        tree / "var/log/syslog",
        tree / "srv/agent/work/notes.txt",
    ]
    for path in protected:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x\n", encoding="utf-8")
    excluded = [
        tree / "srv/crew-worktrees/worker-1",
        tree / "srv/crew-cache",
        tree / "home/administrator/.cache/nix",
        tree / "root/.cache/nix",
        tree / "var/lib/ghr-crewship-fleet/runner/_work",
        tree / "var/lib/ghr-stargazing/.bun",
        tree / "var/lib/infinitary-worker/.config/infinitary/work/tasks/aa11/temp",
        tree / "var/lib/infinitary-worker/.config/infinitary/work/tasks/bb22/temp",
        tree / "var/lib/infinitary-worker/boa123-build",
        tree / "var/lib/infinitary-worker/.local/share/pnpm",
    ]
    for path in excluded:
        path.mkdir(parents=True, exist_ok=True)
        (path / "cached").write_text("x\n", encoding="utf-8")
    missing = str(tree / "missing-excluded-path")
    extra = [missing, f"{tree}/none-match-*"]

    paths, _ = _generate(tmp_path, _prefixed_rules(tree, extra))
    assert missing in paths
    assert not any("none-match-" in path for path in paths)
    for path in excluded:
        assert any(path == Path(item) or path.is_relative_to(Path(item)) for item in paths), path
    excluded_roots = [Path(path) for path in paths if Path(path).is_relative_to(tree)]
    for keep in protected:
        for excluded_path in excluded_roots:
            assert not keep.is_relative_to(excluded_path), (keep, excluded_path)

    (tree / "var/lib/infinitary-worker/.config/infinitary/work/tasks/cc33/temp").mkdir(parents=True)
    (tree / "var/lib/infinitary-worker/boa999").mkdir(parents=True)
    later, _ = _generate(tmp_path, _prefixed_rules(tree, extra))
    assert str(tree / "var/lib/infinitary-worker/.config/infinitary/work/tasks/cc33/temp") in later
    assert str(tree / "var/lib/infinitary-worker/boa999") in later


@needs_gitleaks
def test_sweep_finds_planted_keys_and_alerts_once_for_each_new_value(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    targets = [
        tree / "home/crew/notes/token.txt",
        tree / "etc/demo/config.env",
        tree / "var/log/app.log",
        tree / "etc/systemd/system/demo.service",
    ]
    excluded_cache = tree / "srv/crew-worktrees/worker-1/cache.txt"
    skipped = tree / "opt/hidden"
    for target in [*targets, excluded_cache, skipped / "secret.env"]:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"GH_TOKEN={KEY}\n", encoding="utf-8")
    excluded_paths, _ = _generate(tmp_path, _prefixed_rules(tree))
    for path in map(Path, excluded_paths):
        if path.is_relative_to(tree) and path.is_dir():
            shutil.rmtree(path)

    lib = _install_lib(tmp_path, skipped=(skipped,))
    result, lines = _sweep(lib, tree)
    assert result.returncode == 0, result.stdout + result.stderr
    alerts = [line for line in lines if line.startswith("<1>")]
    assert len(alerts) == 1
    assert alerts[0] in {f'<1>new likely keys: 1; "{target}" line 1 rule github-pat' for target in targets}
    listed = (lib.parent / "state" / "check-findings.tsv").read_text(encoding="utf-8").splitlines()
    assert sorted(row.split("\t")[2] for row in listed) == sorted(f'"{target}"' for target in targets)

    _, again = _sweep(lib, tree)
    assert again == ["<6>sweep read 4 files and scanned the 0 with new content; 1 different likely keys in 4 findings"]

    (tree / "home/crew/new.env").write_text(f"GH_TOKEN={OTHER_KEY}\n", encoding="utf-8")
    _, later = _sweep(lib, tree)
    assert [line for line in later if line.startswith("<1>")] == [
        f'<1>new likely keys: 1; "{tree}/home/crew/new.env" line 1 rule github-pat'
    ]


@needs_gitleaks
def test_listed_key_is_quiet_only_in_its_owner_only_place(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    home = tree / "home.json"
    tree.mkdir()
    home.write_text(f'{{"token":"{KEY}"}}\n', encoding="utf-8")
    home.chmod(0o600)
    owner = pwd.getpwuid(os.getuid()).pw_name
    group = grp.getgrgid(os.getgid()).gr_name
    lib = _install_lib(tmp_path, expected=f"^{tree}/home\\.json$\tgithub-pat\t{owner}\t{group}\t600\n")

    _, lines = _sweep(lib, tree)
    assert not [line for line in lines if line.startswith("<1>")]
    home.chmod(0o644)
    _, lines = _sweep(lib, tree)
    assert [line for line in lines if line.startswith("<1>")] == [
        f'<1>new likely keys: 1; "{home}" line 1 rule github-pat'
    ]


def test_sweep_does_not_run_without_all_three_skipped_folders(tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    lib.mkdir()
    shutil.copy(SWEEP_DIR / "crew-key-sweep.py", lib / "crew-key-sweep.py")
    (lib / "skip.list").write_text("\n".join(DECOYS[:2]) + "\n", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-I", str(lib / "crew-key-sweep.py"), "run", str(tmp_path)],
        env={"PATH": host_path(), "STATE_DIRECTORY": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 1
    assert result.stdout == "<3>sweep did not run: skip.list does not name all three decoys\n"


def test_start_keeps_decoys_and_starts_service_when_an_excluded_path_is_missing(tmp_path: Path) -> None:
    lib = tmp_path / "lib"
    lib.mkdir()
    for name in ("crew-key-sweep-excludes", "crew-key-sweep-start"):
        shutil.copy(SWEEP_DIR / name, lib / name)
    existing = tmp_path / "cache/new"
    existing.mkdir(parents=True)
    missing = tmp_path / "cache/gone"
    per_task = tmp_path / "tasks/abc/temp"
    per_task.mkdir(parents=True)
    (lib / "excludes.rules").write_text(
        "\n".join([str(existing), str(missing), f"{tmp_path}/tasks/*/temp", f"{tmp_path}/none-*"]) + "\n",
        encoding="utf-8",
    )
    dropin_dir = tmp_path / "run/crew-key-sweep.service.d"
    dropin_dir.mkdir(parents=True)
    decoys = "[Service]\n" + "\n".join(f"InaccessiblePaths=-{path}" for path in DECOYS) + "\n"
    (dropin_dir / "decoys.conf").write_text(decoys, encoding="utf-8")
    log = tmp_path / "systemctl.log"
    stub = tmp_path / "systemctl"
    stub.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{log}'\n", encoding="utf-8")
    stub.chmod(0o755)

    result = subprocess.run(
        ["bash", str(lib / "crew-key-sweep-start")],
        env={
            "PATH": host_path(),
            "KEY_SWEEP_DROPIN_DIR": str(dropin_dir),
            "KEY_SWEEP_SYSTEMCTL": f"sh {stub}",
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert (dropin_dir / "decoys.conf").read_text(encoding="utf-8") == decoys
    dropin = (dropin_dir / "crewship-excludes.conf").read_text(encoding="utf-8")
    assert "[Service]" in dropin
    assert f"InaccessiblePaths=-{existing}" in dropin
    assert f"InaccessiblePaths=-{missing}" in dropin
    assert f"InaccessiblePaths=-{per_task}" in dropin
    assert "none-" not in dropin
    assert log.read_text(encoding="utf-8").splitlines() == [
        "daemon-reload",
        "start --no-block crew-key-sweep.service",
    ]
    assert sorted(path.name for path in dropin_dir.iterdir()) == ["crewship-excludes.conf", "decoys.conf"]
