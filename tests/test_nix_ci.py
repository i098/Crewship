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


def _load_docker_helper():
    spec = importlib.util.spec_from_file_location(
        "ci_docker_helper_mod", ROOT / "blueprint/maintenance/ci-docker-helper.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_ci_docker_helper_builds_fixed_command_and_blocks_escalation(tmp_path: Path) -> None:
    """Bounded check: ci-docker-route=helper builds only fixed docker commands and blocks all root escalations."""
    helper = _load_docker_helper()

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    state_a = tmp_path / "state/repo-a"
    state_b = tmp_path / "state/repo-b"
    state_a.mkdir(parents=True)
    state_b.mkdir(parents=True)
    fg_a = state_a / "fork-guard.sh"
    fg_a.write_text("#!/bin/sh\nexit 0\n")
    fg_b = state_b / "fork-guard.sh"
    fg_b.write_text("#!/bin/sh\necho b\n")
    staging_dir = tmp_path / "staged"
    runner_bin = tmp_path / ".runner-up-wrapped"
    runner_bin.write_text("#!/bin/sh\n")

    policy = helper.HelperPolicy(
        docker_bin="/nix/store/docker/bin/docker",
        required_slice="runnerup.slice",
        allowed_images=("crewship-ci-runner:latest", "crewship-dind:latest", "ghcr.io/i098/kvz:1"),
        dind_image="crewship-dind:latest",
        shared_cache=str(cache_dir),
        runner_up_bin=str(runner_bin),
        staging_dir=str(staging_dir),
        user_state_dirs={1001: [str(state_a)], 1002: [str(state_b)]},
        cf_builder_uids=frozenset({2001}),
    )

    # Unknown peer UID must be refused.
    _, err = helper.build_docker_command({"op": "info", "field": "cgroup-driver"}, None, policy)
    assert err is not None

    # Translate a real runner-up + runner-up-docker CLI invocation and verify fixed argv.
    req = helper.translate_docker_cli(
        [
            "run",
            "--cgroup-parent", "runnerup.slice",
            "--pids-limit", "8192",
            "--rm", "-i",
            "--name", "repo-a-1",
            "--cpus", "4",
            "--memory", "8192m",
            "-v", f"{cache_dir}/cargo-registry:/home/runner/.cargo/registry",
            "-v", f"{runner_bin}:/usr/local/bin/runner-up:ro",
            "-v", f"{fg_a}:/tmp/fork-guard.sh:ro",
            "-e", "MOLD_JOBS=1",
            "crewship-ci-runner:latest",
            "/usr/local/bin/runner-up", "agent",
        ]
    )
    argv, err = helper.build_docker_command(req, 1001, policy)
    assert err is None, f"unexpected error: {err}"
    assert argv is not None
    assert argv[:8] == [
        "/nix/store/docker/bin/docker",
        "run", "--rm", "-i",
        "--cgroup-parent", "runnerup.slice",
        "--pids-limit", "8192",
    ]
    assert "crewship.ci.uid=1001" in argv
    assert f"{runner_bin.resolve()}:/usr/local/bin/runner-up:ro" in argv
    fg_bind = [a for a in argv if a.endswith(":/tmp/fork-guard.sh:ro")][0]
    staged_src = fg_bind.split(":")[0]
    assert staged_src.startswith(str(staging_dir) + "/")
    # Swapping fork-guard.sh to a symlink after create does not alter the staged root-owned file.
    fg_a.unlink()
    fg_a.symlink_to("/etc/hosts")
    assert Path(staged_src).read_text() == "#!/bin/sh\nexit 0\n"
    # Subsequent create with symlink fork-guard.sh must be refused by O_NOFOLLOW.
    _, err = helper.build_docker_command(req, 1001, policy)
    assert err is not None

    # Cross-repo fork-guard.sh must be refused.
    bad_fg = {**req, "fork_guard_repo": "repo-b"}
    _, err = helper.build_docker_command(bad_fg, 1001, policy)
    assert err is not None

    # Direct malicious JSON requests attempting escalation must all be refused.
    for bad_req in (
        {"op": "run", "image": "crewship-ci-runner:latest", "privileged": True},
        {"op": "run", "image": "crewship-ci-runner:latest", "binds": ["/:/host"]},
        {"op": "run", "image": "alpine:latest"},
        {"op": "run", "image": "crewship-ci-runner:latest", "network": "host"},
        {"op": "run", "image": "crewship-ci-runner:latest", "env": ["DOCKER_HOST=unix:///var/run/docker.sock"]},
        {"op": "run", "image": "crewship-ci-runner:latest", "detached": True},
        {"op": "exec", "name": "repo-a-1"},
        {"op": "network-create", "name": "host"},
        {"op": "info", "field": "{{json .}}"},
    ):
        _, err = helper.build_docker_command(bad_req, 1001, policy)
        assert err is not None, f"expected denial for {bad_req}"

    # CLI translator must reject escalation flags and disallowed subcommands.
    for bad_cli in (
        ["run", "--privileged", "crewship-ci-runner:latest"],
        ["run", "--cap-add=SYS_ADMIN", "crewship-ci-runner:latest"],
        ["run", "--pid=host", "crewship-ci-runner:latest"],
        ["run", "-v", "/etc:/host-etc:ro", "crewship-ci-runner:latest"],
        ["exec", "c1", "sh"],
        ["build", "."],
    ):
        try:
            helper.translate_docker_cli(bad_cli)
            raise AssertionError(f"expected ValueError for {bad_cli}")
        except ValueError:
            pass

    # Detached kvz container allowed for svc-cf-runner UID (2001).
    kvz_req = helper.translate_docker_cli(
        ["run", "--rm", "-d", "--name", "kvz-42-1", "-e", "JITCONFIG=abc", "--entrypoint", "/bin/sh", "ghcr.io/i098/kvz:1", "-c", "true"]
    )
    kvz_argv, err = helper.build_docker_command(kvz_req, 2001, policy)
    assert err is None and kvz_argv is not None and "-d" in kvz_argv


def test_ci_docker_helper_streams_stdin_stdout_and_enforces_ownership_over_unix_socket(
    tmp_path: Path,
) -> None:
    """Intent: helper streams stdin/stdout with half-close and enforces crewship.ci.uid ownership on inspect/rm."""
    import tempfile
    import threading

    helper = _load_docker_helper()

    fake_docker = tmp_path / "fake-docker"
    fake_docker.write_text(
        """#!/bin/sh
case "$1" in
  run)
    cat | sed 's/^/JOB-OUT:/'
    exit 0 ;;
  inspect)
    name=""
    for a in "$@"; do name="$a"; done
    case "$name" in
      owned-c1) echo "1001"; exit 0 ;;
      other-c2) echo "1002"; exit 0 ;;
      *) echo "Error: No such container: $name" >&2; exit 1 ;;
    esac ;;
  rm)
    echo "removed"
    exit 0 ;;
esac
exit 1
"""
    )
    fake_docker.chmod(0o755)

    policy = helper.HelperPolicy(
        docker_bin=str(fake_docker),
        required_slice="runnerup.slice",
        allowed_images=("crewship-ci-runner:latest",),
    )

    with tempfile.TemporaryDirectory(dir="/tmp", prefix="ci-hlp-") as td:
        sock_path = str(Path(td) / "helper.sock")
        server = helper.ThreadingUnixStreamServer(
            sock_path, helper.make_handler(policy, peer_uid_override=1001)
        )
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            # 1. Interactive run streams stdin (with EOF) and returns stdout + exit 0.
            res = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "blueprint/maintenance/ci-docker-helper.py"),
                    "--client", "--socket", sock_path,
                    "run", "--rm", "-i", "--name", "owned-c1", "crewship-ci-runner:latest",
                ],
                input=b"jit-config-token\n",
                capture_output=True,
                timeout=10,
            )
            assert res.returncode == 0
            assert res.stdout == b"JOB-OUT:jit-config-token\n"

            # 2. Owned container inspect and rm succeed.
            for args in (["inspect", "--type", "container", "owned-c1"], ["rm", "-f", "owned-c1"]):
                r = subprocess.run(
                    [sys.executable, str(ROOT / "blueprint/maintenance/ci-docker-helper.py"), "--client", "--socket", sock_path, *args],
                    capture_output=True,
                    timeout=10,
                )
                assert r.returncode == 0

            # 3. Another UID's container is refused.
            r_other = subprocess.run(
                [sys.executable, str(ROOT / "blueprint/maintenance/ci-docker-helper.py"), "--client", "--socket", sock_path, "rm", "-f", "other-c2"],
                capture_output=True,
                timeout=10,
            )
            assert r_other.returncode != 0
            assert b"not owned" in r_other.stderr

            # 4. Missing container preserves Docker's 'No such container' error.
            r_miss = subprocess.run(
                [sys.executable, str(ROOT / "blueprint/maintenance/ci-docker-helper.py"), "--client", "--socket", sock_path, "rm", "-f", "missing-c3"],
                capture_output=True,
                timeout=10,
            )
            assert r_miss.returncode != 0
            assert b"No such container" in r_miss.stderr
        finally:
            server.shutdown()
            server.server_close()
