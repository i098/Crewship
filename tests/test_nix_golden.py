"""Tests for nix/tests/golden.py unported step tracking and golden role parity."""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PROFILE_DEFAULTS = {
    "agents": True,
    "development": False,
    "sgrep": False,
    "firstmate": True,
    "docker": False,
    "tailscale": False,
    "desktop": False,
    "fleet_guards": False,
    "project_databases": False,
    "jj": False,
    "fdu": False,
    "vphone": False,
    "fleet_browsers": False,
    "chat": False,
    "gateway": False,
    "forgejo": False,
}

LATEST = {
    "rex": {"version": "1.0.1"},
    "omp": "14.0.0",
    "psutil": {"version": "7.0.0", "sha256": ["0" * 64]},
    "obscura": {
        "version": "1.0.0",
        "assets": {"linux-x86_64": {"url": "https://example.invalid/asset", "sha256": "0" * 64}},
    },
    "voxl": {
        "version": "1.0.0",
        "assets": {"linux-x86_64": {"url": "https://example.invalid/asset", "sha256": "0" * 64}},
    },
}

ROLES = {
    "agent": {},
    "fleet": {
        "profiles": {
            "docker": True,
            "desktop": True,
            "fleet_guards": True,
            "fleet_browsers": True,
            "gateway": True,
        },
        "runner_up": {"repos": [{"repo": "i098/crewship", "slots": 2, "labels": ["crewship"]}]},
        "imessage": {"owner": "+15550000000"},
        "board": {"github_sink": {"repo": "i098/board", "issue": 7}},
        "signal": {"account": "+15551234567"},
    },
}


def _collect_tasks(repo: Path) -> list[str]:
    tasks: list[str] = []
    for p in sorted((repo / "nix/system").glob("*.nix")):
        m = re.search(r"crewship\.tasks\s*=\s*\[(.*?)\];", p.read_text(), re.S)
        if m:
            tasks.extend(re.findall(r'"([^"]+)"', m.group(1)))
    return list(dict.fromkeys(tasks))


def _render_golden(repo: Path, role: str, out_dir: Path) -> str:
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = {"user": "crew", "home": "/home/crew", "workspace": "/home/crew/Dev", "data_dir": "", **ROLES[role]}
    tasks = _collect_tasks(repo)
    base_vars = {
        "crewship": doc,
        "crewship_repo": str(repo),
        "ansible_facts": {
            "architecture": "x86_64",
            "user_id": "crew",
            "processor_vcpus": 8,
            "memtotal_mb": 16384,
            "distribution_release": "noble",
        },
        "ansible_managed": "Crewship managed (Nix)",
        "crewship_group": "crew",
        "crewship_account_ready": True,
        "crewship_retired_found": {"existing": []},
        "crewship_latest": LATEST,
    }
    sys_out = out_dir / f"{role}-system"
    home_out = out_dir / f"{role}-home"
    for name, root, exclude, out in [
        ("system", "/", "/home/crew", sys_out),
        ("home", "/home/crew", None, home_out),
    ]:
        spec = {
            "root": root,
            "exclude": exclude,
            "profileDefaults": PROFILE_DEFAULTS,
            "tasks": tasks,
            "vars": base_vars,
        }
        spec_path = out_dir / f"{role}-{name}-spec.json"
        spec_path.write_text(json.dumps(spec))
        subprocess.run(
            [sys.executable, str(repo / "nix/render.py"), str(repo), str(spec_path), str(out)],
            check=True,
        )
    res = subprocess.run(
        [sys.executable, str(repo / "nix/tests/golden.py"), str(sys_out / "files"), str(home_out / "files")],
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout


def test_golden_py_includes_unported_only_when_not_live(tmp_path: Path) -> None:
    sys_out = tmp_path / "sys"
    home_out = tmp_path / "home"
    (sys_out / "files/etc/systemd/system").mkdir(parents=True)
    (home_out / "files/.config/systemd/user").mkdir(parents=True)
    (sys_out / "unported").write_text("foo.yml: Do thing: command acts at run time\n")
    (home_out / "unported").write_text(
        "foo.yml: Do thing: command acts at run time\n"
        "bar.yml: Other thing: stat acts at run time\n"
    )

    non_live = subprocess.run(
        [sys.executable, str(ROOT / "nix/tests/golden.py"), str(sys_out / "files"), str(home_out / "files")],
        check=True,
        capture_output=True,
        text=True,
    )
    assert non_live.stdout.splitlines() == [
        "unported bar.yml: Other thing: stat acts at run time",
        "unported foo.yml: Do thing: command acts at run time",
    ]

    live = subprocess.run(
        [sys.executable, str(ROOT / "nix/tests/golden.py"), str(sys_out / "files"), str(home_out / "files"), "--live"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert live.stdout.strip() == ""


def test_golden_roles_match_and_catch_new_runtime_ansible_step(tmp_path: Path) -> None:
    for role in ("agent", "fleet"):
        expected = (ROOT / "nix/tests/golden" / role).read_text()
        actual = _render_golden(ROOT, role, tmp_path / f"clean-{role}")
        assert actual == expected

    # Adding a run-time Ansible step without updating golden files must change golden.py output.
    dirty_repo = tmp_path / "dirty-repo"
    for sub in ("blueprint", "nix", "apps", "tools", "scripts"):
        shutil.copytree(ROOT / sub, dirty_repo / sub, symlinks=True)
    (dirty_repo / "docs").mkdir()
    shutil.copy2(ROOT / "docs/validation-postmortems.md", dirty_repo / "docs/validation-postmortems.md")

    account_yml = dirty_repo / "blueprint/ansible/tasks/account.yml"
    account_yml.write_text(
        account_yml.read_text()
        + "\n- name: Synthetic unported runtime step\n  ansible.builtin.command: /bin/true\n"
    )

    dirty_actual = _render_golden(dirty_repo, "agent", tmp_path / "dirty-agent")
    clean_expected = (ROOT / "nix/tests/golden/agent").read_text()
    assert dirty_actual != clean_expected
    assert "unported account.yml: Synthetic unported runtime step: command acts at run time" in dirty_actual
