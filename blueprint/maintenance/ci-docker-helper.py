#!/usr/bin/env python3
"""Small root-owned Docker helper for CI runners.

No CI account ever talks to /var/run/docker.sock or sends raw Docker API requests.
Instead, CI units invoke this script in --client mode over a Unix domain socket
(/run/crewship-ci-docker/helper.sock, group ci-docker, mode 0660). The root daemon:
- Identifies the caller via kernel SO_PEERCRED (refuses unknown UIDs).
- Accepts only a small, strictly validated JSON request (<= 64 KiB, with a read timeout
  and per-UID concurrency cap) for one of 9 fixed operations: run, inspect-container,
  rm-container, image-inspect, info, network-create, network-rm, plus cf-build and cf-push
  exclusively for the configured svc-cf-runner builder UID.
- Constructs a fixed `docker` argv itself: CI callers cannot pass --privileged,
  --cap-add, --security-opt, host namespaces, devices, or arbitrary host bind paths.
- Supplies all host bind paths from its own startup arguments (fixed root-owned shared
  cache dirs/locks, pinned runner-up binary at /opt/runner-up/runner-up, and a root-owned
  static fork-guard.sh at /opt/runner-up/fork-guard.sh).
- Keeps JITCONFIG off root's docker command line by passing only `-e JITCONFIG` and
  supplying the value exclusively in the child process environment.
- Verifies container/network ownership from Docker's crewship.ci.uid label and acts on
  Docker's immutable 64-char ID on every follow-up call.
"""

import argparse
import grp
import json
import os
import posixpath
import pwd
import re
import select
import signal
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading

MAX_REQ_BYTES = 64 * 1024
MAX_PASSWORD_BYTES = 16 * 1024
REQ_READ_TIMEOUT = 10.0
MAX_CONCURRENT_REQUESTS = 64
NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")
NET_RE = re.compile(r"^runner-up-dind-[a-zA-Z0-9-]{1,64}$")
DOCKER_ID_RE = re.compile(r"^[0-9a-f]{64}$")
TAG_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
NS_RE = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MEM_RE = re.compile(r"^[1-9][0-9]*[kmgKMG]?$")
CONTAINER_PATH_RE = re.compile(r"^/[a-zA-Z0-9_./-]{1,255}$")
FORBIDDEN_ENV_KEYS = frozenset({"DOCKER_HOST", "LD_PRELOAD", "LD_LIBRARY_PATH", "JITCONFIG"})

RUNNER_UP_CONTAINER_BIN = "/opt/runner-up/runner-up"
FORK_GUARD_CONTAINER_PATH = "/opt/runner-up/fork-guard.sh"
FORK_GUARD_SCRIPT = "#!/bin/bash\nexec '/opt/runner-up/runner-up' fork-guard\n"

CACHE_MOUNTS = (
    ("cargo-registry", "/home/runner/.cargo/registry"),
    ("cargo-git", "/home/runner/.cargo/git"),
    ("cargo-lock", "/home/runner/.cargo/.package-cache"),
    ("cargo-lock-mutate", "/home/runner/.cargo/.package-cache-mutate"),
    ("bun", "/home/runner/.cache/bun"),
    ("npm", "/home/runner/.cache/npm"),
    ("pnpm-store", "/home/runner/.cache/pnpm-store"),
    ("sccache", "/sccache"),
)

# Framing on response stream: 1-byte type (0=exit, 1=stdout, 2=stderr) + 4-byte uint32 len + payload.
CH_EXIT, CH_OUT, CH_ERR = 0, 1, 2


def _send_frame(conn: socket.socket, ch: int, data: bytes) -> None:
    conn.sendall(struct.pack("!BI", ch, len(data)) + data)


