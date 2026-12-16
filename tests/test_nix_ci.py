"""Tests for native Nix CI area port (runner-up, Docker, Forgejo, cf-runner, retired CI pool)."""

import importlib.util
import json
import os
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


def test_ci_docker_helper_builds_fixed_command_and_blocks_escalation(
    tmp_path: Path, monkeypatch
) -> None:
    """Example test: ci-docker-route=helper builds fixed docker commands for real runner-up/cf-runner calls and refuses chosen escalation inputs."""
    helper = _load_docker_helper()

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    runner_bin = tmp_path / ".runner-up-wrapped"
    runner_bin.write_text("#!/bin/sh\n")
    fork_guard_path = helper.write_static_fork_guard(str(tmp_path / "run/fork-guard.sh"))
    assert Path(fork_guard_path).read_text() == helper.FORK_GUARD_SCRIPT

    policy = helper.HelperPolicy(
        docker_bin="/nix/store/docker/bin/docker",
        required_slice="runnerup.slice",
        allowed_images=("crewship-ci-runner:latest", "crewship-dind:latest", "ghcr.io/i098/kvz:1"),
        dind_image="crewship-dind:latest",
        shared_cache=str(cache_dir),
        runner_up_bin=str(runner_bin),
        fork_guard_path=fork_guard_path,
        cf_builder_uids=frozenset({2001}),
    )

    # Unknown peer UID must be refused.
    _, _, err = helper.build_docker_command({"op": "info", "field": "cgroup-driver"}, None, policy)
    assert err is not None

    # Translate the exact runner-up 0.1.13 dockerArgs (with --name runner-up-<place>,
    # --label runner-up.place=<place>, the three -e settings, both /opt/runner-up/ mounts,
    # --entrypoint /bin/sh, and the -c registration script).
    place_fg = tmp_path / "state/repo-a/places/repo-a-1/fork-guard.sh"
    req = helper.translate_docker_cli(
        [
            "run",
            "--cgroup-parent",
            "runnerup.slice",
            "--pids-limit",
            "8192",
            "--rm",
            "-i",
            "--name",
            "runner-up-repo-a-1",
            "--label",
            "runner-up.place=repo-a-1",
            "--cpus",
            "4",
            "--memory",
            "8192m",
            "-e",
            "ACTIONS_RUNNER_HOOK_JOB_STARTED=/opt/runner-up/fork-guard.sh",
            "-e",
            "RUNNER_UP_CORES=4",
            "-e",
            "RUNNER_UP_MEMORY_MB=8192",
            "-v",
            f"{cache_dir}/cargo-registry:/home/runner/.cargo/registry",
            "-v",
            f"{runner_bin}:/opt/runner-up/runner-up:ro",
            "-v",
            f"{place_fg}:/opt/runner-up/fork-guard.sh:ro",
            "-e",
            "MOLD_JOBS=1",
            "--entrypoint",
            "/bin/sh",
            "crewship-ci-runner:latest",
            "-c",
            'read -r ACTIONS_RUNNER_INPUT_JITCONFIG && export ACTIONS_RUNNER_INPUT_JITCONFIG && exec "$@"',
            "runner-up",
            "/home/runner/run.sh",
        ]
    )
    argv, extra_env, err = helper.build_docker_command(req, 1001, policy)
    assert err is None, f"unexpected error: {err}"
    assert argv is not None and extra_env == {}
    assert argv[:8] == [
        "/nix/store/docker/bin/docker",
        "run",
        "--rm",
        "-i",
        "--cgroup-parent",
        "runnerup.slice",
        "--pids-limit",
        "8192",
    ]
    assert "crewship.ci.uid=1001" in argv
    assert "runner-up.place=repo-a-1" in argv
    assert f"{runner_bin.resolve()}:/opt/runner-up/runner-up:ro" in argv
    # Helper always mounts its own root-owned static fork-guard.sh, never the caller's file.
    assert f"{fork_guard_path}:/opt/runner-up/fork-guard.sh:ro" in argv

    # DinD network-rm and dind run accept 64-char hex Docker network IDs.
    net_id = "a" * 64
    dind_req = helper.translate_docker_cli(
        [
            "run",
            "--cgroup-parent",
            "runnerup.slice",
            "--pids-limit",
            "8192",
            "--runtime=sysbox-runc",
            "--network",
            net_id,
            "--rm",
            "-i",
            "--name",
            "dind-1",
            "--label",
            "runner-up.place=dind-1",
            "crewship-dind:latest",
            "/opt/runner-up/runner-up",
            "agent",
        ]
    )
    dind_argv, _, err = helper.build_docker_command(dind_req, 1001, policy)
    assert err is None and dind_argv is not None
    assert "--runtime=sysbox-runc" in dind_argv and net_id in dind_argv
    rm_net_argv, _, err = helper.build_docker_command(
        {"op": "network-rm", "name": net_id}, 1001, policy
    )
    assert err is None and rm_net_argv == ["network-rm", net_id]

    # Chosen malicious JSON requests attempting escalation must all be refused.
    for bad_req in (
        {"op": "run", "image": "crewship-ci-runner:latest", "privileged": True},
        {"op": "run", "image": "crewship-ci-runner:latest", "binds": ["/:/host"]},
        {"op": "run", "image": "alpine:latest"},
        {"op": "run", "image": "crewship-ci-runner:latest", "network": "host"},
        {
            "op": "run",
            "image": "crewship-ci-runner:latest",
            "env": ["DOCKER_HOST=unix:///var/run/docker.sock"],
        },
        {"op": "run", "image": "crewship-ci-runner:latest", "env": ["JITCONFIG=leaked-on-cli"]},
        {"op": "run", "image": "crewship-ci-runner:latest", "detached": True},
        {"op": "exec", "name": "repo-a-1"},
        {"op": "network-create", "name": "host"},
        {"op": "info", "field": "{{json .}}"},
    ):
        _, _, err = helper.build_docker_command(bad_req, 1001, policy)
        assert err is not None, f"expected denial for {bad_req}"

    # CLI translator must reject escalation flags, unknown labels, wrong mount targets, and disallowed subcommands.
    for bad_cli in (
        ["run", "--privileged", "crewship-ci-runner:latest"],
        ["run", "--cap-add=SYS_ADMIN", "crewship-ci-runner:latest"],
        ["run", "--pid=host", "crewship-ci-runner:latest"],
        ["run", "--label", "crewship.ci.uid=0", "crewship-ci-runner:latest"],
        ["run", "-v", "/etc:/host-etc:ro", "crewship-ci-runner:latest"],
        ["run", "-v", f"{place_fg}:/tmp/fork-guard.sh:ro", "crewship-ci-runner:latest"],
        ["run", "-e", "SOME_SECRET", "crewship-ci-runner:latest"],
        ["run", "-e", "JITCONFIG=leaked", "crewship-ci-runner:latest"],
        ["run", "--name=repo-a-1", "crewship-ci-runner:latest"],
        ["run", "--runtime", "sysbox-runc", "crewship-dind:latest"],
        ["exec", "c1", "sh"],
        ["build", "."],
    ):
        try:
            helper.translate_docker_cli(bad_cli)
            raise AssertionError(f"expected ValueError for {bad_cli}")
        except ValueError:
            pass

    # Exact cf-runner.py start_local invocation: --entrypoint sh and -e JITCONFIG (secret in env, NEVER in argv).
    monkeypatch.setenv("JITCONFIG", "super-secret-jit-token")
    kvz_req = helper.translate_docker_cli(
        [
            "run",
            "--rm",
            "-d",
            "--name",
            "kvz-42-1",
            "-e",
            "JITCONFIG",
            "--entrypoint",
            "sh",
            "ghcr.io/i098/kvz:1",
            "-c",
            'exec /home/runner/run.sh --jitconfig "$JITCONFIG"',
        ]
    )
    kvz_argv, kvz_env, err = helper.build_docker_command(kvz_req, 2001, policy)
    assert err is None and kvz_argv is not None
    assert "-d" in kvz_argv and "--entrypoint" in kvz_argv and "sh" in kvz_argv
    assert "JITCONFIG" in kvz_argv
    assert all("super-secret-jit-token" not in a for a in kvz_argv)
    assert kvz_env == {"JITCONFIG": "super-secret-jit-token"}


