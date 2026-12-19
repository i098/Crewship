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


def _collect_list(repo: Path, attr: str) -> list[str]:
    items: list[str] = []
    for p in sorted((repo / "nix/system").glob("*.nix")):
        m = re.search(rf"crewship\.{attr}\s*=\s*\[(.*?)\];", p.read_text(), re.S)
        if m:
            items.extend(re.findall(r'"([^"]+)"', m.group(1)))
    return list(dict.fromkeys(items))


def _render_golden(repo: Path, role: str, out_dir: Path) -> str:
    out_dir.mkdir(parents=True, exist_ok=True)
    doc = {
        "user": "crew",
        "home": "/home/crew",
        "workspace": "/home/crew/Dev",
        "data_dir": "",
        **ROLES[role],
    }
    tasks = _collect_list(repo, "tasks")
    ported = _collect_list(repo, "ported")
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
        "crewship_user_uid": "1000",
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
            "ported": ported,
            "vars": base_vars,
        }
        spec_path = out_dir / f"{role}-{name}-spec.json"
        spec_path.write_text(json.dumps(spec))
        subprocess.run(
            [sys.executable, str(repo / "nix/render.py"), str(repo), str(spec_path), str(out)],
            check=True,
        )
    res = subprocess.run(
        [
            sys.executable,
            str(repo / "nix/tests/golden.py"),
            str(sys_out / "files"),
            str(home_out / "files"),
        ],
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
        "foo.yml: Do thing: command acts at run time\nbar.yml: Other thing: stat acts at run time\n"
    )

    non_live = subprocess.run(
        [
            sys.executable,
            str(ROOT / "nix/tests/golden.py"),
            str(sys_out / "files"),
            str(home_out / "files"),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert non_live.stdout.splitlines() == [
        "unported bar.yml: Other thing",
        "unported foo.yml: Do thing",
    ]

    live = subprocess.run(
        [
            sys.executable,
            str(ROOT / "nix/tests/golden.py"),
            str(sys_out / "files"),
            str(home_out / "files"),
            "--live",
        ],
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

    # Adding a run-time Ansible step (even in a gated file or unlisted site.yml import) must fail golden diff.
    dirty_repo = tmp_path / "dirty-repo"
    dirty_repo.mkdir()
    shutil.copytree(ROOT / "blueprint", dirty_repo / "blueprint", symlinks=True)
    for sub in ("nix", "apps", "tools", "scripts", "docs"):
        (dirty_repo / sub).symlink_to(ROOT / sub)

    # 1. Gated still-unported file (project_databases.yml is off in both golden roles)
    project_databases_yml = dirty_repo / "blueprint/ansible/tasks/project_databases.yml"
    project_databases_yml.write_text(
        project_databases_yml.read_text()
        + "\n- name: Synthetic gated runtime step\n  ansible.builtin.command: /bin/true\n"
    )

    # 2. Unlisted task file imported from site.yml (not in crewship.tasks)
    unlisted_yml = dirty_repo / "blueprint/ansible/tasks/unlisted_synthetic.yml"
    unlisted_yml.write_text(
        "- name: Synthetic unlisted task\n  ansible.builtin.command: /bin/true\n"
    )
    site_yml = dirty_repo / "blueprint/ansible/site.yml"
    site_yml.write_text(
        site_yml.read_text().replace(
            "  post_tasks:",
            "    - name: Synthetic unlisted import\n"
            "      ansible.builtin.import_tasks: tasks/unlisted_synthetic.yml\n\n  post_tasks:",
            1,
        )
    )

    # 3. Unported nested import inside a ported parent file (data_dir.yml imported by preflight.yml)
    data_dir_yml = dirty_repo / "blueprint/ansible/tasks/data_dir.yml"
    data_dir_yml.write_text(
        data_dir_yml.read_text()
        + "\n- name: Synthetic nested unported step\n  ansible.builtin.command: /bin/true\n"
    )

    dirty_actual = _render_golden(dirty_repo, "agent", tmp_path / "dirty-agent")
    clean_expected = (ROOT / "nix/tests/golden/agent").read_text()
    assert dirty_actual != clean_expected
    assert "unported project_databases.yml: Synthetic gated runtime step" in dirty_actual
    assert "unported unlisted_synthetic.yml: task file not in crewship.tasks" in dirty_actual
    assert "unported unlisted_synthetic.yml: Synthetic unlisted task" in dirty_actual
    assert "unported data_dir.yml: Synthetic nested unported step" in dirty_actual
