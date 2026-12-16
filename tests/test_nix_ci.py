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
    """Bounded check: docker-access=filter allows only allowlisted fields, stages fork-guard, and isolates UIDs."""
    spec = importlib.util.spec_from_file_location(
        "ci_docker_proxy_mod", ROOT / "blueprint/maintenance/ci-docker-proxy.py"
    )
    assert spec is not None and spec.loader is not None
    proxy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(proxy)

    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    cargo_dir = cache_dir / "cargo-registry"
    cargo_dir.mkdir()
    escape_link = cache_dir / "etc-link"
    escape_link.symlink_to("/etc")

    state_dir = tmp_path / "state"
    (state_dir / "i098-crewship").mkdir(parents=True)
    fork_guard = state_dir / "i098-crewship/fork-guard.sh"
    fork_guard.write_text("#!/bin/sh\nexit 0\n")
    staging_dir = tmp_path / "staged"
    runner_bin = tmp_path / ".runner-up-wrapped"
    runner_bin.write_text("#!/bin/sh\n")

    allowed_paths = (str(cargo_dir),)
    ro_files = (str(runner_bin),)
    state_roots = (str(state_dir),)
    allowed_imgs = ("crewship-ci-runner:latest",)

    # Unknown peer UID must be refused.
    _, err = proxy.check_request("GET", "/_ping", b"", allowed_paths, peer_uid=None)
    assert err is not None

    _, err = proxy.check_request("GET", "/_ping", b"", allowed_paths, peer_uid=1001)
    assert err is None

    # Full Docker 29.9.3 CLI create body with default/empty unlisted fields must pass and strip defaults.
    cli_create = json.dumps(
        {
            "Image": "crewship-ci-runner:latest",
            "Volumes": {},
            "ExposedPorts": {},
            "ArgsEscaped": False,
            "NetworkDisabled": False,
            "OnBuild": None,
            "HostConfig": {
                "Binds": [
                    f"{cargo_dir}:/home/runner/.cargo/registry",
                    f"{runner_bin}:/usr/local/bin/runner-up:ro",
                    f"{fork_guard}:/tmp/fork-guard.sh:ro",
                ],
                "CgroupParent": "runnerup.slice",
                "PidsLimit": 8192,
                "Privileged": False,
                "CapAdd": None,
                "CapDrop": None,
                "SecurityOpt": None,
                "PidMode": "",
                "IpcMode": "",
                "UTSMode": "",
                "UsernsMode": "",
                "CgroupnsMode": "",
                "Devices": [],
                "DeviceCgroupRules": None,
                "Mounts": None,
                "VolumesFrom": None,
                "Links": None,
                "ExtraHosts": None,
                "PortBindings": {},
                "PublishAllPorts": False,
                "Sysctls": None,
                "MaskedPaths": None,
                "ReadonlyPaths": None,
                "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0},
                "ConsoleSize": [0, 0],
                "Isolation": "",
                "LogConfig": {"Type": "", "Config": {}},
                "ShmSize": 0,
            },
            "NetworkingConfig": {"EndpointsConfig": {}},
        }
    ).encode()
    rebuilt, err = proxy.check_request(
        "POST",
        "/v1.45/containers/create",
        cli_create,
        allowed_paths,
        allowed_ro_files=ro_files,
        state_roots=state_roots,
        staging_dir=str(staging_dir),
        allowed_images=allowed_imgs,
        required_slice="runnerup.slice",
        peer_uid=1001,
    )
    assert err is None, f"unexpected error: {err}"
    rebuilt_obj = json.loads(rebuilt)
    assert rebuilt_obj["Labels"]["crewship.ci.uid"] == "1001"
    assert "Privileged" not in rebuilt_obj["HostConfig"]
    assert "Volumes" not in rebuilt_obj
    # TOCTOU protection: fork-guard.sh bind source is rewritten to root-owned staging_dir.
    fg_bind = [
        b for b in rebuilt_obj["HostConfig"]["Binds"] if b.endswith(":/tmp/fork-guard.sh:ro")
    ][0]
    staged_src = fg_bind.split(":")[0]
    assert staged_src.startswith(str(staging_dir) + "/")
    # Swapping the original fork-guard.sh to a symlink after create does not alter the staged file.
    fork_guard.unlink()
    fork_guard.symlink_to("/etc/hosts")
    assert Path(staged_src).read_text() == "#!/bin/sh\nexit 0\n"

    # Empty allowed_images must fail closed.
    _, err = proxy.check_request(
        "POST",
        "/v1.45/containers/create",
        json.dumps({"Image": "alpine:latest"}).encode(),
        allowed_paths,
        allowed_images=(),
        peer_uid=1001,
    )
    assert err is not None

    forbidden_hc_fields = {
        "Privileged": True,
        "CapAdd": ["SYS_ADMIN"],
        "CapDrop": [],
        "SecurityOpt": ["seccomp=unconfined"],
        "PidMode": "host",
        "IpcMode": "host",
        "UTSMode": "host",
        "UsernsMode": "host",
        "CgroupnsMode": "host",
        "Devices": [{"PathOnHost": "/dev/sda"}],
        "DeviceCgroupRules": ["a *:* rwm"],
        "Mounts": [{"Type": "bind", "Source": "/etc", "Target": "/x"}],
        "VolumesFrom": ["other"],
        "Links": ["db:db"],
        "ExtraHosts": ["a:127.0.0.1"],
        "PortBindings": {"80/tcp": [{"HostPort": "80"}]},
        "PublishAllPorts": True,
        "Sysctls": {"net.ipv4.ip_forward": "1"},
        "MaskedPaths": [],
        "ReadonlyPaths": [],
        "RestartPolicy": {"Name": "always", "MaximumRetryCount": 0},
        "LogConfig": {"Type": "syslog", "Config": {}},
    }
    for key, val in forbidden_hc_fields.items():
        body = json.dumps({"Image": "crewship-ci-runner:latest", "HostConfig": {key: val}}).encode()
        _, err = proxy.check_request(
            "POST",
            "/v1.45/containers/create",
            body,
            allowed_paths,
            allowed_images=allowed_imgs,
            peer_uid=1001,
        )
        assert err is not None, f"expected denial for HostConfig.{key}"

    # NetworkingConfig joining an unowned network must be refused.
    bad_net_cfg = json.dumps(
        {
            "Image": "crewship-ci-runner:latest",
            "NetworkingConfig": {"EndpointsConfig": {"other-repo-net": {}}},
        }
    ).encode()
    _, err = proxy.check_request(
        "POST",
        "/v1.45/containers/create",
        bad_net_cfg,
        allowed_paths,
        allowed_images=allowed_imgs,
        peer_uid=1001,
        ownership=proxy.OwnershipStore(),
    )
    assert err is not None

    # Network create with host name or non-bridge driver must be refused.
    for bad_net in ({"Name": "host"}, {"Name": "x", "Driver": "macvlan"}):
        _, err = proxy.check_request(
            "POST",
            "/v1.45/networks/create",
            json.dumps(bad_net).encode(),
            allowed_paths,
            peer_uid=1001,
        )
        assert err is not None

    for raw in (
        b'{"Image":"crewship-ci-runner:latest","hostconfig":{"privileged":true}}',
        b'{"Image":"crewship-ci-runner:latest","HostConfig":{},"hostconfig":{"Privileged":true}}',
    ):
        _, err = proxy.check_request(
            "POST",
            "/v1.45/containers/create",
            raw,
            allowed_paths,
            allowed_images=allowed_imgs,
            peer_uid=1001,
        )
        assert err is not None

    for bad_binds in (
        [f"{escape_link}:/host-etc:ro"],
        [f"{cache_dir}/unlisted-subdir:/x:rw"],
        ["/var/run/docker.sock:/var/run/docker.sock"],
        [f"{runner_bin}:/usr/local/bin/runner-up:rw"],
        [f"{fork_guard}:/tmp/fork-guard.sh:ro"],  # now a symlink to /etc/hosts!
    ):
        body = json.dumps(
            {"Image": "crewship-ci-runner:latest", "HostConfig": {"Binds": bad_binds}}
        ).encode()
        _, err = proxy.check_request(
            "POST",
            "/v1.45/containers/create",
            body,
            allowed_paths,
            allowed_ro_files=ro_files,
            state_roots=state_roots,
            staging_dir=str(staging_dir),
            allowed_images=allowed_imgs,
            peer_uid=1001,
        )
        assert err is not None, f"expected denial for binds {bad_binds}"

    store = proxy.OwnershipStore()
    store.record_container("abc123456789", 1001)
    store.record_network("net123456789", 1001, "runner-up-dind-1")
    _, err = proxy.check_request(
        "POST",
        "/v1.45/containers/abc123456789/kill",
        b"",
        allowed_paths,
        peer_uid=1001,
        ownership=store,
    )
    assert err is None
    _, err = proxy.check_request(
        "POST",
        "/v1.45/containers/abc123456789/kill",
        b"",
        allowed_paths,
        peer_uid=1002,
        ownership=store,
    )
    assert err is not None
    _, err = proxy.check_request(
        "DELETE",
        "/v1.45/networks/net123456789",
        b"",
        allowed_paths,
        peer_uid=1002,
        ownership=store,
    )
    assert err is not None

    # Builder-only routes are refused for ci-* UIDs and allowed only for builder_uids.
    for m, path in (
        ("POST", "/v1.45/build"),
        ("POST", "/v1.45/containers/abc/exec"),
        ("POST", "/v1.45/images/create"),
    ):
        _, err = proxy.check_request(m, path, b"", allowed_paths, peer_uid=1001)
        assert err is not None
    _, err = proxy.check_request(
        "POST", "/v1.45/build", b"", allowed_paths, peer_uid=2001, builder_uids=frozenset({2001})
    )
    assert err is None


