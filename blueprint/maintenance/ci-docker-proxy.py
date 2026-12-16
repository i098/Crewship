#!/usr/bin/env python3
"""Root-owned Unix-socket filter in front of /var/run/docker.sock for CI runners.

Enforces a strict allowlist:
- Handles exactly one HTTP request per client connection (refuses pipelined trailing
  bytes and Transfer-Encoding on CI requests, forces Connection: close except on
  101 Upgraded streams, and relays client bytes only after 101).
- Rebuilds POST /containers/create and POST /networks/create from only allowlisted
  fields, rejecting duplicate or case-colliding keys and any non-default unlisted field.
- Mounts only exact root-owned cache paths, allowlisted read-only Nix store binaries,
  and a root-owned staged copy of fork-guard.sh (eliminating TOCTOU symlink swaps).
- Tracks container and network ownership by Unix socket peer UID (SO_PEERCRED),
  recording owners only on HTTP 201 and recovering ownership from Docker labels after
  proxy restarts. Refuses connections with an unknown peer UID.
- Streams HTTP responses and upgraded bidirectional streams (/attach, /wait)
  immediately with half-close support and no idle timeout.
"""

import argparse
import grp
import hashlib
import json
import os
import posixpath
import pwd
import re
import select
import socket
import socketserver
import stat
import struct
import sys
import tempfile
import threading
import urllib.parse

VERSION_PREFIX_RE = re.compile(r"^/v\d+\.\d+(?=/|$)")

ALLOWED_ROUTES = (
    ("GET", re.compile(r"^/_ping$")),
    ("GET", re.compile(r"^/version$")),
    ("GET", re.compile(r"^/info$")),
    ("GET", re.compile(r"^/images/[^/]+/json$")),
    ("GET", re.compile(r"^/containers/json$")),
    ("GET", re.compile(r"^/containers/(?P<cid>[^/]+)/json$")),
    ("GET", re.compile(r"^/containers/(?P<cid>[^/]+)/logs$")),
    ("POST", re.compile(r"^/containers/create$")),
    ("POST", re.compile(r"^/containers/(?P<cid>[^/]+)/start$")),
    ("POST", re.compile(r"^/containers/(?P<cid>[^/]+)/stop$")),
    ("POST", re.compile(r"^/containers/(?P<cid>[^/]+)/kill$")),
    ("POST", re.compile(r"^/containers/(?P<cid>[^/]+)/wait$")),
    ("POST", re.compile(r"^/containers/(?P<cid>[^/]+)/attach$")),
    ("DELETE", re.compile(r"^/containers/(?P<cid>[^/]+)$")),
    ("POST", re.compile(r"^/networks/create$")),
    ("GET", re.compile(r"^/networks/(?P<nid>[^/]+)$")),
    ("DELETE", re.compile(r"^/networks/(?P<nid>[^/]+)$")),
)

# Extra image build/push routes granted ONLY to explicitly configured builder UIDs (svc-cf-runner).
BUILDER_ONLY_ROUTES = (
    ("POST", re.compile(r"^/build$")),
    ("POST", re.compile(r"^/auth$")),
    ("POST", re.compile(r"^/session$")),
    ("POST", re.compile(r"^/grpc$")),
    ("POST", re.compile(r"^/images/.+/push$")),
    ("POST", re.compile(r"^/images/.+/tag$")),
    ("GET", re.compile(r"^/images/json$")),
    ("DELETE", re.compile(r"^/images/.+$")),
)

# Exact top-level and HostConfig fields that runner-up 0.1.13, runner-up-docker, and cf-runner send.
ALLOWED_TOP_KEYS = frozenset(
    {
        "Image",
        "Cmd",
        "Entrypoint",
        "Env",
        "Labels",
        "WorkingDir",
        "User",
        "OpenStdin",
        "AttachStdin",
        "AttachStdout",
        "AttachStderr",
        "StdinOnce",
        "Tty",
        "Hostname",
        "Domainname",
        "HostConfig",
        "NetworkingConfig",
    }
)

ALLOWED_HOST_CONFIG_KEYS = frozenset(
    {
        "Binds",
        "CgroupParent",
        "PidsLimit",
        "NanoCpus",
        "CpuQuota",
        "CpuPeriod",
        "CpuShares",
        "Memory",
        "MemorySwap",
        "AutoRemove",
        "NetworkMode",
        "Runtime",
        "LogConfig",
        "Init",
    }
)

# Keys where an empty list [] is NOT a harmless default (it disables Docker security defaults).
NULL_ONLY_DEFAULT_KEYS = frozenset({"MaskedPaths", "ReadonlyPaths", "CapDrop"})

ALLOWED_RUNTIMES = frozenset({"", "runc", "sysbox-runc"})
ALLOWED_LOG_TYPES = frozenset({"", "json-file", "journald", "local", "none"})
ALLOWED_LOG_CONFIG_KEYS = frozenset({"max-size", "max-file"})
RESERVED_NETWORK_NAMES = frozenset({"host", "none", "bridge", "default"})
MAX_FORK_GUARD_BYTES = 64 * 1024