def _recv_exact(conn: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            raise EOFError("unexpected EOF")
        buf.extend(chunk)
    return bytes(buf)


def get_peer_uid(conn: socket.socket) -> int | None:
    so_peercred = getattr(socket, "SO_PEERCRED", None)
    if so_peercred is None:
        return None
    try:
        creds = conn.getsockopt(socket.SOL_SOCKET, so_peercred, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", creds)
        return uid
    except OSError:
        return None


def _valid_container_path(p: object) -> str | None:
    if not isinstance(p, str) or not CONTAINER_PATH_RE.match(p) or ".." in p.split("/"):
        return None
    return p


def _valid_network_ref(net: object) -> bool:
    return isinstance(net, str) and bool(NET_RE.match(net) or DOCKER_ID_RE.match(net))


def write_static_fork_guard(path: str) -> str:
    """Write the fixed root-owned fork-guard.sh script atomically with mode 0755."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, mode=0o755, exist_ok=True)
    tmp_path = f"{path}.tmp.{os.getpid()}"
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o755)
    try:
        os.write(fd, FORK_GUARD_SCRIPT.encode("utf-8"))
        os.fchmod(fd, 0o755)
    finally:
        os.close(fd)
    os.replace(tmp_path, path)
    return path


class HelperPolicy:
    """Immutable root-owned configuration governing what each peer UID may run."""

    def __init__(
        self,
        docker_bin: str = "docker",
        required_slice: str = "runnerup.slice",
        allowed_images: tuple[str, ...] = (),
        dind_image: str = "",
        shared_cache: str = "",
        cache_max_gb: int = 20,
        runner_up_bin: str = "",
        fork_guard_path: str = "",
        cf_builder_uids: frozenset[int] = frozenset(),
        cf_source_dir: str = "",
    ) -> None:
        self.docker_bin = docker_bin
        self.required_slice = required_slice
        self.allowed_images = frozenset(i for i in allowed_images if i)
        self.dind_image = dind_image
        self.shared_cache = shared_cache
        self.cache_max_gb = cache_max_gb
        self.runner_up_bin = os.path.realpath(runner_up_bin) if runner_up_bin else ""
        self.fork_guard_path = fork_guard_path
        self.cf_builder_uids = cf_builder_uids
        self.cf_source_dir = cf_source_dir


def _check_docker_owner(
    policy: HelperPolicy, kind: str, obj_name: str, peer_uid: int
) -> tuple[bool, int, bytes, str]:
    """Verify container/network ownership via Docker's crewship.ci.uid label.

    Returns (allowed, exit_code, stderr_bytes, full_docker_id). Every follow-up action
    uses the verified 64-char Docker ID and requires a matching owner label.
    """
    if kind == "container":
        cmd = [
            policy.docker_bin,
            "inspect",
            "--type",
            "container",
            "--format",
            '{{.Id}}\t{{index .Config.Labels "crewship.ci.uid"}}',
            "--",
            obj_name,
        ]
    else:
        cmd = [
            policy.docker_bin,
            "network",
            "inspect",
            "--format",
            '{{.Id}}\t{{index .Labels "crewship.ci.uid"}}',
            "--",
            obj_name,
        ]
    res = subprocess.run(cmd, capture_output=True, timeout=30)
    if res.returncode != 0:
        return False, res.returncode, res.stderr, ""
    line = res.stdout.decode("utf-8", errors="replace").strip()
    full_id, sep, owner = line.partition("\t")
    if not sep or not DOCKER_ID_RE.match(full_id):
        return False, 1, f"Error: No such {kind}: {obj_name}\n".encode(), ""
    if peer_uid != 0 and owner != str(peer_uid):
        return False, 1, f"Error: No such {kind}: {obj_name}\n".encode(), ""
    return True, 0, b"", full_id


def build_docker_command(
    req: dict, peer_uid: int | None, policy: HelperPolicy
) -> tuple[list[str] | None, dict[str, str], str | None]:
    """Validate a structured helper request and return (fixed_docker_argv, extra_env, error_or_None)."""
    if peer_uid is None:
        return None, {}, "cannot determine peer UID on Unix socket"
    if not isinstance(req, dict):
        return None, {}, "request must be a JSON object"
    op = req.get("op")

    if op == "info":
        field = req.get("field")
        if field == "sysbox-runc-path":
            return (
                [
                    policy.docker_bin,
                    "info",
                    "--format",
                    '{{with index .Runtimes "sysbox-runc"}}{{.Path}}{{end}}',
                ],
                {},
                None,
            )
        if field == "cgroup-driver":
            return [policy.docker_bin, "info", "--format", "{{.CgroupDriver}}"], {}, None
        return None, {}, f"unsupported info field: {field}"

    if op == "image-inspect":
        image = req.get("image")
        if not isinstance(image, str) or image not in policy.allowed_images:
            return None, {}, f"image not allowlisted for CI: {image}"
        return [policy.docker_bin, "image", "inspect", "--", image], {}, None

    if op == "network-create":
        name = req.get("name")
        if not isinstance(name, str) or not NET_RE.match(name):
            return None, {}, f"network name not allowed for CI: {name}"
        return (
            [
                policy.docker_bin,
                "network",
                "create",
                "--driver",
                "bridge",
                "--label",
                "runner-up.dind",
                "--label",
                f"crewship.ci.uid={peer_uid}",
                "--",
                name,
            ],
            {},
            None,
        )

    if op in ("inspect-container", "rm-container", "network-rm"):
        name = req.get("name")
        valid = (
            _valid_network_ref(name)
            if op == "network-rm"
            else (isinstance(name, str) and bool(NAME_RE.match(name)))
        )
        if not valid:
            return None, {}, f"invalid object name: {name}"
        return [op, str(name)], {}, None  # sentinel handled with ownership check in execute_request

    if op != "run":
        return None, {}, f"unsupported helper operation: {op}"

    # Strictly validate `run` fields; never accept arbitrary docker flags or host bind paths.
    allowed_keys = {
        "op",
        "name",
        "place",
        "image",
        "cpus",
        "memory",
        "dind",
        "network",
        "detached",
        "use_cache",
        "mount_runner_up",
        "mount_fork_guard",
        "env",
        "jitconfig",
        "entrypoint",
        "cmd",
    }
    extra = set(req.keys()) - allowed_keys
    if extra:
        return None, {}, f"forbidden run fields: {', '.join(sorted(extra))}"

    image = req.get("image")
    if (
        not isinstance(image, str)
        or not policy.allowed_images
        or image not in policy.allowed_images
    ):
        return None, {}, f"container image not allowlisted for CI: {image}"

    name = req.get("name")
    if name is not None and (not isinstance(name, str) or not NAME_RE.match(name)):
        return None, {}, f"invalid container name: {name}"

    place = req.get("place")
    if place is not None and (not isinstance(place, str) or not NAME_RE.match(place)):
        return None, {}, f"invalid runner-up.place label: {place}"

    detached = bool(req.get("detached", False))
    if detached and peer_uid not in policy.cf_builder_uids and peer_uid != 0:
        return None, {}, "detached containers are only allowed for cf-runner"

    dind = bool(req.get("dind", False))
    if dind and policy.dind_image and image != policy.dind_image:
        return None, {}, f"dind mode requires image {policy.dind_image}"

    argv = [
        policy.docker_bin,
        "run",
        "--rm",
        "-d" if detached else "-i",
        "--cgroup-parent",
        policy.required_slice,
        "--pids-limit",
        "8192",
        "--label",
        f"crewship.ci.uid={peer_uid}",
    ]
    if place:
        argv += ["--label", f"runner-up.place={place}"]
    if name:
        argv += ["--name", name]

    cpus = req.get("cpus")
    if cpus is not None:
        try:
            cval = float(cpus)
            if not (0 < cval <= 256):
                raise ValueError
        except (TypeError, ValueError):
            return None, {}, f"invalid cpus value: {cpus}"
        argv += ["--cpus", str(cpus)]

    memory = req.get("memory")
    if memory is not None:
        if not isinstance(memory, str) or not MEM_RE.match(memory):
            return None, {}, f"invalid memory value: {memory}"
        argv += ["--memory", memory]

    if dind:
        argv += ["--runtime=sysbox-runc"]
        net = req.get("network")
        if not _valid_network_ref(net):
            return None, {}, f"dind run requires an owned runner-up-dind network, got: {net}"
        argv += ["--network", str(net)]
    elif req.get("network") is not None:
        return None, {}, "custom --network is only allowed in dind mode"

    if req.get("use_cache") and not dind and policy.shared_cache:
        for sub, target in CACHE_MOUNTS:
            host_path = posixpath.join(posixpath.normpath(policy.shared_cache), sub)
            argv += ["-v", f"{host_path}:{target}"]
        argv += [
            "-e",
            "RUSTC_WRAPPER=sccache",
            "-e",
            "SCCACHE_DIR=/sccache",
            "-e",
            f"SCCACHE_CACHE_SIZE={policy.cache_max_gb}G",
            "-e",
            "CARGO_INCREMENTAL=0",
            "-e",
            "BUN_INSTALL_CACHE_DIR=/home/runner/.cache/bun",
            "-e",
            "npm_config_cache=/home/runner/.cache/npm",
            "-e",
            "npm_config_store_dir=/home/runner/.cache/pnpm-store",
        ]

    if req.get("mount_runner_up"):
        if not policy.runner_up_bin:
            return None, {}, "runner-up binary mount is not configured"
        argv += ["-v", f"{policy.runner_up_bin}:{RUNNER_UP_CONTAINER_BIN}:ro"]

    if req.get("mount_fork_guard"):
        if not policy.fork_guard_path:
            return None, {}, "fork-guard.sh mount is not configured"
        argv += ["-v", f"{policy.fork_guard_path}:{FORK_GUARD_CONTAINER_PATH}:ro"]

    env_list = req.get("env") or []
    if not isinstance(env_list, list) or len(env_list) > 64:
        return None, {}, "env must be a list of at most 64 KEY=VAL entries"
    for item in env_list:
        if not isinstance(item, str) or "=" not in item:
            return None, {}, "env entry must be KEY=VAL"
        k, _ = item.split("=", 1)
        if not ENV_KEY_RE.match(k) or k in FORBIDDEN_ENV_KEYS:
            return None, {}, f"forbidden env key: {k}"
        argv += ["-e", item]

    extra_env: dict[str, str] = {}
    if "jitconfig" in req and req["jitconfig"] is not None:
        jit = req["jitconfig"]
        if not isinstance(jit, str):
            return None, {}, "jitconfig must be a string"
        # Pass only the variable name on argv; keep the registration secret in child env.
        argv += ["-e", "JITCONFIG"]
        extra_env["JITCONFIG"] = jit

    ep = req.get("entrypoint")
    if ep is not None:
        if ep != "sh" and not _valid_container_path(ep):
            return None, {}, f"invalid entrypoint: {ep}"
        argv += ["--entrypoint", ep]

    cmd = req.get("cmd") or []
    if not isinstance(cmd, list) or not all(isinstance(a, str) for a in cmd):
        return None, {}, "cmd must be a list of strings"

    argv.append(image)
    argv.extend(cmd)
    return argv, extra_env, None


def _run_streaming(
    conn: socket.socket,
    argv: list[str],
    use_stdin: bool,
    extra_env: dict[str, str] | None = None,
) -> int:
    """Run docker command, streaming stdin from conn and stdout/stderr back as framed packets."""
    child_env = {**os.environ, **extra_env} if extra_env else None
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE if use_stdin else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=child_env,
    )
    assert proc.stdout is not None and proc.stderr is not None
    os.set_blocking(proc.stdout.fileno(), False)
    os.set_blocking(proc.stderr.fileno(), False)

    read_fds: list[object] = [proc.stdout, proc.stderr]
    if use_stdin:
        read_fds.append(conn)
    client_gone = False
    try:
        # Exit as soon as both Docker outputs close; a caller holding stdin open cannot hold the thread.
        while (proc.stdout in read_fds) or (proc.stderr in read_fds):
            rlist, _, _ = select.select(read_fds, [], [], 1.0)
            for src in rlist:
                if src is conn:
                    data = conn.recv(65536)
                    if not data:
                        if proc.stdin:
                            try:
                                proc.stdin.close()
                            except OSError:
                                pass
                        read_fds.remove(conn)
                    elif proc.stdin:
                        try:
                            proc.stdin.write(data)
                            proc.stdin.flush()
                        except BrokenPipeError:
                            read_fds.remove(conn)
                else:
                    ch = CH_OUT if src is proc.stdout else CH_ERR
                    data = os.read(src.fileno(), 65536)
                    if not data:
                        read_fds.remove(src)
                    else:
                        try:
                            _send_frame(conn, ch, data)
                        except OSError:
                            client_gone = True
                            break
            if client_gone:
                proc.terminate()
                break
        rc = proc.wait()
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    if not client_gone:
        try:
            _send_frame(conn, CH_EXIT, struct.pack("!i", rc))
        except OSError:
            pass
    return rc


def _handle_cf_build(conn: socket.socket, req: dict, peer_uid: int, policy: HelperPolicy) -> None:
    """Build the Cloudflare runner image exclusively for svc-cf-runner (before registry login)."""
    if peer_uid not in policy.cf_builder_uids and peer_uid != 0:
        _send_frame(conn, CH_ERR, b"ci-docker-helper: cf-build is only allowed for svc-cf-runner\n")
        _send_frame(conn, CH_EXIT, struct.pack("!i", 125))
        return
    tag, ns = req.get("tag"), req.get("namespace")
    if not (isinstance(tag, str) and TAG_RE.match(tag) and isinstance(ns, str) and NS_RE.match(ns)):
        _send_frame(conn, CH_ERR, b"ci-docker-helper: invalid tag or namespace\n")
        _send_frame(conn, CH_EXIT, struct.pack("!i", 125))
        return
    if not policy.cf_source_dir:
        _send_frame(conn, CH_ERR, b"ci-docker-helper: missing cf-runner source dir\n")
        _send_frame(conn, CH_EXIT, struct.pack("!i", 125))
        return
    image = f"registry.cloudflare.com/{ns}/crewship-cf-runner-runner:{tag}"
    _run_streaming(
        conn,
        [
            policy.docker_bin,
            "build",
            "--load",
            "--platform",
            "linux/amd64",
            "--provenance=false",
            "-t",
            image,
            policy.cf_source_dir,
        ],
        use_stdin=False,
    )


def _handle_cf_push(
    conn: socket.socket, req: dict, peer_uid: int, policy: HelperPolicy, req_timeout: float
) -> None:
    """Login (password on stdin), push the built Cloudflare runner image, and logout (svc-cf-runner only)."""
    if peer_uid not in policy.cf_builder_uids and peer_uid != 0:
        _send_frame(conn, CH_ERR, b"ci-docker-helper: cf-push is only allowed for svc-cf-runner\n")
        _send_frame(conn, CH_EXIT, struct.pack("!i", 125))
        return
    tag, ns, user = req.get("tag"), req.get("namespace"), req.get("username")
    if not (isinstance(tag, str) and TAG_RE.match(tag) and isinstance(ns, str) and NS_RE.match(ns)):
        _send_frame(conn, CH_ERR, b"ci-docker-helper: invalid tag or namespace\n")
        _send_frame(conn, CH_EXIT, struct.pack("!i", 125))
        return
    if not (
        isinstance(user, str)
        and user
        and "\n" not in user
        and "\r" not in user
        and policy.cf_source_dir
    ):
        _send_frame(
            conn, CH_ERR, b"ci-docker-helper: missing registry username or cf-runner source dir\n"
        )
        _send_frame(conn, CH_EXIT, struct.pack("!i", 125))
        return
    # Read registry password from the socket stream (never in JSON or argv).
    conn.settimeout(req_timeout)
    pw_buf = bytearray()
    try:
        while True:
            chunk = conn.recv(4096)
            if not chunk:
                break
            pw_buf.extend(chunk)
            if len(pw_buf) > MAX_PASSWORD_BYTES:
                raise ValueError("registry password exceeds size limit")
    except Exception as exc:
        _send_frame(
            conn, CH_ERR, f"ci-docker-helper: invalid registry password stream: {exc}\n".encode()
        )
        _send_frame(conn, CH_EXIT, struct.pack("!i", 125))
        return
    finally:
        try:
            conn.settimeout(None)
        except OSError:
            pass
    pw_bytes = bytes(pw_buf).strip()
    if not pw_bytes:
        _send_frame(conn, CH_ERR, b"ci-docker-helper: empty registry password on stdin\n")
        _send_frame(conn, CH_EXIT, struct.pack("!i", 125))
        return
    reg = "registry.cloudflare.com"
    image = f"{reg}/{ns}/crewship-cf-runner-runner:{tag}"
    with tempfile.TemporaryDirectory(prefix="cf-docker-cfg-") as cfg_dir:
        env = {**os.environ, "DOCKER_CONFIG": cfg_dir}
        r1 = subprocess.run(
            [policy.docker_bin, "login", "--password-stdin", "--username", user, reg],
            input=pw_bytes,
            env=env,
            capture_output=True,
        )
        if r1.returncode != 0:
            _send_frame(conn, CH_ERR, r1.stderr)
            _send_frame(conn, CH_EXIT, struct.pack("!i", r1.returncode))
            return
        try:
            r2 = subprocess.run([policy.docker_bin, "push", image], env=env, capture_output=True)
        finally:
            subprocess.run([policy.docker_bin, "logout", reg], env=env, capture_output=True)
        if r2.stdout:
            _send_frame(conn, CH_OUT, r2.stdout)
        if r2.stderr:
            _send_frame(conn, CH_ERR, r2.stderr)
        _send_frame(conn, CH_EXIT, struct.pack("!i", r2.returncode))


class ThreadingUnixStreamServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def make_handler(
    policy: HelperPolicy,
    peer_uid_override: int | object | None = None,
    req_timeout: float = REQ_READ_TIMEOUT,
    max_concurrent: int = MAX_CONCURRENT_REQUESTS,
):
    lock = threading.Lock()
    active_by_uid: dict[int, int] = {}

    class HelperHandler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            if callable(peer_uid_override):
                peer_uid = peer_uid_override()
            elif peer_uid_override is not None:
                peer_uid = int(peer_uid_override)
            else:
                peer_uid = get_peer_uid(self.request)
            if peer_uid is None:
                try:
                    _send_frame(self.request, CH_ERR, b"cannot determine peer UID\n")
                    _send_frame(self.request, CH_EXIT, struct.pack("!i", 1))
                except OSError:
                    pass
                return
            with lock:
                if active_by_uid.get(peer_uid, 0) >= max_concurrent:
                    try:
                        _send_frame(
                            self.request,
                            CH_ERR,
                            b"ci-docker-helper: too many concurrent requests\n",
                        )
                        _send_frame(self.request, CH_EXIT, struct.pack("!i", 125))
                    except OSError:
                        pass
                    return
                active_by_uid[peer_uid] = active_by_uid.get(peer_uid, 0) + 1
            try:
                self._handle_request(peer_uid)
            finally:
                with lock:
                    rem = active_by_uid.get(peer_uid, 1) - 1
                    if rem <= 0:
                        active_by_uid.pop(peer_uid, None)
                    else:
                        active_by_uid[peer_uid] = rem

        def _handle_request(self, peer_uid: int) -> None:
            self.request.settimeout(req_timeout)
            try:
                (length,) = struct.unpack("!I", _recv_exact(self.request, 4))
                if length > MAX_REQ_BYTES:
                    raise ValueError("request too large")
                req = json.loads(_recv_exact(self.request, length).decode("utf-8"))
            except Exception as exc:
                try:
                    _send_frame(self.request, CH_ERR, f"invalid helper request: {exc}\n".encode())
                    _send_frame(self.request, CH_EXIT, struct.pack("!i", 1))
                except OSError:
                    pass
                return
            finally:
                try:
                    self.request.settimeout(None)
                except OSError:
                    pass

            if isinstance(req, dict) and req.get("op") == "cf-build":
                _handle_cf_build(self.request, req, peer_uid, policy)
                return
            if isinstance(req, dict) and req.get("op") == "cf-push":
                _handle_cf_push(self.request, req, peer_uid, policy, req_timeout)
                return

            argv, extra_env, err = build_docker_command(req, peer_uid, policy)
            if err is not None or argv is None:
                _send_frame(self.request, CH_ERR, f"ci-docker-helper: {err}\n".encode())
                _send_frame(self.request, CH_EXIT, struct.pack("!i", 125))
                return

            # Ownership-checked operations: inspect-container, rm-container, network-rm, and dind --network.
            if argv[0] in ("inspect-container", "rm-container", "network-rm"):
                op, name = argv
                kind = "network" if op == "network-rm" else "container"
                ok, rc, err_b, full_id = _check_docker_owner(policy, kind, name, peer_uid)
                if not ok:
                    if err_b:
                        _send_frame(self.request, CH_ERR, err_b)
                    _send_frame(self.request, CH_EXIT, struct.pack("!i", rc))
                    return
                if op == "inspect-container":
                    _send_frame(self.request, CH_EXIT, struct.pack("!i", 0))
                    return
                cmd = (
                    [policy.docker_bin, "network", "rm", "--", full_id]
                    if op == "network-rm"
                    else [policy.docker_bin, "rm", "-f", "--", full_id]
                )
                _run_streaming(self.request, cmd, use_stdin=False)
                return

            if req.get("op") == "run" and req.get("dind") and req.get("network"):
                ok, rc, err_b, full_id = _check_docker_owner(
                    policy, "network", str(req["network"]), peer_uid
                )
                if not ok:
                    if err_b:
                        _send_frame(self.request, CH_ERR, err_b)
                    _send_frame(self.request, CH_EXIT, struct.pack("!i", rc))
                    return
                # Replace caller-supplied network name/ID with the verified full Docker network ID.
                idx = argv.index("--network")
                argv[idx + 1] = full_id

            _run_streaming(
                self.request,
                argv,
                use_stdin=(req.get("op") == "run" and not req.get("detached")),
                extra_env=extra_env,
            )

    return HelperHandler


def translate_docker_cli(args: list[str]) -> dict:
    """Translate the fixed docker CLI calls of runner-up, runner-up-docker, and cf-runner into a helper request."""
    if not args:
        raise ValueError("missing docker subcommand")
    sub = args[0]
    if sub == "info" and len(args) >= 3 and args[1] == "--format":
        if "sysbox-runc" in args[2]:
            return {"op": "info", "field": "sysbox-runc-path"}
        if "CgroupDriver" in args[2]:
            return {"op": "info", "field": "cgroup-driver"}
        raise ValueError(f"unsupported info format: {args[2]}")
    if sub == "image" and len(args) == 3 and args[1] == "inspect":
        return {"op": "image-inspect", "image": args[2]}
    if sub == "inspect" and len(args) >= 2:
        return {"op": "inspect-container", "name": args[-1]}
    if sub == "rm" and len(args) >= 2:
        return {"op": "rm-container", "name": args[-1]}
    if sub == "network" and len(args) >= 3 and args[1] == "create":
        return {"op": "network-create", "name": args[-1]}
    if sub == "network" and len(args) >= 3 and args[1] == "rm":
        return {"op": "network-rm", "name": args[-1]}
    if sub != "run":
        raise ValueError(f"docker subcommand not allowed for CI: {sub}")

    req: dict = {"op": "run", "env": [], "cmd": []}
    i = 1
    while i < len(args):
        a = args[i]
        if a in ("--rm", "-i", "--interactive"):
            i += 1
        elif a in ("-d", "--detach"):
            req["detached"] = True
            i += 1
        elif a == "--runtime=sysbox-runc":
            req["dind"] = True
            i += 1
        elif a in ("--cgroup-parent", "--pids-limit"):
            i += 2  # enforced by root helper
        elif a == "--name" and i + 1 < len(args):
            req["name"] = args[i + 1]
            i += 2
        elif a == "--label" and i + 1 < len(args):
            lbl = args[i + 1]
            if not lbl.startswith("runner-up.place="):
                raise ValueError(f"docker run label not allowed for CI: {lbl}")
            req["place"] = lbl.split("=", 1)[1]
            i += 2
        elif a == "--cpus" and i + 1 < len(args):
            req["cpus"] = args[i + 1]
            i += 2
        elif a == "--memory" and i + 1 < len(args):
            req["memory"] = args[i + 1]
            i += 2
        elif a == "--network" and i + 1 < len(args):
            req["network"] = args[i + 1]
            i += 2
        elif a == "--entrypoint" and i + 1 < len(args):
            req["entrypoint"] = args[i + 1]
            i += 2
        elif a == "-e" and i + 1 < len(args):
            val = args[i + 1]
            if val == "JITCONFIG":
                req["jitconfig"] = os.environ.get("JITCONFIG", "")
            elif val.startswith("JITCONFIG="):
                raise ValueError("JITCONFIG must be passed by name (-e JITCONFIG), not on argv")
            elif "=" not in val:
                raise ValueError(
                    f"env entry must be KEY=VAL (only -e JITCONFIG reads from env): {val}"
                )
            else:
                req["env"].append(val)
            i += 2
        elif a in ("-v", "--volume") and i + 1 < len(args):
            parts = args[i + 1].split(":")
            if len(parts) < 2:
                raise ValueError(f"invalid -v spec: {args[i + 1]}")
            src, dst = parts[0], parts[1]
            base = posixpath.basename(src)
            if base in ("runner-up", ".runner-up-wrapped"):
                if dst != RUNNER_UP_CONTAINER_BIN:
                    raise ValueError(f"runner-up mount target not allowed: {dst}")
                req["mount_runner_up"] = True
            elif base == "fork-guard.sh":
                if dst != FORK_GUARD_CONTAINER_PATH:
                    raise ValueError(f"fork-guard.sh mount target not allowed: {dst}")
                req["mount_fork_guard"] = True
            elif any(dst == t for _, t in CACHE_MOUNTS):
                req["use_cache"] = True
            else:
                raise ValueError(f"volume mount not allowed for CI: {args[i + 1]}")
            i += 2
        elif a.startswith("-"):
            raise ValueError(f"docker run flag not allowed for CI: {a}")
        else:
            req["image"] = a
            req["cmd"] = args[i + 1 :]
            break
    if "image" not in req:
        raise ValueError("missing container image")
    return req


def run_client(sock_path: str, docker_args: list[str]) -> int:
    try:
        req = translate_docker_cli(docker_args)
    except ValueError as exc:
        print(f"ci-docker-helper: {exc}", file=sys.stderr)
        return 125

    payload = json.dumps(req).encode("utf-8")
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.connect(sock_path)
    signal.signal(signal.SIGTERM, lambda *_: conn.close() or sys.exit(143))
    use_stdin = req["op"] == "run" and not req.get("detached")
    try:
        conn.sendall(struct.pack("!I", len(payload)) + payload)
        if not use_stdin:
            conn.shutdown(socket.SHUT_WR)
    except OSError:
        # The helper may have already sent a refusal (e.g. per-UID limit) and closed the socket.
        use_stdin = False
    if use_stdin:
        stdin_fd = sys.stdin.fileno()
        os.set_blocking(stdin_fd, False)

        def pump_stdin() -> None:
            try:
                while True:
                    r, _, _ = select.select([stdin_fd], [], [], 1.0)
                    if r:
                        data = os.read(stdin_fd, 65536)
                        if not data:
                            break
                        conn.sendall(data)
            except OSError:
                pass
            finally:
                try:
                    conn.shutdown(socket.SHUT_WR)
                except OSError:
                    pass

        threading.Thread(target=pump_stdin, daemon=True).start()

    rc = 1
    try:
        while True:
            ch, length = struct.unpack("!BI", _recv_exact(conn, 5))
            data = _recv_exact(conn, length) if length else b""
            if ch == CH_OUT:
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
            elif ch == CH_ERR:
                sys.stderr.buffer.write(data)
                sys.stderr.buffer.flush()
            elif ch == CH_EXIT:
                (rc,) = struct.unpack("!i", data)
                break
    except EOFError:
        pass
    finally:
        conn.close()
    return rc


def _send_and_read(sock_path: str, payload: bytes, extra_stdin: bytes = b"") -> int:
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.connect(sock_path)
    signal.signal(signal.SIGTERM, lambda *_: conn.close() or sys.exit(143))
    try:
        conn.sendall(struct.pack("!I", len(payload)) + payload + extra_stdin)
        conn.shutdown(socket.SHUT_WR)
    except OSError:
        pass
    rc = 1
    try:
        while True:
            ch, length = struct.unpack("!BI", _recv_exact(conn, 5))
            data = _recv_exact(conn, length) if length else b""
            if ch == CH_OUT:
                sys.stdout.buffer.write(data)
                sys.stdout.buffer.flush()
            elif ch == CH_ERR:
                sys.stderr.buffer.write(data)
                sys.stderr.buffer.flush()
            elif ch == CH_EXIT:
                (rc,) = struct.unpack("!i", data)
                break
    except EOFError:
        pass
    finally:
        conn.close()
    return rc


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == "--cf-build":
        p = argparse.ArgumentParser(prog="ci-docker-helper.py --cf-build")
        p.add_argument("--socket", required=True)
        p.add_argument("--namespace", required=True)
        p.add_argument("--tag", required=True)
        ns_args = p.parse_args(args_list[1:])
        payload = json.dumps(
            {"op": "cf-build", "namespace": ns_args.namespace, "tag": ns_args.tag}
        ).encode("utf-8")
        return _send_and_read(ns_args.socket, payload)
    if args_list and args_list[0] == "--cf-push":
        p = argparse.ArgumentParser(prog="ci-docker-helper.py --cf-push")
        p.add_argument("--socket", required=True)
        p.add_argument("--namespace", required=True)
        p.add_argument("--tag", required=True)
        p.add_argument("--username", required=True)
        ns_args = p.parse_args(args_list[1:])
        payload = json.dumps(
            {
                "op": "cf-push",
                "namespace": ns_args.namespace,
                "tag": ns_args.tag,
                "username": ns_args.username,
            }
        ).encode("utf-8")
        return _send_and_read(ns_args.socket, payload, sys.stdin.buffer.read())
    if args_list and args_list[0] == "--client":
        if len(args_list) < 4 or args_list[1] != "--socket":
            print(
                "usage: ci-docker-helper.py --client --socket <path> <docker-args...>",
                file=sys.stderr,
            )
            return 2
        return run_client(args_list[2], args_list[3:])

    parser = argparse.ArgumentParser(
        description="Root-owned fixed-command Docker helper for CI runners"
    )
    parser.add_argument("--listen", required=True)
    parser.add_argument("--group", default="ci-docker")
    parser.add_argument("--docker-bin", default="docker")
    parser.add_argument("--required-slice", default="runnerup.slice")
    parser.add_argument("--allowed-image", action="append", default=[])
    parser.add_argument("--dind-image", default="")
    parser.add_argument("--shared-cache", default="")
    parser.add_argument("--cache-max-gb", type=int, default=20)
    parser.add_argument("--runner-up-bin", default="")
    parser.add_argument("--cf-builder-user", action="append", default=[])
    parser.add_argument("--cf-source-dir", default="")
    args = parser.parse_args(args_list)

    cf_uids: set[int] = set()
    for uname in args.cf_builder_user:
        try:
            cf_uids.add(pwd.getpwnam(uname).pw_uid)
        except KeyError:
            print(f"ci-docker-helper: warning: builder user {uname!r} not found", file=sys.stderr)

    sock_dir = os.path.dirname(args.listen)
    if sock_dir:
        os.makedirs(sock_dir, mode=0o755, exist_ok=True)
    fork_guard_path = write_static_fork_guard(os.path.join(sock_dir or ".", "fork-guard.sh"))

    policy = HelperPolicy(
        docker_bin=args.docker_bin,
        required_slice=args.required_slice,
        allowed_images=tuple(args.allowed_image),
        dind_image=args.dind_image,
        shared_cache=args.shared_cache,
        cache_max_gb=args.cache_max_gb,
        runner_up_bin=args.runner_up_bin,
        fork_guard_path=fork_guard_path,
        cf_builder_uids=frozenset(cf_uids),
        cf_source_dir=args.cf_source_dir,
    )

    if os.path.exists(args.listen):
        os.unlink(args.listen)

    server = ThreadingUnixStreamServer(args.listen, make_handler(policy))
    if args.group:
        try:
            os.chown(args.listen, 0, grp.getgrnam(args.group).gr_gid)
        except (KeyError, PermissionError):
            pass
    os.chmod(args.listen, 0o660)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        if os.path.exists(args.listen):
            os.unlink(args.listen)
    return 0


if __name__ == "__main__":
    sys.exit(main())
