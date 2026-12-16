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


def test_runner_up_maintain_guard_uses_system_scope_when_configured(tmp_path: Path) -> None:
    """Intent: runner-up-maintain guard controls system runner-up-<inst>.service units in Nix mode."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log_file = tmp_path / "systemctl.log"

    (bin_dir / "systemctl").write_text(
        f"#!/bin/sh\nprintf '%s\\n' \"$*\" >> {log_file}\n"
        'case "$1" in is-active) echo active; exit 0 ;; is-failed) exit 1 ;; stop) exit 0 ;; esac\n'
    )
    (bin_dir / "systemctl").chmod(0o755)
    (bin_dir / "docker").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "docker").chmod(0o755)
    (bin_dir / "df").write_text("#!/bin/sh\necho 'Use% Avail'\necho '95% 5G'\n")
    (bin_dir / "df").chmod(0o755)
    (bin_dir / "flock").write_text("#!/bin/sh\nexit 0\n")
    (bin_dir / "flock").chmod(0o755)
    (bin_dir / "timeout").write_text(
        '#!/bin/sh\nwhile [ "$#" -gt 0 ]; do case "$1" in -*) shift ;; *) shift; break ;; esac; done\nexec "$@"\n'
    )
    (bin_dir / "timeout").chmod(0o755)

    state_file = tmp_path / "guard.paused"
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "RUNNER_UP_SYSTEMCTL_SCOPE": "system",
        "RUNNER_UP_UNIT_PREFIX": "runner-up-",
        "RUNNER_UP_INSTANCES": "i098-crewship",
        "RUNNER_UP_GUARD_PATH": str(tmp_path),
        "RUNNER_UP_GUARD_STATE": str(state_file),
        "RUNNER_UP_IO_STATE": str(tmp_path / "io.paused"),
        "RUNNER_UP_PRESSURE_FILE": str(tmp_path / "missing-pressure"),
        "RUNNER_UP_PAUSE_PCT": "80",
        "RUNNER_UP_RESUME_PCT": "75",
    }
    subprocess.run(
        ["/bin/sh", str(ROOT / "blueprint/maintenance/runner-up-maintain"), "guard"],
        env=env,
        check=True,
    )
    calls = log_file.read_text().splitlines()
    assert "is-active runner-up-i098-crewship.service" in calls
    assert "stop runner-up-i098-crewship.service" in calls
    assert all("--user" not in line for line in calls)
    assert state_file.read_text().strip() == "i098-crewship"


def test_ci_docker_proxy_allows_ci_calls_and_blocks_escalation(tmp_path: Path) -> None:
    """Intent: captain choice docker-access=filter allows only CI container calls and blocks privileged/host binds."""
    spec = importlib.util.spec_from_file_location(
        "ci_docker_proxy_mod", ROOT / "blueprint/maintenance/ci-docker-proxy.py"
    )
    assert spec is not None and spec.loader is not None
    proxy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(proxy)

    allowed = ("/var/cache/runner-up/ci-shared-cache",)

    # Allowed calls
    assert proxy.check_request("GET", "/_ping", b"", allowed) is None
    assert proxy.check_request("GET", "/v1.45/containers/json", b"", allowed) is None
    ok_create = json.dumps(
        {
            "Image": "crewship-ci-runner:latest",
            "HostConfig": {
                "Binds": ["/var/cache/runner-up/ci-shared-cache/cargo:/cache/cargo:rw"],
                "PidsLimit": 8192,
            },
        }
    ).encode()
    assert proxy.check_request("POST", "/v1.45/containers/create", ok_create, allowed) is None

    # Denied escalations
    for bad_body in (
        {"HostConfig": {"Privileged": True}},
        {"HostConfig": {"NetworkMode": "host"}},
        {"HostConfig": {"PidMode": "host"}},
        {"HostConfig": {"CapAdd": ["SYS_ADMIN"]}},
        {"HostConfig": {"SecurityOpt": ["seccomp=unconfined"]}},
        {"HostConfig": {"Binds": ["/etc:/host-etc:ro"]}},
        {"HostConfig": {"Binds": ["/var/run/docker.sock:/var/run/docker.sock"]}},
        {"HostConfig": {"Binds": ["/var/cache/runner-up/ci-shared-cache/../../etc:/x"]}},
        {"HostConfig": {"Mounts": [{"Type": "bind", "Source": "/home/crew", "Target": "/x"}]}},
        {"HostConfig": {"Devices": [{"PathOnHost": "/dev/sda"}]}},
    ):
        err = proxy.check_request(
            "POST", "/v1.45/containers/create", json.dumps(bad_body).encode(), allowed
        )
        assert err is not None, f"expected denial for {bad_body}"

    # Denied non-CI endpoints
    assert proxy.check_request("POST", "/v1.45/build", b"", allowed) is not None
    assert proxy.check_request("POST", "/v1.45/containers/abc/exec", b"{}", allowed) is not None
    assert (
        proxy.check_request("POST", "/v1.45/images/create?fromImage=alpine", b"", allowed)
        is not None
    )