def strip_api_version(path: str) -> str:
    clean = urllib.parse.urlsplit(path).path
    return VERSION_PREFIX_RE.sub("", clean) or "/"


def strict_json_loads(raw: bytes) -> dict:
    """Parse JSON rejecting duplicate keys and case-insensitive key collisions."""

    def hook(pairs: list[tuple[str, object]]) -> dict:
        out: dict = {}
        seen_lower: set[str] = set()
        for k, v in pairs:
            lk = k.lower()
            if lk in seen_lower:
                raise ValueError(f"duplicate or case-colliding JSON key: {k}")
            seen_lower.add(lk)
            out[k] = v
        return out

    data = json.loads(raw.decode("utf-8") if raw else "{}", object_pairs_hook=hook)
    if not isinstance(data, dict):
        raise ValueError("JSON body must be an object")
    return data


def _is_default_value(key: str, val: object) -> bool:
    """Return True if an unlisted Docker create field holds Docker's exact harmless default."""
    if key in NULL_ONLY_DEFAULT_KEYS:
        return val is None
    if key == "RestartPolicy":
        if val is None:
            return True
        if isinstance(val, dict):
            name = val.get("Name", "")
            retries = val.get("MaximumRetryCount", 0)
            return (
                set(val.keys()).issubset({"Name", "MaximumRetryCount"})
                and name in ("", "no", None)
                and (retries == 0 or retries is None)
            )
        return False
    if key == "ConsoleSize":
        return val is None or val == [0, 0]
    if key == "Isolation":
        return val is None or val in ("", "default")
    if val is None or val is False or val == "" or val == [] or val == {}:
        return True
    if type(val) is int and val == 0:
        return True
    return False


def _stage_fork_guard(
    src_path: str,
    state_roots: tuple[str, ...],
    staging_dir: str,
) -> tuple[str | None, str]:
    """Read fork-guard.sh without following symlinks and copy to root-owned staging_dir."""
    norm = posixpath.normpath(src_path)
    if not norm.startswith("/") or ".." in src_path.split("/"):
        return None, f"invalid fork-guard path: {src_path}"
    if posixpath.basename(norm) != "fork-guard.sh":
        return None, f"bind mount file not allowed: {src_path}"

    parent_real = os.path.realpath(posixpath.dirname(norm))
    in_state = False
    for sroot in state_roots:
        real_sroot = os.path.realpath(posixpath.normpath(sroot))
        if parent_real == real_sroot or parent_real.startswith(real_sroot.rstrip("/") + "/"):
            in_state = True
            break
    if not in_state:
        return None, f"fork-guard.sh outside allowed state roots: {src_path}"

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(norm, flags)
    except OSError as exc:
        return None, f"cannot open fork-guard.sh safely: {exc}"
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            return None, f"fork-guard.sh must be a regular file: {src_path}"
        if st.st_size > MAX_FORK_GUARD_BYTES:
            return None, f"fork-guard.sh exceeds size limit: {st.st_size}"
        data = os.read(fd, MAX_FORK_GUARD_BYTES + 1)
    finally:
        os.close(fd)

    if len(data) > MAX_FORK_GUARD_BYTES:
        return None, "fork-guard.sh exceeds size limit"

    os.makedirs(staging_dir, mode=0o755, exist_ok=True)
    digest = hashlib.sha256(data).hexdigest()[:24]
    staged_path = os.path.join(staging_dir, f"{digest}-fork-guard.sh")
    if not os.path.exists(staged_path):
        tmp_fd, tmp_path = tempfile.mkstemp(prefix=".fg-", dir=staging_dir)
        try:
            os.write(tmp_fd, data)
            os.fchmod(tmp_fd, 0o644)
        finally:
            os.close(tmp_fd)
        os.replace(tmp_path, staged_path)
    return staged_path, ""


def validate_and_rewrite_bind(
    bind_spec: str,
    allowed_bind_paths: tuple[str, ...],
    allowed_ro_files: tuple[str, ...],
    state_roots: tuple[str, ...] = (),
    staging_dir: str = "",
) -> tuple[str | None, str]:
    """Validate a bind mount spec and return (rewritten_bind_spec, error)."""
    parts = bind_spec.split(":")
    if len(parts) < 2 or len(parts) > 3:
        return None, f"invalid bind syntax: {bind_spec}"
    src, dst = parts[0], parts[1]
    mode = parts[2] if len(parts) == 3 else ""
    mode_tokens = set(mode.split(",")) if mode else {"rw"}
    is_ro = "ro" in mode_tokens and "rw" not in mode_tokens

    if not src.startswith("/") or ".." in src.split("/"):
        return None, f"invalid bind mount source: {src}"
    norm_src = posixpath.normpath(src)

    # 1. Exact fixed root-owned cache directories and lock files (no arbitrary subpaths, no symlinks).
    for allowed_path in allowed_bind_paths:
        norm_allowed = posixpath.normpath(allowed_path)
        if norm_src == norm_allowed:
            try:
                st = os.lstat(norm_src)
                if stat.S_ISLNK(st.st_mode):
                    return None, f"bind mount source must not be a symlink: {src}"
            except FileNotFoundError:
                pass
            if os.path.realpath(norm_src) != os.path.realpath(norm_allowed):
                return None, f"bind mount source symlink escape: {src}"
            return bind_spec, ""

    # 2. Read-only single files: allowlisted Nix store binaries or staged fork-guard.sh.
    if is_ro:
        real_src = os.path.realpath(norm_src)
        for rf in allowed_ro_files:
            if real_src == os.path.realpath(posixpath.normpath(rf)):
                return bind_spec, ""
        if posixpath.basename(norm_src) == "fork-guard.sh" and state_roots and staging_dir:
            staged, err = _stage_fork_guard(norm_src, state_roots, staging_dir)
            if staged is None:
                return None, err
            return f"{staged}:{dst}:{mode}", ""

    return None, f"bind mount source outside allowed paths: {src}"