def test_ci_docker_proxy_streams_wait_and_attach_over_unix_sockets() -> None:
    """Intent: proxy handles keep-alive create, half-closed attach, wait streaming, label recovery, and rejects pipelining."""
    import socket
    import tempfile
    import threading

    spec = importlib.util.spec_from_file_location(
        "ci_docker_proxy_mod", ROOT / "blueprint/maintenance/ci-docker-proxy.py"
    )
    assert spec is not None and spec.loader is not None
    proxy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(proxy)

    with tempfile.TemporaryDirectory(dir="/tmp", prefix="ci-px-") as td:
        upstream_sock = str(Path(td) / "up.sock")
        proxy_sock = str(Path(td) / "px.sock")
        ready = threading.Event()
        release_wait = threading.Event()
        stop_up = threading.Event()

        def mock_upstream() -> None:
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(upstream_sock)
            srv.listen(8)
            srv.settimeout(0.2)
            ready.set()
            while not stop_up.is_set():
                try:
                    conn, _ = srv.accept()
                except TimeoutError:
                    continue
                conn.settimeout(5)
                req = conn.recv(8192)
                if b"POST /v1.45/containers/create" in req:
                    resp_body = b'{"Id":"c1-full-id-123456","Warnings":[]}'
                    # Keep connection open briefly to verify proxy reads by Content-Length, not EOF!
                    conn.sendall(
                        f"HTTP/1.1 201 Created\r\nContent-Type: application/json\r\n"
                        f"Content-Length: {len(resp_body)}\r\n\r\n".encode()
                        + resp_body
                    )
                    # Wait until proxy closes connection.
                    try:
                        conn.recv(16)
                    except OSError:
                        pass
                elif b"POST /v1.45/networks/create" in req:
                    # Simulate refused 409 Conflict — must NOT grant ownership!
                    err_body = b'{"message":"network exists"}'
                    conn.sendall(
                        f"HTTP/1.1 409 Conflict\r\nContent-Type: application/json\r\n"
                        f"Content-Length: {len(err_body)}\r\n\r\n".encode()
                        + err_body
                    )
                elif b"GET /containers/recovered-cid/json" in req:
                    info = b'{"Config":{"Labels":{"crewship.ci.uid":"1001"}}}'
                    conn.sendall(
                        f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                        f"Content-Length: {len(info)}\r\n\r\n".encode()
                        + info
                    )
                elif b"DELETE /v1.45/containers/recovered-cid" in req:
                    conn.sendall(b"HTTP/1.1 204 No Content\r\n\r\n")
                elif b"/wait" in req:
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n")
                    release_wait.wait(timeout=5)
                    conn.sendall(b'{"StatusCode":0}\n')
                elif b"/attach" in req:
                    conn.sendall(
                        b"HTTP/1.1 101 UPGRADED\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n"
                    )
                    # Read until client half-closes stdin (SHUT_WR), then send job output!
                    chunks = []
                    while True:
                        part = conn.recv(1024)
                        if not part:
                            break
                        chunks.append(part)
                    conn.sendall(b"JOB-OUT:" + b"".join(chunks))
                conn.close()
            srv.close()

        up_thread = threading.Thread(target=mock_upstream, daemon=True)
        up_thread.start()
        assert ready.wait(timeout=5)

        store = proxy.OwnershipStore()
        server = proxy.ThreadingUnixStreamServer(
            proxy_sock,
            proxy.make_handler(
                upstream_sock,
                allowed_bind_paths=(),
                allowed_images=("crewship-ci-runner:latest",),
                required_slice="runnerup.slice",
                ownership=store,
                peer_uid_override=1001,
            ),
        )
        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()
        try:
            # 1. Create container over keep-alive upstream -> 201 records ownership immediately.
            create_body = json.dumps(
                {"Image": "crewship-ci-runner:latest", "HostConfig": {"Privileged": False}}
            ).encode()
            c0 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            c0.settimeout(5)
            c0.connect(proxy_sock)
            c0.sendall(
                f"POST /v1.45/containers/create?name=job1 HTTP/1.1\r\nHost: docker\r\n"
                f"Content-Length: {len(create_body)}\r\n\r\n".encode()
                + create_body
            )
            resp0 = c0.recv(4096)
            assert b"201 Created" in resp0 and b"c1-full-id-123456" in resp0
            c0.close()
            assert store.owns_container("c1-full-id-123456", 1001)
            assert store.owns_container("job1", 1001)

            # 2. Refused 409 network create must NOT record ownership.
            net_body = json.dumps({"Name": "stolen-net"}).encode()
            cn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            cn.settimeout(5)
            cn.connect(proxy_sock)
            cn.sendall(
                f"POST /v1.45/networks/create HTTP/1.1\r\nHost: docker\r\n"
                f"Content-Length: {len(net_body)}\r\n\r\n".encode()
                + net_body
            )
            resp_n = cn.recv(4096)
            assert b"409" in resp_n
            cn.close()
            assert not store.owns_network("stolen-net", 1001)

            # 3. Pipelined second request on the same connection must be refused with 400.
            cp = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            cp.settimeout(5)
            cp.connect(proxy_sock)
            cp.sendall(
                b"GET /_ping HTTP/1.1\r\nHost: docker\r\n\r\n"
                b"POST /containers/create HTTP/1.1\r\nHost: docker\r\n\r\n"
            )
            resp_p = cp.recv(4096)
            assert b"400 Bad Request" in resp_p
            cp.close()

            # 4. /wait streams headers immediately before container finishes.
            c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            c.settimeout(5)
            c.connect(proxy_sock)
            c.sendall(b"POST /v1.45/containers/job1/wait HTTP/1.1\r\nHost: docker\r\n\r\n")
            head = c.recv(4096)
            assert b"200 OK" in head
            release_wait.set()
            body = c.recv(4096)
            assert b'"StatusCode":0' in body
            c.close()

            # 5. /attach keeps stdout open after client half-closes stdin (SHUT_WR).
            c2 = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            c2.settimeout(5)
            c2.connect(proxy_sock)
            c2.sendall(
                b"POST /v1.45/containers/job1/attach?stdin=1&stdout=1 HTTP/1.1\r\n"
                b"Host: docker\r\nUpgrade: tcp\r\nConnection: Upgrade\r\n\r\n"
            )
            up_head = c2.recv(4096)
            assert b"101 UPGRADED" in up_head
            c2.sendall(b"jit-config-token\n")
            c2.shutdown(socket.SHUT_WR)
            echoed = c2.recv(4096)
            assert echoed == b"JOB-OUT:jit-config-token\n"
            c2.close()

            # 6. Ownership recovery from Docker label after proxy restart.
            cr = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            cr.settimeout(5)
            cr.connect(proxy_sock)
            cr.sendall(b"DELETE /v1.45/containers/recovered-cid HTTP/1.1\r\nHost: docker\r\n\r\n")
            resp_r = cr.recv(4096)
            assert b"204 No Content" in resp_r
            cr.close()
        finally:
            stop_up.set()
            server.shutdown()
            server.server_close()
