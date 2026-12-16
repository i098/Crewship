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


def _base_vars(repo: Path, doc: dict) -> dict:
    return {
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


def _render_manifest(repo: Path, doc: dict, root: str, out_dir: Path) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    spec = {
        "root": root,
        "exclude": "/home/crew" if root == "/" else None,
        "profileDefaults": PROFILE_DEFAULTS,
        "tasks": _collect_list(repo, "tasks"),
        "ported": _collect_list(repo, "ported"),
        "vars": _base_vars(repo, doc),
    }
    spec_path = out_dir / "spec.json"
    spec_path.write_text(json.dumps(spec))
    subprocess.run(
        [
            sys.executable,
            str(repo / "nix/render.py"),
            str(repo),
            str(spec_path),
            str(out_dir / "render"),
        ],
        check=True,
    )
    return json.loads((out_dir / "render/manifest.json").read_text())


def _manifest_conditions(doc: dict) -> dict[str, bool]:
    profiles = {**PROFILE_DEFAULTS, **(doc.get("profiles") or {})}
    usage = doc.get("usage") or {}
    runner_up = doc.get("runner_up") or {}
    return {
        "agents": profiles.get("agents", False),
        "firstmate": profiles.get("firstmate", False),
        "chat": profiles.get("chat", False),
        "project_databases": profiles.get("project_databases", False),
        "token_suggestions": "token_suggestions" in doc,
        "board": "board" in doc,
        "github_board": "github_board" in doc,
        "usage": bool(usage.get("endpoint") or "") and bool(usage.get("enabled", True)),
        "blaze_xfs": bool(runner_up.get("build_gate", False))
        and bool(runner_up.get("blaze_xfs_mount") or ""),
    }


def _expected_manifest_entries(entries: list[dict], doc: dict) -> list[str]:
    conditions = _manifest_conditions(doc)
    infinitary = doc.get("infinitary") or {}
    account = infinitary.get("account") or doc.get("user", "crew")
    return sorted(
        entry["name"].replace("{infinitary_account}", account)
        for entry in entries
        if any(conditions.get(name, False) for name in entry["when"])
    )


MANIFEST_CASES = {
    "default": {},
    "none": {"profiles": {"agents": False, "firstmate": False}},
    "agents": {"profiles": {"agents": True, "firstmate": False}},
    "firstmate": {"profiles": {"agents": False, "firstmate": True}},
    "chat": {"profiles": {"agents": False, "firstmate": False, "chat": True}},
    "board": {"profiles": {"agents": False, "firstmate": False}, "board": {"history": 100}},
    "github_board": {
        "profiles": {"agents": False, "firstmate": False},
        "github_board": {"repo": "i098/board", "project": 1},
    },
    "token_suggestions": {
        "profiles": {"agents": False, "firstmate": False},
        "token_suggestions": {"fm_home": "/home/crew/Dev/firstmate"},
    },
    "usage": {
        "profiles": {"agents": False, "firstmate": False},
        "usage": {
            "endpoint": "https://usage.example/v1",
            "enabled": True,
            "mount": "/mnt/usage",
            "state_dir": "/var/lib/crewship/usage",
        },
    },
    "project_databases": {
        "profiles": {"agents": False, "firstmate": False, "project_databases": True}
    },
    "blaze_xfs": {
        "profiles": {"agents": False, "firstmate": False},
        "runner_up": {
            "repos": [{"repo": "i098/crewship", "slots": 1, "labels": ["crewship"]}],
            "build_gate": True,
            "blaze_xfs_mount": "/mnt/blaze",
        },
    },
}

SYSTEM_MANIFEST_CASES = {
    "default": {},
    "none": {"profiles": {"agents": False, "firstmate": True}},
    "custom_account": {
        "profiles": {"agents": True, "firstmate": False},
        "infinitary": {"account": "infinitary-user"},
    },
}


def test_checked_in_render_manifest_matches_rendered_home_entries(tmp_path: Path) -> None:
    manifest = json.loads((ROOT / "nix/render-manifest.json").read_text())
    condition_names = {
        "agents",
        "firstmate",
        "chat",
        "project_databases",
        "token_suggestions",
        "board",
        "github_board",
        "usage",
        "blaze_xfs",
    }
    assert {
        name for entry in manifest["home"]["entries"] + manifest["system"]["etc"] for name in entry["when"]
    } == condition_names
    from concurrent.futures import ThreadPoolExecutor

    def render_case(item: tuple[str, str, dict]) -> tuple[str, str, dict, list[str]]:
        kind, name, case = item
        doc = {
            "user": "crew",
            "home": "/home/crew",
            "workspace": "/home/crew/Dev",
            "data_dir": "",
            **case,
        }
        root = "/home/crew" if kind == "home" else "/"
        entries = manifest["home"]["entries"] if kind == "home" else manifest["system"]["etc"]
        actual = _render_manifest(ROOT, doc, root, tmp_path / kind / name)
        expected = _expected_manifest_entries(entries, doc)
        return kind, name, actual, expected

    tasks = [("home", name, case) for name, case in MANIFEST_CASES.items()] + [
        ("system", name, case) for name, case in SYSTEM_MANIFEST_CASES.items()
    ]
    exercised_home: set[str] = set()
    exercised_etc: set[str] = set()
    with ThreadPoolExecutor(max_workers=4) as pool:
        rendered_cases = list(pool.map(render_case, tasks))
    for kind, name, actual, expected in rendered_cases:
        if kind == "home":
            assert actual["entries"] == expected, name
            assert actual["etc"] == [], name
            assert sorted(p.name for p in (tmp_path / kind / name / "render/files").iterdir()) == expected
            exercised_home.update(expected)
        else:
            assert actual["etc"] == expected, name
            exercised_etc.update(expected)
    assert exercised_home == {entry["name"] for entry in manifest["home"]["entries"]}
    assert exercised_etc == {
        "sudoers.d/91-crew-infinitary-update",
        "sudoers.d/91-infinitary-user-infinitary-update",
    }


def test_ported_agent_area_files_are_skipped_by_renderer_and_kept_for_ansible(
    tmp_path: Path,
) -> None:
    """Intent: CREW-10 nix-agent-area — renderer stops reading the 15 agent-area task files while Ansible keeps them."""
    expected_ported = {
        "rex.yml",
        "chat.yml",
        "agents.yml",
        "omp_models.yml",
        "usage.yml",
        "token_suggestions.yml",
        "browser_prune.yml",
        "firstmate.yml",
        "dead_man_switch.yml",
        "gh_webhook.yml",
        "token_accel.yml",
        "gh_replies.yml",
        "github_board.yml",
        "board.yml",
        "project_databases.yml",
        "blaze_xfs.yml",
    }
    ported = set(_collect_list(ROOT, "ported"))
    tasks = set(_collect_list(ROOT, "tasks"))
    assert expected_ported <= ported
    assert expected_ported.isdisjoint(tasks)

    # Every legacy Ansible task file stays in place for ship.sh launch.
    for name in expected_ported:
        assert (ROOT / "blueprint/ansible/tasks" / name).is_file(), f"missing Ansible file {name}"

    # Running the renderer live produces no unported entries for any ported agent-area file.
    rendered_agent = _render_golden(ROOT, "agent", tmp_path / "clean-agent")
    for name in expected_ported:
        assert f"unported {name}:" not in rendered_agent

    # Neither golden listing contains any unported entry from the ported agent-area files.
    for role in ("agent", "fleet"):
        listing = (ROOT / "nix/tests/golden" / role).read_text()
        for name in expected_ported:
            assert f"unported {name}:" not in listing

    # Removing a ported file from crewship.ported makes render.py flag its steps as unported again.
    unported_repo = tmp_path / "unported-repo"
    unported_repo.mkdir()
    shutil.copytree(ROOT / "nix", unported_repo / "nix", symlinks=True)
    for sub in ("blueprint", "apps", "tools", "scripts", "docs"):
        (unported_repo / sub).symlink_to(ROOT / sub)
    agents_nix = unported_repo / "nix/system/agents.nix"
    agents_nix.write_text(agents_nix.read_text().replace('"rex.yml"\n', ""))

    reverted = _render_golden(unported_repo, "agent", tmp_path / "reverted-agent")
    assert "unported rex.yml: task file not in crewship.tasks" in reverted
    assert "unported rex.yml: Install the Rex user socket and server" in reverted