def _rebuild_log_config(raw: object) -> tuple[dict | None, str | None]:
    if raw is None:
        return None, None
    if not isinstance(raw, dict):
        return None, "HostConfig.LogConfig must be a JSON object"
    unknown = set(raw.keys()) - {"Type", "Config"}
    if unknown:
        return None, f"forbidden LogConfig fields: {', '.join(sorted(unknown))}"
    log_type = str(raw.get("Type") or "")
    if log_type not in ALLOWED_LOG_TYPES:
        return None, f"LogConfig.Type not allowed for CI: {log_type}"
    cfg = raw.get("Config")
    if cfg is not None:
        if not isinstance(cfg, dict):
            return None, "LogConfig.Config must be a JSON object"
        bad_keys = set(cfg.keys()) - ALLOWED_LOG_CONFIG_KEYS
        if bad_keys:
            return None, f"forbidden LogConfig.Config keys: {', '.join(sorted(bad_keys))}"
        if not all(isinstance(v, str) for v in cfg.values()):
            return None, "LogConfig.Config values must be strings"
    if not log_type and not cfg:
        return None, None
    out: dict = {"Type": log_type}
    if cfg:
        out["Config"] = dict(cfg)
    return out, None


def _rebuild_networking_config(
    raw: object, owned_networks: set[str] | None
) -> tuple[dict | None, str | None]:
    if raw is None or raw == {}:
        return None, None
    if not isinstance(raw, dict):
        return None, "NetworkingConfig must be a JSON object"
    for k, v in raw.items():
        if k != "EndpointsConfig" and not _is_default_value(k, v):
            return None, f"forbidden NetworkingConfig field: {k}"
    endpoints = raw.get("EndpointsConfig")
    if not endpoints:
        return None, None
    if not isinstance(endpoints, dict):
        return None, "NetworkingConfig.EndpointsConfig must be a JSON object"
    rebuilt_eps: dict = {}
    for net_name, ep in endpoints.items():
        if net_name not in ("default", "bridge", "none"):
            if owned_networks is None or net_name not in owned_networks:
                return None, f"NetworkingConfig network not owned by CI account: {net_name}"
        if ep is None:
            rebuilt_eps[net_name] = {}
        elif isinstance(ep, dict):
            clean_ep: dict = {}
            for ek, ev in ep.items():
                if ek == "Aliases":
                    if ev is not None:
                        if not isinstance(ev, list) or not all(isinstance(a, str) for a in ev):
                            return None, "NetworkingConfig Aliases must be a list of strings"
                        clean_ep["Aliases"] = list(ev)
                elif not _is_default_value(ek, ev):
                    return None, f"forbidden NetworkingConfig endpoint field: {ek}"
            rebuilt_eps[net_name] = clean_ep
        else:
            return None, "NetworkingConfig endpoint must be a JSON object"
    return {"EndpointsConfig": rebuilt_eps}, None


