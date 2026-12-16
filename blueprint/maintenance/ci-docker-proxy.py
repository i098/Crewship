#!/usr/bin/env python3
"""Root-owned Unix-socket filter in front of /var/run/docker.sock for CI runners.

Enforces a strict allowlist:
- Rebuilds POST /containers/create from only allowlisted fields, rejecting unknown,
  duplicate, or case-colliding keys (Docker's Go JSON decoder is case-insensitive).
- Resolves symlinks (realpath) before checking bind sources against allowed bind roots
  and allowed read-only single files (runner-up binary and per-repo fork-guard.sh).
- Tracks container and network ownership by Unix socket peer UID (SO_PEERCRED) so no
  CI user can inspect, attach to, kill, or remove another account's containers.
- Streams HTTP responses and upgraded bidirectional streams (attach/wait) immediately
  in both directions without buffering or timing out active jobs.
"""

import argparse
import grp
import json
import os
import posixpath
import re
import select
import socket
import socketserver
import struct
import sys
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

# Exact top-level and HostConfig fields that runner-up 0.1.13 and runner-up-docker send.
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

ALLOWED_RUNTIMES = frozenset({"", "runc", "sysbox-runc"})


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


def _resolve_host_path(host_path: str) -> str | None:
    if not host_path.startswith("/"):
        return None
    if ".." in host_path.split("/"):
        return None
    norm = posixpath.normpath(host_path)
    # Resolve symlinks on the real filesystem when the path exists so cache symlinks cannot escape.
    real = os.path.realpath(norm)
    return real


def is_bind_allowed(
    bind_spec: str,
    allowed_roots: tuple[str, ...],
    allowed_ro_files: tuple[str, ...],
    allowed_ro_basenames: tuple[str, ...] = ("fork-guard.sh",),
    state_roots: tuple[str, ...] = (),
) -> tuple[bool, str]:
    parts = bind_spec.split(":")
    if len(parts) < 2:
        return False, f"invalid bind syntax: {bind_spec}"
    src = parts[0]
    mode = parts[2] if len(parts) >= 3 else "rw"
    mode_tokens = set(mode.split(",")) if mode else {"rw"}
    is_ro = "ro" in mode_tokens and "rw" not in mode_tokens

    real_src = _resolve_host_path(src)
    if real_src is None:
        return False, f"invalid bind mount source: {src}"

    for root in allowed_roots:
        real_root = os.path.realpath(posixpath.normpath(root))
        if real_src == real_root or real_src.startswith(real_root.rstrip("/") + "/"):
            return True, ""

    if is_ro:
        for rf in allowed_ro_files:
            if real_src == os.path.realpath(posixpath.normpath(rf)):
                return True, ""
        base = posixpath.basename(real_src)
        if base in allowed_ro_basenames:
            for sroot in state_roots:
                real_sroot = os.path.realpath(posixpath.normpath(sroot))
                if real_src.startswith(real_sroot.rstrip("/") + "/"):
                    return True, ""

    return False, f"bind mount source outside allowed roots: {src}"


