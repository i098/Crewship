"""Tests for native Nix CI area port (runner-up, Docker, Forgejo, cf-runner, retired CI pool)."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

PORTED_CI_TASKS = (
    "ci_pool_retired.yml",
    "runner_up.yml",
    "cloudflare_runner.yml",
    "docker.yml",
    "forgejo.yml",
)


def _load_cf_runner():
    spec = importlib.util.spec_from_file_location(
        "cf_runner_mod", ROOT / "blueprint/maintenance/cf-runner.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_ci_task_files_stay_on_disk_and_are_skipped_by_renderer(tmp_path: Path) -> None:
    """Intent: goal keeps the 5 legacy CI Ansible files for ship.sh launch while render.py skips them."""
    for name in PORTED_CI_TASKS:
        assert (ROOT / "blueprint/ansible/tasks" / name).is_file(), f"missing legacy file {name}"

    spec_path = tmp_path / "spec.json"
    out_dir = tmp_path / "out"
    spec = {
        "root": "/",
        "exclude": "/home/crew",
        "profileDefaults": {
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
        },
        "tasks": [],
        "ported": list(PORTED_CI_TASKS),
        "vars": {
            "crewship": {
                "user": "crew",
                "home": "/home/crew",
                "workspace": "/home/crew/Dev",
                "data_dir": "",
                "profiles": {"docker": True, "forgejo": True, "agents": True},
                "runner_up": {
                    "repos": [{"repo": "i098/crewship", "slots": 2, "labels": ["crewship"]}]
                },
                "cloudflare_runner": {"repos": [{"repo": "i098/crewship", "label": "cf"}]},
            },
            "crewship_repo": str(ROOT),
            "ansible_facts": {
                "architecture": "x86_64",
                "user_id": "crew",
                "processor_vcpus": 8,
                "memtotal_mb": 16384,
            },
            "ansible_managed": "Crewship managed (Nix)",
            "crewship_group": "crew",
            "crewship_account_ready": True,
            "crewship_retired_found": {"existing": []},
        },
    }
    spec_path.write_text(json.dumps(spec))
    subprocess.run(
        [sys.executable, str(ROOT / "nix/render.py"), str(ROOT), str(spec_path), str(out_dir)],
        check=True,
    )
    unported = (out_dir / "unported").read_text().splitlines()
    for name in PORTED_CI_TASKS:
        matches = [line for line in unported if line.startswith(f"{name}:")]
        assert matches == [], f"ported CI file {name} leaked into unported: {matches}"
    assert not (out_dir / "files/etc/docker/daemon.json").exists()
    assert not (out_dir / "files/etc/systemd/system/runnerup.slice").exists()


def test_cf_runner_prefers_systemd_credentials_directory(tmp_path: Path, monkeypatch) -> None:
    """Intent: SCR-581 fix 1 + SCR-469 deliver cf-runner dispatch-token via LoadCredentialEncrypted."""
    mod = _load_cf_runner()
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "worker-url").write_text("https://worker.example.invalid\n")
    (state_dir / "dispatch-token").write_text("legacy-plaintext-token\n")

    cred_dir = tmp_path / "creds"
    cred_dir.mkdir()
    (cred_dir / "dispatch-token").write_text("encrypted-credstore-token\n")

    seen_tokens: list[str] = []

    def fake_dispatch(repo: str, label: str, job_id: int, url: str, token: str) -> int:
        seen_tokens.append(token)
        return 101

    monkeypatch.setattr(mod, "dispatch_job", fake_dispatch)
    monkeypatch.setattr(
        mod,
        "all_jobs",
        lambda cfg: [
            {"id": 42, "repo": "i098/crewship", "status": "queued", "labels": ["cf-crewship"]}
        ],
    )

    config = {
        "state_dir": str(state_dir),
        "max_instances": 2,
        "repos": [{"repo": "i098/crewship", "label": "cf-crewship"}],
    }

    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(cred_dir))
    mod.poll(config, {}, now=1000.0)
    assert seen_tokens == ["encrypted-credstore-token"]

    seen_tokens.clear()
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    mod.poll(config, {}, now=1000.0)
    assert seen_tokens == ["legacy-plaintext-token"]