def rebuild_container_create(
    body: bytes,
    allowed_bind_paths: tuple[str, ...],
    allowed_ro_files: tuple[str, ...] = (),
    state_roots: tuple[str, ...] = (),
    staging_dir: str = "",
    allowed_images: tuple[str, ...] = (),
    required_slice: str = "",
    peer_uid: int | None = None,
    owned_networks: set[str] | None = None,
) -> tuple[bytes | None, str | None]:
    """Validate and rebuild a container create payload from allowlisted fields only."""
    try:
        payload = strict_json_loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        return None, str(exc)

    for k, v in payload.items():
        if k not in ALLOWED_TOP_KEYS and not _is_default_value(k, v):
            return None, f"forbidden container create field: {k}"

    image = str(payload.get("Image") or "")
    if not allowed_images:
        return None, "no container images are allowlisted for CI"
    if image not in allowed_images:
        return None, f"container image not allowed for CI: {image}"

    rebuilt: dict = {}
    for k in ALLOWED_TOP_KEYS:
        if k in ("HostConfig", "NetworkingConfig"):
            continue
        if k in payload:
            rebuilt[k] = payload[k]

    net_cfg, net_err = _rebuild_networking_config(payload.get("NetworkingConfig"), owned_networks)
    if net_err is not None:
        return None, net_err
    if net_cfg is not None:
        rebuilt["NetworkingConfig"] = net_cfg

    hc_raw = payload.get("HostConfig")
    if hc_raw is not None:
        if not isinstance(hc_raw, dict):
            return None, "HostConfig must be a JSON object"
        for k, v in hc_raw.items():
            if k not in ALLOWED_HOST_CONFIG_KEYS and not _is_default_value(k, v):
                return None, f"forbidden HostConfig field: {k}"

        runtime = str(hc_raw.get("Runtime") or "")
        if runtime not in ALLOWED_RUNTIMES:
            return None, f"runtime not allowed for CI: {runtime}"

        net_mode = str(hc_raw.get("NetworkMode") or "")
        if net_mode and net_mode not in ("default", "bridge", "none"):
            if owned_networks is None or net_mode not in owned_networks:
                return None, f"NetworkMode not allowed for CI: {net_mode}"

        if required_slice:
            cg = str(hc_raw.get("CgroupParent") or "")
            if cg and cg != required_slice:
                return None, f"CgroupParent must be {required_slice}, got {cg}"

        rewritten_binds: list[str] = []
        for bind in hc_raw.get("Binds") or []:
            new_bind, reason = validate_and_rewrite_bind(
                str(bind),
                allowed_bind_paths=allowed_bind_paths,
                allowed_ro_files=allowed_ro_files,
                state_roots=state_roots,
                staging_dir=staging_dir,
            )
            if new_bind is None:
                return None, reason
            rewritten_binds.append(new_bind)

        log_cfg, log_err = _rebuild_log_config(hc_raw.get("LogConfig"))
        if log_err is not None:
            return None, log_err

        rebuilt_hc: dict = {}
        for k in ALLOWED_HOST_CONFIG_KEYS:
            if k in ("Binds", "LogConfig"):
                continue
            if k in hc_raw:
                rebuilt_hc[k] = hc_raw[k]
        if rewritten_binds:
            rebuilt_hc["Binds"] = rewritten_binds
        if log_cfg is not None:
            rebuilt_hc["LogConfig"] = log_cfg
        if required_slice and not rebuilt_hc.get("CgroupParent"):
            rebuilt_hc["CgroupParent"] = required_slice
        rebuilt["HostConfig"] = rebuilt_hc
    elif required_slice:
        rebuilt["HostConfig"] = {"CgroupParent": required_slice}

    if peer_uid is not None:
        labels = dict(rebuilt.get("Labels") or {})
        labels["crewship.ci.uid"] = str(peer_uid)
        rebuilt["Labels"] = labels

    return json.dumps(rebuilt).encode("utf-8"), None


def rebuild_network_create(
    body: bytes, peer_uid: int | None = None
) -> tuple[bytes | None, str | None, str]:
    """Validate and rebuild POST /networks/create from Name, bridge Driver, and Labels only."""
    try:
        payload = strict_json_loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        return None, str(exc), ""

    name = str(payload.get("Name") or "").strip()
    if not name or name in RESERVED_NETWORK_NAMES or name.startswith("container:"):
        return None, f"network name not allowed for CI: {name}", ""

    driver = str(payload.get("Driver") or "")
    if driver not in ("", "bridge"):
        return None, f"network driver not allowed for CI: {driver}", ""

    for k, v in payload.items():
        if k in ("Name", "Driver", "Labels", "CheckDuplicate"):
            continue
        if k == "IPAM":
            if v is None or v == {}:
                continue
            if isinstance(v, dict):
                ipam_driver = v.get("Driver", "")
                ipam_cfg = v.get("Config")
                ipam_opts = v.get("Options")
                if (
                    set(v.keys()).issubset({"Driver", "Config", "Options"})
                    and ipam_driver in ("", "default", None)
                    and not ipam_cfg
                    and not ipam_opts
                ):
                    continue
            return None, "custom network IPAM not allowed for CI", ""
        if not _is_default_value(k, v):
            return None, f"forbidden network create field: {k}", ""

    labels_raw = payload.get("Labels")
    labels: dict[str, str] = {}
    if labels_raw is not None:
        if not isinstance(labels_raw, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in labels_raw.items()
        ):
            return None, "network Labels must be a string map", ""
        labels = dict(labels_raw)
    if peer_uid is not None:
        labels["crewship.ci.uid"] = str(peer_uid)

    rebuilt = {"Name": name, "Driver": "bridge", "Labels": labels}
    return json.dumps(rebuilt).encode("utf-8"), None, name