def test_ci_docker_helper_streams_stdin_stdout_and_enforces_ownership_over_unix_socket(
    tmp_path: Path, monkeypatch
) -> None:
    """Intent: runner-up-docker + helper stream stdin/stdout, keep JITCONFIG off argv, act on full IDs, and bound stalled clients."""
    import socket as sock_mod
    import struct
    import tempfile
    import threading
    import time

    helper = _load_docker_helper()

    cache_dir = tmp_path / "cache"
    for sub in ("cargo-registry", "cargo-git", "sccache", "bun", "npm", "pnpm-store"):
        (cache_dir / sub).mkdir(parents=True)
    for lk in ("cargo-lock", "cargo-lock-mutate"):
        (cache_dir / lk).touch()

    runner_bin = tmp_path / ".runner-up-wrapped"
    runner_bin.write_text("#!/bin/sh\n")
    fork_guard_path = helper.write_static_fork_guard(str(tmp_path / "run/fork-guard.sh"))
    rm_log = tmp_path / "rm.log"
    env_log = tmp_path / "env.log"
    owned_id = "1" * 64
    other_id = "2" * 64
    net_id = "3" * 64

    fake_docker = tmp_path / "fake-docker"
    fake_docker.write_text(
        f"""#!/bin/sh
case "$1" in
  run)
    printf '%s\\n' "$*" > "{env_log}.argv"
    printf '%s' "${{JITCONFIG:-}}" > "{env_log}.jit"
    case " $* " in
      *" -d "*) echo "{owned_id}"; exit 0 ;;
      *" fast-interactive "*) echo "fast-done"; exit 0 ;;
      *) cat | sed 's/^/JOB-OUT:/'; exit 0 ;;
    esac ;;
  inspect)
    name=""
    for a in "$@"; do name="$a"; done
    case "$name" in
      owned-c1|repo-a-1) printf '%s\\t%s\\n' "{owned_id}" "1001"; exit 0 ;;
      other-c2) printf '%s\\t%s\\n' "{other_id}" "1002"; exit 0 ;;
      *) echo "Error: No such container: $name" >&2; exit 1 ;;
    esac ;;
  rm)
    printf '%s\\n' "$*" >> "{rm_log}"
    echo "removed"
    exit 0 ;;
  network)
    sub="$2"
    name=""
    for a in "$@"; do name="$a"; done
    case "$sub" in
      create) echo "{net_id}"; exit 0 ;;
      inspect)
        if [ "$name" = "{net_id}" ] || [ "$name" = "runner-up-dind-test1" ]; then
          printf '%s\\t%s\\n' "{net_id}" "1001"
          exit 0
        fi
        echo "Error: No such network: $name" >&2; exit 1 ;;
      rm)
        printf 'net-rm %s\\n' "$*" >> "{rm_log}"
        echo "{net_id}"
        exit 0 ;;
    esac ;;
esac
exit 1
"""
    )
    fake_docker.chmod(0o755)

    policy = helper.HelperPolicy(
        docker_bin=str(fake_docker),
        required_slice="runnerup.slice",
        allowed_images=("crewship-ci-runner:latest", "ghcr.io/i098/kvz:1"),
        shared_cache=str(cache_dir),
        runner_up_bin=str(runner_bin),
        fork_guard_path=fork_guard_path,
        cf_builder_uids=frozenset({1001}),
    )

    with tempfile.TemporaryDirectory(dir="/tmp", prefix="ci-hlp-") as td:
        sock_path = str(Path(td) / "helper.sock")
        client_wrapper = Path(td) / "docker-client"
        client_wrapper.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{ROOT / "blueprint/maintenance/ci-docker-helper.py"}" --client --socket "{sock_path}" "$@"\n'
        )
        client_wrapper.chmod(0o755)

        server = helper.ThreadingUnixStreamServer(
            sock_path, helper.make_handler(policy, peer_uid_override=1001, req_timeout=0.5)
        )
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            # 1. Run blueprint/maintenance/runner-up-docker itself with exact runner-up 0.1.13 dockerArgs.
            place_fg = tmp_path / "state/repo-a/places/repo-a-1/fork-guard.sh"
            res = subprocess.run(
                [
                    str(ROOT / "blueprint/maintenance/runner-up-docker"),
                    "run",
                    "--rm",
                    "-i",
                    "--name",
                    "runner-up-repo-a-1",
                    "--label",
                    "runner-up.place=repo-a-1",
                    "--cpus",
                    "2",
                    "--memory",
                    "4096m",
                    "-e",
                    "ACTIONS_RUNNER_HOOK_JOB_STARTED=/opt/runner-up/fork-guard.sh",
                    "-e",
                    "RUNNER_UP_CORES=2",
                    "-e",
                    "RUNNER_UP_MEMORY_MB=4096",
                    "-v",
                    f"{runner_bin}:/opt/runner-up/runner-up:ro",
                    "-v",
                    f"{place_fg}:/opt/runner-up/fork-guard.sh:ro",
                    "--entrypoint",
                    "/bin/sh",
                    "crewship-ci-runner:latest",
                    "-c",
                    'cfg=$(cat); exec "$1" --jitconfig "$cfg"',
                    "runner-up",
                    "/home/runner/run.sh",
                ],
                input=b"jit-config-token\n",
                env={
                    **os.environ,
                    "RUNNER_UP_DOCKER": str(client_wrapper),
                    "RUNNER_UP_DOCKER_SOCK": sock_path,
                    "RUNNER_UP_SHARED_CACHE": str(cache_dir),
                    "RUNNER_UP_SLICE": "runnerup.slice",
                    "RUNNER_UP_NAME_POLL": "1",
                    "RUNNER_UP_NAME_WAIT": "1",
                    "RUNNER_UP_EARLY_DIR": str(tmp_path / "early"),
                },
                capture_output=True,
                timeout=15,
            )
            assert res.returncode == 0, f"stderr: {res.stderr.decode()}"
            assert res.stdout == b"JOB-OUT:jit-config-token\n"
            assert "runner-up.place=repo-a-1" in Path(f"{env_log}.argv").read_text()

            # 2. Call cf-runner.py's start_local directly with the helper client as `docker` on PATH.
            bin_dir = Path(td) / "bin"
            bin_dir.mkdir()
            (bin_dir / "docker").symlink_to(client_wrapper)
            monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
            cf_runner = _load_cf_runner()
            cf_runner.start_local(
                {"image": "ghcr.io/i098/kvz:1"}, "kvz-42-1", "kvz-secret-registration"
            )
            assert "kvz-secret-registration" not in Path(f"{env_log}.argv").read_text()
            assert Path(f"{env_log}.jit").read_text() == "kvz-secret-registration"

            # 3. Owned container rm passes the immutable 64-char ID from inspect, not the name.
            r_rm = subprocess.run(
                [str(client_wrapper), "rm", "-f", "owned-c1"], capture_output=True, timeout=10
            )
            assert r_rm.returncode == 0
            assert f"rm -f -- {owned_id}" in rm_log.read_text()

            # 4. Network create -> 64-char hex ID -> network rm by ID passes full ID.
            r_nc = subprocess.run(
                [
                    str(client_wrapper),
                    "network",
                    "create",
                    "--driver",
                    "bridge",
                    "--label",
                    "runner-up.dind",
                    "runner-up-dind-test1",
                ],
                capture_output=True,
                timeout=10,
            )
            assert r_nc.returncode == 0 and r_nc.stdout.decode().strip() == net_id
            r_nr = subprocess.run(
                [str(client_wrapper), "network", "rm", net_id], capture_output=True, timeout=10
            )
            assert r_nr.returncode == 0
            assert f"net-rm network rm -- {net_id}" in rm_log.read_text()

            # 5. Non-owned and missing containers are both refused because every action requires a matching owner label.
            r_other = subprocess.run(
                [str(client_wrapper), "rm", "-f", "other-c2"], capture_output=True, timeout=10
            )
            r_miss = subprocess.run(
                [str(client_wrapper), "rm", "-f", "missing-c3"], capture_output=True, timeout=10
            )
            assert r_other.returncode != 0 and b"No such container" in r_other.stderr
            assert r_miss.returncode != 0 and b"No such container" in r_miss.stderr

            # 6. Stalled client that sends no request hits req_timeout quickly.
            t0 = time.monotonic()
            s = sock_mod.socket(sock_mod.AF_UNIX, sock_mod.SOCK_STREAM)
            s.connect(sock_path)
            s.settimeout(3.0)
            data = s.recv(4096)
            s.close()
            assert data and (time.monotonic() - t0) < 2.5

            # 7. Interactive run (use_stdin=True) exits promptly once Docker closes stdout/stderr even if client keeps stdin open.
            s2 = sock_mod.socket(sock_mod.AF_UNIX, sock_mod.SOCK_STREAM)
            s2.connect(sock_path)
            s2.settimeout(3.0)
            payload = json.dumps(
                {"op": "run", "image": "crewship-ci-runner:latest", "name": "fast-interactive"}
            ).encode()
            s2.sendall(struct.pack("!I", len(payload)) + payload)
            # Do NOT call shutdown(SHUT_WR); server must still send CH_EXIT immediately after docker exits.
            got_exit = False
            while not got_exit:
                hdr = s2.recv(5)
                if len(hdr) < 5:
                    break
                ch, ln = struct.unpack("!BI", hdr)
                if ln:
                    _ = s2.recv(ln)
                if ch == helper.CH_EXIT:
                    got_exit = True
            s2.close()
            assert got_exit, "expected CH_EXIT even with client write side still open"

            # 8. Concurrency limit is per peer UID: UID 1001 at its limit cannot block UID 1002.
            cap_sock = str(Path(td) / "cap.sock")
            current_uid = [1001]
            cap_server = helper.ThreadingUnixStreamServer(
                cap_sock,
                helper.make_handler(
                    policy,
                    peer_uid_override=lambda: current_uid[0],
                    req_timeout=5.0,
                    max_concurrent=1,
                ),
            )
            cap_thread = threading.Thread(target=cap_server.serve_forever, daemon=True)
            cap_thread.start()
            try:
                # Hold UID 1001's single slot open without sending a request yet.
                holder = sock_mod.socket(sock_mod.AF_UNIX, sock_mod.SOCK_STREAM)
                holder.connect(cap_sock)
                time.sleep(0.1)

                # A second connection from UID 1001 must be rejected immediately.
                r_dup = subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "blueprint/maintenance/ci-docker-helper.py"),
                        "--client",
                        "--socket",
                        cap_sock,
                        "info",
                        "--format",
                        "{{.CgroupDriver}}",
                    ],
                    capture_output=True,
                    timeout=5,
                )
                assert r_dup.returncode == 125 and b"too many concurrent requests" in r_dup.stderr

                # Meanwhile UID 1002 is unaffected and succeeds.
                current_uid[0] = 1002
                r_other_uid = subprocess.run(
                    [
                        sys.executable,
                        str(ROOT / "blueprint/maintenance/ci-docker-helper.py"),
                        "--client",
                        "--socket",
                        cap_sock,
                        "run",
                        "--rm",
                        "-i",
                        "--name",
                        "fast-interactive",
                        "crewship-ci-runner:latest",
                    ],
                    input=b"",
                    capture_output=True,
                    timeout=5,
                )
                assert r_other_uid.returncode == 0 and b"fast-done" in r_other_uid.stdout
                holder.close()
            finally:
                cap_server.shutdown()
                cap_server.server_close()
        finally:
            server.shutdown()
            server.server_close()