def rebuild_container_create(
    body: bytes,
    allowed_roots: tuple[str, ...],
    allowed_ro_files: tuple[str, ...] = (),
    state_roots: tuple[str, ...] = (),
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

    unknown_top = set(payload.keys()) - ALLOWED_TOP_KEYS
    if unknown_top:
        return None, f"forbidden container create fields: {', '.join(sorted(unknown_top))}"

    image = str(payload.get("Image") or "")
    if allowed_images and image not in allowed_images:
        return None, f"container image not allowed for CI: {image}"

    rebuilt = {k: payload[k] for k in payload if k != "HostConfig"}

    hc_raw = payload.get("HostConfig")
    if hc_raw is not None:
        if not isinstance(hc_raw, dict):
            return None, "HostConfig must be a JSON object"
        unknown_hc = set(hc_raw.keys()) - ALLOWED_HOST_CONFIG_KEYS
        if unknown_hc:
            return None, f"forbidden HostConfig fields: {', '.join(sorted(unknown_hc))}"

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

        for bind in hc_raw.get("Binds") or []:
            ok, reason = is_bind_allowed(
                str(bind),
                allowed_roots=allowed_roots,
                allowed_ro_files=allowed_ro_files,
                state_roots=state_roots,
            )
            if not ok:
                return None, reason

        rebuilt_hc = {k: hc_raw[k] for k in hc_raw}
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
        if uid is None or uid == 0:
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
        if uid is None or uid == 0:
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


def check_request(
    method: str,
    target: str,
    body: bytes,
    allowed_roots: tuple[str, ...],
    allowed_ro_files: tuple[str, ...] = (),
    state_roots: tuple[str, ...] = (),
    allowed_images: tuple[str, ...] = (),
    required_slice: str = "",
    peer_uid: int | None = None,
    ownership: OwnershipStore | None = None,
) -> tuple[bytes, str | None]:
    """Validate request and return (forwarded_body, error_or_None)."""
    route = strip_api_version(target)
    matched = None
    for m, pat in ALLOWED_ROUTES:
        if m == method:
            res = pat.match(route)
            if res:
                matched = res
                break
    if matched is None:
        return b"", f"Docker API endpoint not allowed for CI: {method} {route}"

    groups = matched.groupdict()
    if ownership is not None:
        if "cid" in groups and not ownership.owns_container(groups["cid"], peer_uid):
            return b"", f"container {groups['cid']} is not owned by this CI account"
        if "nid" in groups and not ownership.owns_network(groups["nid"], peer_uid):
            return b"", f"network {groups['nid']} is not owned by this CI account"

    if method == "POST" and route == "/containers/create":
        owned_nets = ownership.networks_for(peer_uid) if ownership is not None else None
        rebuilt, err = rebuild_container_create(
            body,
            allowed_roots=allowed_roots,
            allowed_ro_files=allowed_ro_files,
            state_roots=state_roots,
            allowed_images=allowed_images,
            required_slice=required_slice,
            peer_uid=peer_uid,
            owned_networks=owned_nets,
        )
        if err is not None or rebuilt is None:
            return b"", err or "invalid container create request"
        return rebuilt, None

    return body, None


def _read_http_request(
    conn: socket.socket,
) -> tuple[str, str, str, list[tuple[str, str]], bytes, bytes] | None:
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
    method, target, version = lines[0].split(" ", 2)
    headers: list[tuple[str, str]] = []
    content_length = 0
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers.append((k.strip(), v.strip()))
            if k.strip().lower() == "content-length":
                content_length = int(v.strip())
    body = rest
    while len(body) < content_length:
        chunk = conn.recv(min(65536, content_length - len(body)))
        if not chunk:
            break
        body += chunk
    return method, target, version, headers, body[:content_length], body[content_length:]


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
    """Relay bytes in both directions immediately with no idle timeout."""
    sockets = [client, upstream]
    while len(sockets) == 2:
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
                break
            try:
                dst.sendall(data)
            except OSError:
                return


class ThreadingUnixStreamServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def make_handler(
    upstream_socket: str,
    allowed_roots: tuple[str, ...],
    allowed_ro_files: tuple[str, ...] = (),
    state_roots: tuple[str, ...] = (),
    allowed_images: tuple[str, ...] = (),
    required_slice: str = "",
    ownership: OwnershipStore | None = None,
):
    store = ownership if ownership is not None else OwnershipStore()

    class ProxyHandler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            peer_uid = get_peer_uid(self.request)
            try:
                parsed = _read_http_request(self.request)
                if parsed is None:
                    return
                method, target, version, headers, body, trailing = parsed
            except Exception as exc:
                _send_json_error(self.request, 400, "Bad Request", str(exc))
                return

            fwd_body, err = check_request(
                method,
                target,
                body,
                allowed_roots=allowed_roots,
                allowed_ro_files=allowed_ro_files,
                state_roots=state_roots,
                allowed_images=allowed_images,
                required_slice=required_slice,
                peer_uid=peer_uid,
                ownership=store,
            )
            if err is not None:
                _send_json_error(self.request, 403, "Forbidden", err)
                return

            route = strip_api_version(target)
            up = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                up.connect(upstream_socket)
                out_lines = [f"{method} {target} {version}"]
                for k, v in headers:
                    lk = k.lower()
                    if lk in ("content-length", "host"):
                        continue
                    out_lines.append(f"{k}: {v}")
                out_lines.append("Host: docker")
                if fwd_body:
                    out_lines.append(f"Content-Length: {len(fwd_body)}")
                raw_req = (
                    ("\r\n".join(out_lines) + "\r\n\r\n").encode("iso-8859-1") + fwd_body + trailing
                )
                up.sendall(raw_req)

                # For container/network creation, capture small JSON response to record ownership.
                if method == "POST" and route in ("/containers/create", "/networks/create"):
                    resp_buf = b""
                    while True:
                        chunk = up.recv(65536)
                        if not chunk:
                            break
                        resp_buf += chunk
                        self.request.sendall(chunk)
                    if b"\r\n\r\n" in resp_buf and peer_uid is not None:
                        _, resp_body = resp_buf.split(b"\r\n\r\n", 1)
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
                                req_name = (
                                    str(json.loads(body.decode("utf-8")).get("Name") or "")
                                    if body
                                    else ""
                                )
                                store.record_network(obj_id, peer_uid, req_name)
                        except Exception:
                            pass
                    return

                # Every other allowed call (including /wait, /attach, /logs) streams immediately in both directions.
                _relay_bidirectional(self.request, up)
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
    parser.add_argument("--allowed-bind-root", action="append", default=[])
    parser.add_argument("--allowed-ro-file", action="append", default=[])
    parser.add_argument("--state-root", action="append", default=[])
    parser.add_argument("--allowed-image", action="append", default=[])
    parser.add_argument("--required-slice", default="")
    args = parser.parse_args(argv)

    os.makedirs(os.path.dirname(args.listen), mode=0o755, exist_ok=True)
    if os.path.exists(args.listen):
        os.unlink(args.listen)

    server = ThreadingUnixStreamServer(
        args.listen,
        make_handler(
            args.upstream,
            allowed_roots=tuple(args.allowed_bind_root),
            allowed_ro_files=tuple(args.allowed_ro_file),
            state_roots=tuple(args.state_root),
            allowed_images=tuple(args.allowed_image),
            required_slice=args.required_slice,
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