class OwnershipStore:
    """Thread-safe per-UID ownership map for containers and networks."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._containers: dict[str, int] = {}
        self._networks: dict[str, int] = {}

    def record_container(self, cid: str, uid: int) -> None:
        if not cid:
            return
        with self._lock:
            self._containers[cid] = uid
            if len(cid) >= 12:
                self._containers[cid[:12]] = uid

    def owns_container(self, cid: str, uid: int | None) -> bool:
        if uid is None:
            return False
        if uid == 0:
            return True
        with self._lock:
            return self._containers.get(cid) == uid

    def record_network(self, nid: str, uid: int, name: str = "") -> None:
        with self._lock:
            if nid:
                self._networks[nid] = uid
                if len(nid) >= 12:
                    self._networks[nid[:12]] = uid
            if name:
                self._networks[name] = uid

    def owns_network(self, nid: str, uid: int | None) -> bool:
        if uid is None:
            return False
        if uid == 0:
            return True
        with self._lock:
            return self._networks.get(nid) == uid

    def networks_for(self, uid: int | None) -> set[str]:
        if uid is None:
            return set()
        with self._lock:
            return {k for k, v in self._networks.items() if v == uid}


def get_peer_uid(conn: socket.socket) -> int | None:
    """Return the connecting Unix socket peer UID on Linux (SO_PEERCRED), else None."""
    so_peercred = getattr(socket, "SO_PEERCRED", None)
    if so_peercred is None:
        return None
    try:
        creds = conn.getsockopt(socket.SOL_SOCKET, so_peercred, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", creds)
        return uid
    except OSError:
        return None


def _upstream_inspect_label_uid(upstream_socket: str, kind: str, obj_id: str) -> int | None:
    """Recover container or network owner UID from Docker labels after a proxy restart."""
    if not upstream_socket:
        return None
    path = f"/containers/{obj_id}/json" if kind == "container" else f"/networks/{obj_id}"
    up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    up.settimeout(5.0)
    try:
        up.connect(upstream_socket)
        req = f"GET {path} HTTP/1.1\r\nHost: docker\r\nConnection: close\r\n\r\n".encode("ascii")
        up.sendall(req)
        status, _hdrs, body = _read_full_http_response(up)
        if status != 200 or not body:
            return None
        info = json.loads(body.decode("utf-8"))
        if kind == "container":
            labels = (info.get("Config") or {}).get("Labels") or {}
        else:
            labels = info.get("Labels") or {}
        raw_uid = labels.get("crewship.ci.uid")
        return int(raw_uid) if raw_uid is not None else None
    except Exception:
        return None
    finally:
        up.close()


def check_request(
    method: str,
    target: str,
    body: bytes,
    allowed_bind_paths: tuple[str, ...],
    allowed_ro_files: tuple[str, ...] = (),
    state_roots: tuple[str, ...] = (),
    staging_dir: str = "",
    allowed_images: tuple[str, ...] = (),
    required_slice: str = "",
    peer_uid: int | None = None,
    ownership: OwnershipStore | None = None,
    builder_uids: frozenset[int] = frozenset(),
    upstream_socket: str = "",
) -> tuple[bytes, str | None]:
    """Validate request and return (forwarded_body, error_or_None)."""
    if peer_uid is None:
        return b"", "cannot determine peer UID on Unix socket"

    route = strip_api_version(target)
    matched = None
    for m, pat in ALLOWED_ROUTES:
        if m == method:
            res = pat.match(route)
            if res:
                matched = res
                break
    if matched is None and peer_uid in builder_uids:
        for m, pat in BUILDER_ONLY_ROUTES:
            if m == method:
                res = pat.match(route)
                if res:
                    matched = res
                    break
    if matched is None:
        return b"", f"Docker API endpoint not allowed for CI: {method} {route}"

    groups = matched.groupdict()
    if ownership is not None:
        if "cid" in groups:
            cid = groups["cid"]
            if not ownership.owns_container(cid, peer_uid):
                label_uid = _upstream_inspect_label_uid(upstream_socket, "container", cid)
                if label_uid is not None and label_uid == peer_uid:
                    ownership.record_container(cid, peer_uid)
                else:
                    return b"", f"container {cid} is not owned by this CI account"
        if "nid" in groups:
            nid = groups["nid"]
            if not ownership.owns_network(nid, peer_uid):
                label_uid = _upstream_inspect_label_uid(upstream_socket, "network", nid)
                if label_uid is not None and label_uid == peer_uid:
                    ownership.record_network(nid, peer_uid)
                else:
                    return b"", f"network {nid} is not owned by this CI account"

    if method == "POST" and route == "/containers/create":
        owned_nets = ownership.networks_for(peer_uid) if ownership is not None else None
        rebuilt, err = rebuild_container_create(
            body,
            allowed_bind_paths=allowed_bind_paths,
            allowed_ro_files=allowed_ro_files,
            state_roots=state_roots,
            staging_dir=staging_dir,
            allowed_images=allowed_images,
            required_slice=required_slice,
            peer_uid=peer_uid,
            owned_networks=owned_nets,
        )
        if err is not None or rebuilt is None:
            return b"", err or "invalid container create request"
        return rebuilt, None

    if method == "POST" and route == "/networks/create":
        rebuilt_net, err, _net_name = rebuild_network_create(body, peer_uid=peer_uid)
        if err is not None or rebuilt_net is None:
            return b"", err or "invalid network create request"
        return rebuilt_net, None

    return body, None


def _read_chunked_body(conn: socket.socket, initial: bytes) -> tuple[bytes, bytes]:
    """Read an HTTP/1.1 chunked request body and return (decoded_body, trailing)."""
    buf = initial
    chunks: list[bytes] = []
    while True:
        while b"\r\n" not in buf:
            part = conn.recv(65536)
            if not part:
                raise ValueError("unexpected EOF in chunked request")
            buf += part
        size_line, buf = buf.split(b"\r\n", 1)
        size = int(size_line.split(b";", 1)[0].strip(), 16)
        if size == 0:
            while b"\r\n" not in buf:
                part = conn.recv(65536)
                if not part:
                    break
                buf += part
            # Consume final CRLF (and optional empty trailers).
            if buf.startswith(b"\r\n"):
                buf = buf[2:]
            return b"".join(chunks), buf
        need = size + 2
        while len(buf) < need:
            part = conn.recv(min(65536, need - len(buf)))
            if not part:
                raise ValueError("unexpected EOF in chunked body")
            buf += part
        chunks.append(buf[:size])
        buf = buf[need:]


def _read_http_request(
    conn: socket.socket,
    allow_chunked_for_peer: bool = False,
) -> tuple[str, str, str, list[tuple[str, str]], bytes] | None:
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = conn.recv(65536)
        if not chunk:
            return None
        buf += chunk
        if len(buf) > 1024 * 1024:
            raise ValueError("request headers too large")
    head, rest = buf.split(b"\r\n\r\n", 1)
    lines = head.decode("iso-8859-1").split("\r\n")
    parts = lines[0].split(" ", 2)
    if len(parts) != 3:
        raise ValueError("malformed HTTP request line")
    method, target, version = parts
    headers: list[tuple[str, str]] = []
    content_length: int | None = None
    is_chunked = False
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            ks, vs = k.strip(), v.strip()
            headers.append((ks, vs))
            lk = ks.lower()
            if lk == "content-length":
                if content_length is not None:
                    raise ValueError("duplicate Content-Length header")
                content_length = int(vs)
            elif lk == "transfer-encoding":
                if "chunked" in vs.lower() and allow_chunked_for_peer:
                    is_chunked = True
                else:
                    raise ValueError("Transfer-Encoding is not allowed")

    if is_chunked and content_length is not None:
        raise ValueError("both Transfer-Encoding and Content-Length present")

    if is_chunked:
        body, trailing = _read_chunked_body(conn, rest)
    else:
        cl = content_length or 0
        body = rest
        while len(body) < cl:
            chunk = conn.recv(min(65536, cl - len(body)))
            if not chunk:
                raise ValueError("unexpected EOF reading request body")
            body += chunk
        trailing = body[cl:]
        body = body[:cl]

    if trailing:
        raise ValueError("pipelined or trailing bytes after HTTP request are not allowed")
    return method, target, version, headers, body


def _read_http_response_head(
    up: socket.socket,
) -> tuple[int, str, list[tuple[str, str]], bytes]:
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = up.recv(65536)
        if not chunk:
            raise ValueError("upstream closed before sending HTTP response headers")
        buf += chunk
        if len(buf) > 1024 * 1024:
            raise ValueError("upstream response headers too large")
    head, rest = buf.split(b"\r\n\r\n", 1)
    lines = head.decode("iso-8859-1").split("\r\n")
    status_line = lines[0]
    status_parts = status_line.split(" ", 2)
    status = int(status_parts[1])
    headers: list[tuple[str, str]] = []
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers.append((k.strip(), v.strip()))
    return status, status_line, headers, rest


def _parse_response_framing(headers: list[tuple[str, str]]) -> tuple[int | None, bool]:
    content_length: int | None = None
    chunked = False
    for k, v in headers:
        lk = k.lower()
        if lk == "content-length":
            content_length = int(v)
        elif lk == "transfer-encoding" and "chunked" in v.lower():
            chunked = True
    return content_length, chunked


def _read_full_http_response(up: socket.socket) -> tuple[int, list[tuple[str, str]], bytes]:
    """Read a complete non-upgraded HTTP response respecting Content-Length or chunked framing."""
    status, _status_line, headers, rest = _read_http_response_head(up)
    if status in (204, 304) or (100 <= status < 200):
        return status, headers, b""
    content_length, chunked = _parse_response_framing(headers)
    if chunked:
        body, _ = _read_chunked_body(up, rest)
        return status, headers, body
    if content_length is not None:
        buf = rest
        while len(buf) < content_length:
            part = up.recv(min(65536, content_length - len(buf)))
            if not part:
                break
            buf += part
        return status, headers, buf[:content_length]
    buf = rest
    while True:
        part = up.recv(65536)
        if not part:
            break
        buf += part
    return status, headers, buf


def _format_response_headers(
    status_line: str, headers: list[tuple[str, str]], *, force_close: bool = True
) -> bytes:
    lines = [status_line]
    for k, v in headers:
        if force_close and k.lower() in ("connection", "keep-alive"):
            continue
        lines.append(f"{k}: {v}")
    if force_close:
        lines.append("Connection: close")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("iso-8859-1")


def _stream_chunked_response(client: socket.socket, up: socket.socket, initial: bytes) -> None:
    """Forward raw HTTP/1.1 chunks immediately as they arrive until the 0-length terminator."""
    buf = initial
    while True:
        while b"\r\n" not in buf:
            part = up.recv(65536)
            if not part:
                if buf:
                    client.sendall(buf)
                return
            buf += part
        idx = buf.index(b"\r\n")
        size_line = buf[:idx]
        size = int(size_line.split(b";", 1)[0].strip(), 16)
        header_end = idx + 2
        if size == 0:
            # Forward final chunk and trailer terminator.
            rest = buf[header_end:]
            while b"\r\n" not in rest and rest != b"":
                part = up.recv(65536)
                if not part:
                    break
                rest += part
            if rest == b"":
                part = up.recv(65536)
                rest += part
            client.sendall(buf[:header_end] + rest)
            return
        need = header_end + size + 2
        while len(buf) < need:
            # Flush complete bytes? Send once the chunk is complete or stream large chunks immediately.
            part = up.recv(min(65536, need - len(buf)))
            if not part:
                client.sendall(buf)
                return
            buf += part
        client.sendall(buf[:need])
        buf = buf[need:]


def _stream_upstream_response(client: socket.socket, up: socket.socket) -> None:
    """Stream a single non-upgraded upstream HTTP response to client without reading from client."""
    status, status_line, headers, rest = _read_http_response_head(up)
    client.sendall(_format_response_headers(status_line, headers, force_close=True))
    if status in (204, 304) or (100 <= status < 200):
        return
    content_length, chunked = _parse_response_framing(headers)
    if chunked:
        _stream_chunked_response(client, up, rest)
        return
    if content_length is not None:
        sent = 0
        if rest:
            chunk = rest[:content_length]
            client.sendall(chunk)
            sent += len(chunk)
        while sent < content_length:
            part = up.recv(min(65536, content_length - sent))
            if not part:
                break
            client.sendall(part)
            sent += len(part)
        return
    if rest:
        client.sendall(rest)
    while True:
        part = up.recv(65536)
        if not part:
            break
        client.sendall(part)


def _send_json_error(conn: socket.socket, status: int, reason: str, message: str) -> None:
    payload = json.dumps({"message": message}).encode("utf-8")
    resp = (
        f"HTTP/1.1 {status} {reason}\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(payload)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii") + payload
    conn.sendall(resp)


def _relay_bidirectional(client: socket.socket, upstream: socket.socket) -> None:
    """Relay upgraded stream bytes in both directions with half-close support and no idle timeout."""
    sockets = [client, upstream]
    while sockets:
        readable, _, _ = select.select(sockets, [], [])
        for src in readable:
            dst = upstream if src is client else client
            try:
                data = src.recv(65536)
            except OSError:
                return
            if not data:
                try:
                    dst.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
                sockets.remove(src)
                continue
            try:
                dst.sendall(data)
            except OSError:
                return


class ThreadingUnixStreamServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def make_handler(
    upstream_socket: str,
    allowed_bind_paths: tuple[str, ...],
    allowed_ro_files: tuple[str, ...] = (),
    state_roots: tuple[str, ...] = (),
    staging_dir: str = "",
    allowed_images: tuple[str, ...] = (),
    required_slice: str = "",
    ownership: OwnershipStore | None = None,
    builder_uids: frozenset[int] = frozenset(),
    peer_uid_override: int | None = None,
):
    store = ownership if ownership is not None else OwnershipStore()

    class ProxyHandler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            peer_uid = (
                peer_uid_override if peer_uid_override is not None else get_peer_uid(self.request)
            )
            if peer_uid is None:
                _send_json_error(
                    self.request, 403, "Forbidden", "cannot determine peer UID on Unix socket"
                )
                return

            try:
                parsed = _read_http_request(
                    self.request, allow_chunked_for_peer=(peer_uid in builder_uids)
                )
                if parsed is None:
                    return
                method, target, version, headers, body = parsed
            except Exception as exc:
                _send_json_error(self.request, 400, "Bad Request", str(exc))
                return

            fwd_body, err = check_request(
                method,
                target,
                body,
                allowed_bind_paths=allowed_bind_paths,
                allowed_ro_files=allowed_ro_files,
                state_roots=state_roots,
                staging_dir=staging_dir,
                allowed_images=allowed_images,
                required_slice=required_slice,
                peer_uid=peer_uid,
                ownership=store,
                builder_uids=builder_uids,
                upstream_socket=upstream_socket,
            )
            if err is not None:
                _send_json_error(self.request, 403, "Forbidden", err)
                return

            route = strip_api_version(target)
            is_upgrade_route = (method == "POST" and route.endswith("/attach")) or (
                peer_uid in builder_uids and method == "POST" and route in ("/session", "/grpc")
            )
            has_upgrade_hdr = any(k.lower() == "upgrade" for k, _ in headers)
            want_upgrade = is_upgrade_route and has_upgrade_hdr

            up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                up.connect(upstream_socket)
                out_lines = [f"{method} {target} {version}"]
                for k, v in headers:
                    lk = k.lower()
                    if lk in (
                        "content-length",
                        "transfer-encoding",
                        "host",
                        "connection",
                        "keep-alive",
                        "proxy-connection",
                    ):
                        continue
                    if lk == "upgrade" and not want_upgrade:
                        continue
                    out_lines.append(f"{k}: {v}")
                out_lines.append("Host: docker")
                if want_upgrade:
                    out_lines.append("Connection: Upgrade")
                else:
                    out_lines.append("Connection: close")
                if fwd_body or method in ("POST", "PUT"):
                    out_lines.append(f"Content-Length: {len(fwd_body)}")
                raw_req = ("\r\n".join(out_lines) + "\r\n\r\n").encode("iso-8859-1") + fwd_body
                up.sendall(raw_req)

                # Creation calls: read response by Content-Length/chunked and record ownership ONLY on 201.
                if method == "POST" and route in ("/containers/create", "/networks/create"):
                    status, resp_headers, resp_body = _read_full_http_response(up)
                    reason = "Created" if status == 201 else "Response"
                    out_hdrs = [
                        (k, v)
                        for k, v in resp_headers
                        if k.lower()
                        not in ("content-length", "transfer-encoding", "connection", "keep-alive")
                    ]
                    out_hdrs.append(("Content-Length", str(len(resp_body))))
                    self.request.sendall(
                        _format_response_headers(
                            f"HTTP/1.1 {status} {reason}", out_hdrs, force_close=True
                        )
                        + resp_body
                    )
                    if status == 201:
                        try:
                            info = json.loads(resp_body.decode("utf-8"))
                            obj_id = str(info.get("Id") or "")
                            if route == "/containers/create":
                                name = urllib.parse.parse_qs(
                                    urllib.parse.urlsplit(target).query
                                ).get("name", [""])[0]
                                store.record_container(obj_id, peer_uid)
                                if name:
                                    store.record_container(name, peer_uid)
                            else:
                                req_name = str(
                                    json.loads(fwd_body.decode("utf-8")).get("Name") or ""
                                )
                                store.record_network(obj_id, peer_uid, req_name)
                        except Exception:
                            pass
                    return

                # Upgraded streams (/attach, or /session /grpc for builder): relay client bytes ONLY after 101.
                if want_upgrade:
                    status, status_line, resp_headers, rest = _read_http_response_head(up)
                    if status == 101:
                        self.request.sendall(
                            _format_response_headers(status_line, resp_headers, force_close=False)
                            + rest
                        )
                        _relay_bidirectional(self.request, up)
                        return
                    # Non-101 response to an upgrade request: do not relay client bytes.
                    self.request.sendall(
                        _format_response_headers(status_line, resp_headers, force_close=True)
                    )
                    content_length, chunked = _parse_response_framing(resp_headers)
                    if chunked:
                        _stream_chunked_response(self.request, up, rest)
                    elif content_length is not None:
                        sent = len(rest[:content_length])
                        if sent:
                            self.request.sendall(rest[:content_length])
                        while sent < content_length:
                            part = up.recv(min(65536, content_length - sent))
                            if not part:
                                break
                            self.request.sendall(part)
                            sent += len(part)
                    else:
                        if rest:
                            self.request.sendall(rest)
                        while True:
                            part = up.recv(65536)
                            if not part:
                                break
                            self.request.sendall(part)
                    return

                # Every other allowed call (/wait, /logs, /info, /_ping, /start, /build, /push):
                # stream upstream response immediately to client; never forward further client bytes.
                _stream_upstream_response(self.request, up)
            except Exception as exc:
                try:
                    _send_json_error(
                        self.request, 502, "Bad Gateway", f"upstream docker error: {exc}"
                    )
                except OSError:
                    pass
            finally:
                up.close()

    return ProxyHandler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Filtered Docker Unix socket proxy for CI runners")
    parser.add_argument("--listen", required=True, help="Unix socket path to listen on")
    parser.add_argument("--upstream", default="/var/run/docker.sock", help="Upstream Docker socket")
    parser.add_argument("--group", default="ci-docker", help="Group owning the listening socket")
    parser.add_argument("--allowed-bind-path", action="append", default=[])
    parser.add_argument("--allowed-ro-file", action="append", default=[])
    parser.add_argument("--state-root", action="append", default=[])
    parser.add_argument("--staging-dir", default="/run/crewship-ci-docker-proxy/staged")
    parser.add_argument("--allowed-image", action="append", default=[])
    parser.add_argument("--required-slice", default="")
    parser.add_argument("--builder-user", action="append", default=[])
    args = parser.parse_args(argv)

    builder_uids: set[int] = set()
    for uname in args.builder_user:
        try:
            builder_uids.add(pwd.getpwnam(uname).pw_uid)
        except KeyError:
            print(f"ci-docker-proxy: warning: builder user {uname!r} not found", file=sys.stderr)

    os.makedirs(os.path.dirname(args.listen), mode=0o755, exist_ok=True)
    os.makedirs(args.staging_dir, mode=0o755, exist_ok=True)
    if os.path.exists(args.listen):
        os.unlink(args.listen)

    server = ThreadingUnixStreamServer(
        args.listen,
        make_handler(
            args.upstream,
            allowed_bind_paths=tuple(args.allowed_bind_path),
            allowed_ro_files=tuple(args.allowed_ro_file),
            state_roots=tuple(args.state_root),
            staging_dir=args.staging_dir,
            allowed_images=tuple(args.allowed_image),
            required_slice=args.required_slice,
            builder_uids=frozenset(builder_uids),
        ),
    )
    if args.group:
        try:
            gid = grp.getgrnam(args.group).gr_gid
            os.chown(args.listen, 0, gid)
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
