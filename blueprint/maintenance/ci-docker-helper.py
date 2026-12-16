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

OWNED_OPS = ("inspect-container", "rm-container", "network-rm")
RUN_KEYS = frozenset(
    {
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
)
INFO_FORMATS = {
    "sysbox-runc-path": '{{with index .Runtimes "sysbox-runc"}}{{.Path}}{{end}}',
    "cgroup-driver": "{{.CgroupDriver}}",
}
CF_REGISTRY = "registry.cloudflare.com"

# Fixed docker subcommands that name one object last, by the words they start with.
NAMED_SUBCOMMANDS = (
    (("inspect",), "inspect-container"),
    (("rm",), "rm-container"),
    (("network", "create"), "network-create"),
    (("network", "rm"), "network-rm"),
)
RUN_SWITCHES = {
    "--rm": None,
    "-i": None,
    "--interactive": None,
    "-d": "detached",
    "--detach": "detached",
    "--runtime=sysbox-runc": "dind",
}
RUN_VALUE_KEYS = {
    "--name": "name",
    "--cpus": "cpus",
    "--memory": "memory",
    "--network": "network",
    "--entrypoint": "entrypoint",
}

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


class _Refused(Exception):
    """A request the helper refuses; the message goes back to the caller."""


def build_docker_command(
    req: dict, peer_uid: int | None, policy: HelperPolicy
) -> tuple[list[str] | None, dict[str, str], str | None]:
    """Validate a structured helper request and return (fixed_docker_argv, extra_env, error_or_None)."""
    if peer_uid is None:
        return None, {}, "cannot determine peer UID on Unix socket"
    if not isinstance(req, dict):
        return None, {}, "request must be a JSON object"
    try:
        if req.get("op") == "run":
            argv, extra_env = _build_run(req, peer_uid, policy)
            return argv, extra_env, None
        return _build_fixed(req, peer_uid, policy), {}, None
    except _Refused as exc:
        return None, {}, str(exc)


def _build_fixed(req: dict, peer_uid: int, policy: HelperPolicy) -> list[str]:
    op = req.get("op")
    if op == "info":
        field = req.get("field")
        if not isinstance(field, str) or field not in INFO_FORMATS:
            raise _Refused(f"unsupported info field: {field}")
        return [policy.docker_bin, "info", "--format", INFO_FORMATS[field]]
    if op == "image-inspect":
        image = req.get("image")
        if not isinstance(image, str) or image not in policy.allowed_images:
            raise _Refused(f"image not allowlisted for CI: {image}")
        return [policy.docker_bin, "image", "inspect", "--", image]
    if op == "network-create":
        name = req.get("name")
        if not isinstance(name, str) or not NET_RE.match(name):
            raise _Refused(f"network name not allowed for CI: {name}")
        return [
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
        ]
    if op in OWNED_OPS:
        name = req.get("name")
        valid = (
            _valid_network_ref(name)
            if op == "network-rm"
            else (isinstance(name, str) and bool(NAME_RE.match(name)))
        )
        if not valid:
            raise _Refused(f"invalid object name: {name}")
        return [op, str(name)]  # sentinel handled with ownership check in _serve_request
    raise _Refused(f"unsupported helper operation: {op}")


def _build_run(req: dict, peer_uid: int, policy: HelperPolicy) -> tuple[list[str], dict[str, str]]:
    """Strictly validate `run` fields; never accept arbitrary docker flags or host bind paths."""
    image, name, place, detached, dind = _check_run_identity(req, peer_uid, policy)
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
    argv += _limit_args(req)
    argv += _network_args(req, dind)
    if req.get("use_cache") and not dind and policy.shared_cache:
        argv += _cache_args(policy)
    argv += _mount_args(req, policy)
    argv += _env_args(req.get("env") or [])
    jit_args, extra_env = _jitconfig_args(req.get("jitconfig"))
    argv += jit_args
    argv += _entrypoint_args(req.get("entrypoint"))
    cmd = req.get("cmd") or []
    if not isinstance(cmd, list) or not all(isinstance(a, str) for a in cmd):
        raise _Refused("cmd must be a list of strings")
    return [*argv, image, *cmd], extra_env


def _check_run_identity(
    req: dict, peer_uid: int, policy: HelperPolicy
) -> tuple[str, str | None, str | None, bool, bool]:
    extra = set(req.keys()) - RUN_KEYS
    if extra:
        raise _Refused(f"forbidden run fields: {', '.join(sorted(extra))}")
    image = req.get("image")
    if (
        not isinstance(image, str)
        or not policy.allowed_images
        or image not in policy.allowed_images
    ):
        raise _Refused(f"container image not allowlisted for CI: {image}")
    name = _optional_name(req.get("name"), "invalid container name")
    place = _optional_name(req.get("place"), "invalid runner-up.place label")
    detached = bool(req.get("detached", False))
    if detached and peer_uid not in policy.cf_builder_uids and peer_uid != 0:
        raise _Refused("detached containers are only allowed for cf-runner")
    dind = bool(req.get("dind", False))
    if dind and policy.dind_image and image != policy.dind_image:
        raise _Refused(f"dind mode requires image {policy.dind_image}")
    return image, name, place, detached, dind


def _optional_name(value: object, error: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not NAME_RE.match(value):
        raise _Refused(f"{error}: {value}")
    return value


def _limit_args(req: dict) -> list[str]:
    args: list[str] = []
    cpus = req.get("cpus")
    if cpus is not None:
        try:
            cval = float(cpus)
        except (TypeError, ValueError):
            cval = 0.0
        if not (0 < cval <= 256):
            raise _Refused(f"invalid cpus value: {cpus}")
        args += ["--cpus", str(cpus)]
    memory = req.get("memory")
    if memory is not None:
        if not isinstance(memory, str) or not MEM_RE.match(memory):
            raise _Refused(f"invalid memory value: {memory}")
        args += ["--memory", memory]
    return args


def _network_args(req: dict, dind: bool) -> list[str]:
    net = req.get("network")
    if not dind:
        if net is not None:
            raise _Refused("custom --network is only allowed in dind mode")
        return []
    if not _valid_network_ref(net):
        raise _Refused(f"dind run requires an owned runner-up-dind network, got: {net}")
    return ["--runtime=sysbox-runc", "--network", str(net)]


def _cache_args(policy: HelperPolicy) -> list[str]:
    args: list[str] = []
    for sub, target in CACHE_MOUNTS:
        host_path = posixpath.join(posixpath.normpath(policy.shared_cache), sub)
        args += ["-v", f"{host_path}:{target}"]
    return args + [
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


def _mount_args(req: dict, policy: HelperPolicy) -> list[str]:
    args: list[str] = []
    if req.get("mount_runner_up"):
        if not policy.runner_up_bin:
            raise _Refused("runner-up binary mount is not configured")
        args += ["-v", f"{policy.runner_up_bin}:{RUNNER_UP_CONTAINER_BIN}:ro"]
    if req.get("mount_fork_guard"):
        if not policy.fork_guard_path:
            raise _Refused("fork-guard.sh mount is not configured")
        args += ["-v", f"{policy.fork_guard_path}:{FORK_GUARD_CONTAINER_PATH}:ro"]
    return args


def _env_args(env_list: object) -> list[str]:
    if not isinstance(env_list, list) or len(env_list) > 64:
        raise _Refused("env must be a list of at most 64 KEY=VAL entries")
    args: list[str] = []
    for item in env_list:
        if not isinstance(item, str) or "=" not in item:
            raise _Refused("env entry must be KEY=VAL")
        k, _ = item.split("=", 1)
        if not ENV_KEY_RE.match(k) or k in FORBIDDEN_ENV_KEYS:
            raise _Refused(f"forbidden env key: {k}")
        args += ["-e", item]
    return args


def _jitconfig_args(jit: object) -> tuple[list[str], dict[str, str]]:
    if jit is None:
        return [], {}
    if not isinstance(jit, str):
        raise _Refused("jitconfig must be a string")
    # Pass only the variable name on argv; keep the registration secret in child env.
    return ["-e", "JITCONFIG"], {"JITCONFIG": jit}


def _entrypoint_args(ep: object) -> list[str]:
    if ep is None:
        return []
    if ep != "sh" and not _valid_container_path(ep):
        raise _Refused(f"invalid entrypoint: {ep}")
    return ["--entrypoint", str(ep)]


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
        while not client_gone and (proc.stdout in read_fds or proc.stderr in read_fds):
            rlist, _, _ = select.select(read_fds, [], [], 1.0)
            client_gone = _pump_ready(conn, proc, rlist, read_fds)
        if client_gone:
            proc.terminate()
        rc = proc.wait()
    finally:
        _stop_child(proc)
    if not client_gone:
        try:
            _send_frame(conn, CH_EXIT, struct.pack("!i", rc))
        except OSError:
            pass
    return rc


def _pump_ready(
    conn: socket.socket, proc: subprocess.Popen, ready: list, read_fds: list[object]
) -> bool:
    """Move the data of one select round; True when the caller has gone away."""
    for src in ready:
        if src is conn:
            _forward_stdin(conn, proc, read_fds)
            continue
        data = os.read(src.fileno(), 65536)
        if not data:
            read_fds.remove(src)
            continue
        try:
            _send_frame(conn, CH_OUT if src is proc.stdout else CH_ERR, data)
        except OSError:
            return True
    return False


def _forward_stdin(conn: socket.socket, proc: subprocess.Popen, read_fds: list[object]) -> None:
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


def _stop_child(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def _refuse(conn: socket.socket, message: bytes, rc: int = 125) -> None:
    _send_frame(conn, CH_ERR, message)
    _send_frame(conn, CH_EXIT, struct.pack("!i", rc))


def _try_refuse(conn: socket.socket, message: bytes, rc: int) -> None:
    try:
        _refuse(conn, message, rc)
    except OSError:
        pass


def _cf_image(
    conn: socket.socket, req: dict, peer_uid: int, policy: HelperPolicy, op: str
) -> str | None:
    """The Cloudflare runner image a cf-build or cf-push request names, or None after refusing it."""
    if peer_uid not in policy.cf_builder_uids and peer_uid != 0:
        _refuse(conn, f"ci-docker-helper: {op} is only allowed for svc-cf-runner\n".encode())
        return None
    tag, ns = req.get("tag"), req.get("namespace")
    if not (isinstance(tag, str) and TAG_RE.match(tag) and isinstance(ns, str) and NS_RE.match(ns)):
        _refuse(conn, b"ci-docker-helper: invalid tag or namespace\n")
        return None
    return f"{CF_REGISTRY}/{ns}/crewship-cf-runner-runner:{tag}"


def _handle_cf_build(conn: socket.socket, req: dict, peer_uid: int, policy: HelperPolicy) -> None:
    """Build the Cloudflare runner image exclusively for svc-cf-runner (before registry login)."""
    image = _cf_image(conn, req, peer_uid, policy, "cf-build")
    if image is None:
        return
    if not policy.cf_source_dir:
        _refuse(conn, b"ci-docker-helper: missing cf-runner source dir\n")
        return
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
    image = _cf_image(conn, req, peer_uid, policy, "cf-push")
    if image is None:
        return
    user = req.get("username")
    if not (
        isinstance(user, str)
        and user
        and "\n" not in user
        and "\r" not in user
        and policy.cf_source_dir
    ):
        _refuse(conn, b"ci-docker-helper: missing registry username or cf-runner source dir\n")
        return
    password = _read_registry_password(conn, req_timeout)
    if password is not None:
        _login_push_logout(conn, policy, user, image, password)


def _read_registry_password(conn: socket.socket, req_timeout: float) -> bytes | None:
    """Read the registry password from the socket stream (never in JSON or argv); None after refusing."""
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
        _refuse(conn, f"ci-docker-helper: invalid registry password stream: {exc}\n".encode())
        return None
    finally:
        try:
            conn.settimeout(None)
        except OSError:
            pass
    pw_bytes = bytes(pw_buf).strip()
    if not pw_bytes:
        _refuse(conn, b"ci-docker-helper: empty registry password on stdin\n")
        return None
    return pw_bytes


def _login_push_logout(
    conn: socket.socket, policy: HelperPolicy, user: str, image: str, password: bytes
) -> None:
    with tempfile.TemporaryDirectory(prefix="cf-docker-cfg-") as cfg_dir:
        env = {**os.environ, "DOCKER_CONFIG": cfg_dir}
        r1 = subprocess.run(
            [policy.docker_bin, "login", "--password-stdin", "--username", user, CF_REGISTRY],
            input=password,
            env=env,
            capture_output=True,
        )
        if r1.returncode != 0:
            _refuse(conn, r1.stderr, r1.returncode)
            return
        try:
            r2 = subprocess.run([policy.docker_bin, "push", image], env=env, capture_output=True)
        finally:
            subprocess.run([policy.docker_bin, "logout", CF_REGISTRY], env=env, capture_output=True)
        if r2.stdout:
            _send_frame(conn, CH_OUT, r2.stdout)
        if r2.stderr:
            _send_frame(conn, CH_ERR, r2.stderr)
        _send_frame(conn, CH_EXIT, struct.pack("!i", r2.returncode))


class ThreadingUnixStreamServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


class _UidSlots:
    """Requests in progress per peer UID, at most max_concurrent each."""

    def __init__(self, max_concurrent: int) -> None:
        self.max_concurrent = max_concurrent
        self.lock = threading.Lock()
        self.active: dict[int, int] = {}

    def acquire(self, uid: int) -> bool:
        with self.lock:
            if self.active.get(uid, 0) >= self.max_concurrent:
                return False
            self.active[uid] = self.active.get(uid, 0) + 1
            return True

    def release(self, uid: int) -> None:
        with self.lock:
            rem = self.active.get(uid, 1) - 1
            if rem <= 0:
                self.active.pop(uid, None)
            else:
                self.active[uid] = rem


def make_handler(
    policy: HelperPolicy,
    peer_uid_override: int | object | None = None,
    req_timeout: float = REQ_READ_TIMEOUT,
    max_concurrent: int = MAX_CONCURRENT_REQUESTS,
):
    slots = _UidSlots(max_concurrent)

    class HelperHandler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            peer_uid = _resolve_peer_uid(self.request, peer_uid_override)
            if peer_uid is None:
                _try_refuse(self.request, b"cannot determine peer UID\n", 1)
                return
            if not slots.acquire(peer_uid):
                _try_refuse(self.request, b"ci-docker-helper: too many concurrent requests\n", 125)
                return
            try:
                _serve_request(self.request, peer_uid, policy, req_timeout)
            finally:
                slots.release(peer_uid)

    return HelperHandler


def _resolve_peer_uid(conn: socket.socket, peer_uid_override: int | object | None) -> int | None:
    if callable(peer_uid_override):
        return peer_uid_override()
    if peer_uid_override is not None:
        return int(peer_uid_override)
    return get_peer_uid(conn)


def _read_request(conn: socket.socket, req_timeout: float) -> tuple[bool, object]:
    """(True, decoded JSON), or (False, None) after refusing a bad or slow request."""
    conn.settimeout(req_timeout)
    try:
        (length,) = struct.unpack("!I", _recv_exact(conn, 4))
        if length > MAX_REQ_BYTES:
            raise ValueError("request too large")
        return True, json.loads(_recv_exact(conn, length).decode("utf-8"))
    except Exception as exc:
        _try_refuse(conn, f"invalid helper request: {exc}\n".encode(), 1)
        return False, None
    finally:
        try:
            conn.settimeout(None)
        except OSError:
            pass


def _serve_request(
    conn: socket.socket, peer_uid: int, policy: HelperPolicy, req_timeout: float
) -> None:
    ok, req = _read_request(conn, req_timeout)
    if not ok:
        return
    op = req.get("op") if isinstance(req, dict) else None
    if op == "cf-build":
        _handle_cf_build(conn, req, peer_uid, policy)
        return
    if op == "cf-push":
        _handle_cf_push(conn, req, peer_uid, policy, req_timeout)
        return

    argv, extra_env, err = build_docker_command(req, peer_uid, policy)
    if err is not None or argv is None:
        _refuse(conn, f"ci-docker-helper: {err}\n".encode())
        return
    if argv[0] in OWNED_OPS:
        _run_owned_op(conn, argv[0], argv[1], policy, peer_uid)
        return
    if op == "run" and not _pin_dind_network(conn, req, argv, policy, peer_uid):
        return
    _run_streaming(
        conn, argv, use_stdin=(op == "run" and not req.get("detached")), extra_env=extra_env
    )


def _owned_id(
    conn: socket.socket, policy: HelperPolicy, kind: str, name: str, peer_uid: int
) -> str | None:
    """The full Docker ID of an object the caller owns, or None after refusing it."""
    ok, rc, err_b, full_id = _check_docker_owner(policy, kind, name, peer_uid)
    if ok:
        return full_id
    if err_b:
        _send_frame(conn, CH_ERR, err_b)
    _send_frame(conn, CH_EXIT, struct.pack("!i", rc))
    return None


def _run_owned_op(
    conn: socket.socket, op: str, name: str, policy: HelperPolicy, peer_uid: int
) -> None:
    kind = "network" if op == "network-rm" else "container"
    full_id = _owned_id(conn, policy, kind, name, peer_uid)
    if full_id is None:
        return
    if op == "inspect-container":
        _send_frame(conn, CH_EXIT, struct.pack("!i", 0))
        return
    cmd = (
        [policy.docker_bin, "network", "rm", "--", full_id]
        if op == "network-rm"
        else [policy.docker_bin, "rm", "-f", "--", full_id]
    )
    _run_streaming(conn, cmd, use_stdin=False)


def _pin_dind_network(
    conn: socket.socket, req: dict, argv: list[str], policy: HelperPolicy, peer_uid: int
) -> bool:
    """Put the verified full ID of the caller's dind network in argv; False after refusing it."""
    if not (req.get("dind") and req.get("network")):
        return True
    full_id = _owned_id(conn, policy, "network", str(req["network"]), peer_uid)
    if full_id is None:
        return False
    argv[argv.index("--network") + 1] = full_id
    return True


def translate_docker_cli(args: list[str]) -> dict:
    """Translate the fixed docker CLI calls of runner-up, runner-up-docker, and cf-runner into a helper request."""
    if not args:
        raise ValueError("missing docker subcommand")
    if args[0] == "run":
        return _translate_run(args)
    if args[0] == "info" and len(args) >= 3 and args[1] == "--format":
        if "sysbox-runc" in args[2]:
            return {"op": "info", "field": "sysbox-runc-path"}
        if "CgroupDriver" in args[2]:
            return {"op": "info", "field": "cgroup-driver"}
        raise ValueError(f"unsupported info format: {args[2]}")
    if args[0] == "image" and len(args) == 3 and args[1] == "inspect":
        return {"op": "image-inspect", "image": args[2]}
    for words, op in NAMED_SUBCOMMANDS:
        if tuple(args[: len(words)]) == words and len(args) > len(words):
            return {"op": op, "name": args[-1]}
    raise ValueError(f"docker subcommand not allowed for CI: {args[0]}")


def _translate_run(args: list[str]) -> dict:
    req: dict = {"op": "run", "env": [], "cmd": []}
    i = 1
    while i < len(args):
        if not args[i].startswith("-"):
            req["image"] = args[i]
            req["cmd"] = args[i + 1 :]
            break
        i += _translate_run_flag(req, args, i)
    if "image" not in req:
        raise ValueError("missing container image")
    return req


def _translate_run_flag(req: dict, args: list[str], i: int) -> int:
    """Put flag args[i] into req; return how many args it used."""
    flag = args[i]
    if flag in RUN_SWITCHES:
        key = RUN_SWITCHES[flag]
        if key:
            req[key] = True
        return 1
    if flag in ("--cgroup-parent", "--pids-limit"):
        return 2  # enforced by root helper
    if i + 1 >= len(args):
        raise ValueError(f"docker run flag not allowed for CI: {flag}")
    value = args[i + 1]
    if flag in RUN_VALUE_KEYS:
        req[RUN_VALUE_KEYS[flag]] = value
    elif flag == "--label":
        if not value.startswith("runner-up.place="):
            raise ValueError(f"docker run label not allowed for CI: {value}")
        req["place"] = value.split("=", 1)[1]
    elif flag == "-e":
        _translate_env(req, value)
    elif flag in ("-v", "--volume"):
        _translate_volume(req, value)
    else:
        raise ValueError(f"docker run flag not allowed for CI: {flag}")
    return 2


def _translate_env(req: dict, val: str) -> None:
    if val == "JITCONFIG":
        req["jitconfig"] = os.environ.get("JITCONFIG", "")
    elif val.startswith("JITCONFIG="):
        raise ValueError("JITCONFIG must be passed by name (-e JITCONFIG), not on argv")
    elif "=" not in val:
        raise ValueError(f"env entry must be KEY=VAL (only -e JITCONFIG reads from env): {val}")
    else:
        req["env"].append(val)


def _translate_volume(req: dict, spec: str) -> None:
    parts = spec.split(":")
    if len(parts) < 2:
        raise ValueError(f"invalid -v spec: {spec}")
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
        raise ValueError(f"volume mount not allowed for CI: {spec}")


def _connect(sock_path: str) -> socket.socket:
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.connect(sock_path)
    signal.signal(signal.SIGTERM, lambda *_: conn.close() or sys.exit(143))
    return conn


def _read_frames(conn: socket.socket) -> int:
    """Copy the helper's stdout and stderr frames to ours; return its exit code (1 if it never sent one)."""
    rc = 1
    try:
        while True:
            ch, length = struct.unpack("!BI", _recv_exact(conn, 5))
            data = _recv_exact(conn, length) if length else b""
            if ch == CH_EXIT:
                (rc,) = struct.unpack("!i", data)
                break
            out = {CH_OUT: sys.stdout, CH_ERR: sys.stderr}.get(ch)
            if out is not None:
                out.buffer.write(data)
                out.buffer.flush()
    except EOFError:
        pass
    finally:
        conn.close()
    return rc


def _pump_stdin(conn: socket.socket, stdin_fd: int) -> None:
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


def run_client(sock_path: str, docker_args: list[str]) -> int:
    try:
        req = translate_docker_cli(docker_args)
    except ValueError as exc:
        print(f"ci-docker-helper: {exc}", file=sys.stderr)
        return 125

    payload = json.dumps(req).encode("utf-8")
    conn = _connect(sock_path)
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
        threading.Thread(target=_pump_stdin, args=(conn, stdin_fd), daemon=True).start()
    return _read_frames(conn)


def _send_and_read(sock_path: str, payload: bytes, extra_stdin: bytes = b"") -> int:
    conn = _connect(sock_path)
    try:
        conn.sendall(struct.pack("!I", len(payload)) + payload + extra_stdin)
        conn.shutdown(socket.SHUT_WR)
    except OSError:
        pass
    return _read_frames(conn)


def _cf_build_main(args_list: list[str]) -> int:
    p = argparse.ArgumentParser(prog="ci-docker-helper.py --cf-build")
    p.add_argument("--socket", required=True)
    p.add_argument("--namespace", required=True)
    p.add_argument("--tag", required=True)
    ns_args = p.parse_args(args_list)
    payload = json.dumps(
        {"op": "cf-build", "namespace": ns_args.namespace, "tag": ns_args.tag}
    ).encode("utf-8")
    return _send_and_read(ns_args.socket, payload)


def _cf_push_main(args_list: list[str]) -> int:
    p = argparse.ArgumentParser(prog="ci-docker-helper.py --cf-push")
    p.add_argument("--socket", required=True)
    p.add_argument("--namespace", required=True)
    p.add_argument("--tag", required=True)
    p.add_argument("--username", required=True)
    ns_args = p.parse_args(args_list)
    payload = json.dumps(
        {
            "op": "cf-push",
            "namespace": ns_args.namespace,
            "tag": ns_args.tag,
            "username": ns_args.username,
        }
    ).encode("utf-8")
    return _send_and_read(ns_args.socket, payload, sys.stdin.buffer.read())


def _client_main(args_list: list[str]) -> int:
    if len(args_list) < 3 or args_list[0] != "--socket":
        print(
            "usage: ci-docker-helper.py --client --socket <path> <docker-args...>",
            file=sys.stderr,
        )
        return 2
    return run_client(args_list[1], args_list[2:])


CLIENT_MODES = {"--cf-build": _cf_build_main, "--cf-push": _cf_push_main, "--client": _client_main}


def main(argv: list[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] in CLIENT_MODES:
        return CLIENT_MODES[args_list[0]](args_list[1:])
    return _serve(args_list)


def _cf_builder_uids(names: list[str]) -> frozenset[int]:
    uids: set[int] = set()
    for uname in names:
        try:
            uids.add(pwd.getpwnam(uname).pw_uid)
        except KeyError:
            print(f"ci-docker-helper: warning: builder user {uname!r} not found", file=sys.stderr)
    return frozenset(uids)


def _serve(args_list: list[str]) -> int:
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
    cf_uids = _cf_builder_uids(args.cf_builder_user)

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
        cf_builder_uids=cf_uids,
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