def test_cf_runner_nix_deploy_helper_build_and_push_and_read_only_source(
    tmp_path: Path, monkeypatch
) -> None:
    """Intent: cf-runner deploy works from a read-only Nix store source via build-and-push helper (password on stdin) and CREDENTIALS_DIRECTORY."""
    import tempfile
    import threading

    helper = _load_docker_helper()
    cf = _load_cf_runner()

    # 1. poll() skips Worker jobs without recording a state entry so in_flight() stays 0 before first deploy.
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    cfg = {
        "state_dir": str(state_dir),
        "repos": [{"repo": "o/a", "label": "cf-a"}],
        "max_instances": 2,
        "poll_seconds": 60,
        "retry_after_seconds": 900,
        "max_tries": 3,
    }
    monkeypatch.setattr(cf, "all_jobs", lambda c: [{"id": 1, "repo": "o/a", "status": "queued"}])
    monkeypatch.setattr(cf, "repo_jobs", lambda r, lbl: [{"id": 1, "repo": r, "status": "queued"}])
    new_state = cf.poll(cfg, {}, now=1000)
    assert new_state == {}
    assert cf.in_flight(cfg, new_state) == 0

    # 1b. kvz_kubectl passes UserKnownHostsFile when ssh_known_hosts is configured.
    seen_ssh: list[list[str]] = []

    def fake_ssh(cmd, **kwargs):
        seen_ssh.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(cf.subprocess, "run", fake_ssh)
    out = cf.kvz_kubectl(
        {
            "ssh": "kvz-host",
            "ssh_key": "/run/credentials/cf-runner-dispatch.service/kvz-ssh-key",
            "ssh_known_hosts": "/etc/crewship/cf-runner/known_hosts",
        },
        "get",
        "nodes",
    )
    assert out == "ok" and seen_ssh
    assert (
        "-o" in seen_ssh[0]
        and "UserKnownHostsFile=/etc/crewship/cf-runner/known_hosts" in seen_ssh[0]
    )
    monkeypatch.undo()

    # 2. cf-build runs BEFORE registry credentials are minted, and cf-push sends password on stdin only (svc-cf-runner only).
    cf_src = tmp_path / "ro-src"
    cf_src.mkdir()
    (cf_src / "Dockerfile").write_text("FROM scratch\n")
    pw_log = tmp_path / "login-pw.txt"
    argv_log = tmp_path / "docker-argv.log"
    events_log = tmp_path / "events.log"
    fake_docker = tmp_path / "fake-docker"
    fake_docker.write_text(
        f"""#!/bin/sh
printf '%s\\n' "$*" >> "{argv_log}"
printf 'docker-%s\\n' "$1" >> "{events_log}"
case "$1" in
  build) echo "built"; exit 0 ;;
  login) cat > "{pw_log}"; exit 0 ;;
  push) echo "pushed"; exit 0 ;;
  logout) exit 0 ;;
esac
exit 1
"""
    )
    fake_docker.chmod(0o755)
    policy = helper.HelperPolicy(
        docker_bin=str(fake_docker),
        cf_builder_uids=frozenset({2001}),
        cf_source_dir=str(cf_src),
    )

    with tempfile.TemporaryDirectory(dir="/tmp", prefix="ci-bp-") as td:
        sock_path = str(Path(td) / "helper.sock")
        uid_box = [2001]
        server = helper.ThreadingUnixStreamServer(
            sock_path, helper.make_handler(policy, peer_uid_override=lambda: uid_box[0])
        )
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            bp_wrapper = Path(td) / "cf-build-and-push"
            bp_wrapper.write_text(
                f"""#!/bin/sh
case "${{1-}}" in
  build) shift; exec "{sys.executable}" "{ROOT / "blueprint/maintenance/ci-docker-helper.py"}" --cf-build --socket "{sock_path}" "$@" ;;
  push) shift; exec "{sys.executable}" "{ROOT / "blueprint/maintenance/ci-docker-helper.py"}" --cf-push --socket "{sock_path}" "$@" ;;
  *) exit 2 ;;
esac
"""
            )
            bp_wrapper.chmod(0o755)

            # Call cf-runner.py push_image() directly with CF_RUNNER_DOCKER_HELPER set.
            monkeypatch.setenv("CF_RUNNER_DOCKER_HELPER", str(bp_wrapper))

            def fake_api(path, env, payload=None):
                if path.endswith("/containers/me"):
                    return {"external_account_id": "acct123"}
                with open(events_log, "a") as fh:
                    fh.write("mint-credentials\n")
                return {"username": "reguser", "password": "secret-reg-password"}

            monkeypatch.setattr(cf, "account_api", fake_api)
            ref = cf.push_image(
                str(cf_src), "deadbeef1234", {"CLOUDFLARE_ACCOUNT_ID": "acct"}, dict(os.environ)
            )
            assert ref == "registry.cloudflare.com/acct123/crewship-cf-runner-runner:deadbeef1234"
            assert pw_log.read_text().strip() == "secret-reg-password"
            assert "secret-reg-password" not in argv_log.read_text()
            events = events_log.read_text().splitlines()
            assert (
                events.index("docker-build")
                < events.index("mint-credentials")
                < events.index("docker-login")
                < events.index("docker-push")
            )

            # Non-builder UID must be refused for both build and push.
            uid_box[0] = 1001
            r_bad_b = subprocess.run(
                [str(bp_wrapper), "build", "--namespace", "acct123", "--tag", "deadbeef1234"],
                capture_output=True,
                timeout=10,
            )
            assert r_bad_b.returncode == 125 and b"only allowed for svc-cf-runner" in r_bad_b.stderr
            r_bad_p = subprocess.run(
                [
                    str(bp_wrapper),
                    "push",
                    "--namespace",
                    "acct123",
                    "--tag",
                    "deadbeef1234",
                    "--username",
                    "reguser",
                ],
                input=b"secret-reg-password",
                capture_output=True,
                timeout=10,
            )
            assert r_bad_p.returncode == 125 and b"only allowed for svc-cf-runner" in r_bad_p.stderr
        finally:
            server.shutdown()
            server.server_close()

    # 3. read_dispatch_token prefers CREDENTIALS_DIRECTORY/dispatch-token over state_dir/dispatch-token.
    cred_dir = tmp_path / "creds"
    cred_dir.mkdir()
    (cred_dir / "dispatch-token").write_text("from-cred\n")
    (state_dir / "dispatch-token").write_text("from-state\n")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(cred_dir))
    assert cf.read_dispatch_token(state_dir) == "from-cred"
