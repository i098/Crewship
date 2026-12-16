#!/usr/bin/env python3
"""Root-owned Unix-socket filter in front of /var/run/docker.sock for CI runners.

Allows only the container, image-inspect, and DinD bridge-network calls that
runner-up and runner-up-docker make. Refuses privileged containers, host
namespaces, dangerous capabilities, devices, and bind mounts outside the
configured allowed bind roots (such as the shared CI build cache).
"""

import argparse
import grp
import http.client
import json
import os
import posixpath
import re
import socket
import socketserver
import sys
import urllib.parse

VERSION_PREFIX_RE = re.compile(r"^/v\d+\.\d+(?=/|$)")

ALLOWED_ROUTES = (
    ("GET", re.compile(r"^/_ping$")),
    ("GET", re.compile(r"^/version$")),
    ("GET", re.compile(r"^/info$")),
    ("GET", re.compile(r"^/images/[^/]+/json$")),
    ("GET", re.compile(r"^/containers/json$")),
    ("GET", re.compile(r"^/containers/[^/]+/json$")),
    ("GET", re.compile(r"^/containers/[^/]+/logs$")),
    ("POST", re.compile(r"^/containers/create$")),
    ("POST", re.compile(r"^/containers/[^/]+/start$")),
    ("POST", re.compile(r"^/containers/[^/]+/stop$")),
    ("POST", re.compile(r"^/containers/[^/]+/kill$")),
    ("POST", re.compile(r"^/containers/[^/]+/wait$")),
    ("POST", re.compile(r"^/containers/[^/]+/attach$")),
    ("DELETE", re.compile(r"^/containers/[^/]+$")),
    ("POST", re.compile(r"^/networks/create$")),
    ("GET", re.compile(r"^/networks/[^/]+$")),
    ("DELETE", re.compile(r"^/networks/[^/]+$")),
)

FORBIDDEN_CAPS = frozenset(
    {"ALL", "SYS_ADMIN", "SYS_MODULE", "SYS_PTRACE", "DAC_OVERRIDE", "NET_ADMIN", "CAP_SYS_ADMIN"}
)


def strip_api_version(path: str) -> str:
    clean = urllib.parse.urlsplit(path).path
    return VERSION_PREFIX_RE.sub("", clean) or "/"


def is_path_under_roots(host_path: str, allowed_roots: tuple[str, ...]) -> bool:
    if not host_path.startswith("/"):
        return False
    if ".." in host_path.split("/"):
        return False
    norm = posixpath.normpath(host_path)
    for root in allowed_roots:
        norm_root = posixpath.normpath(root)
        if norm == norm_root or norm.startswith(norm_root.rstrip("/") + "/"):
            return True
    return False


def validate_container_create(body: bytes, allowed_roots: tuple[str, ...]) -> str | None:
    """Return an error string if the container create payload violates policy, else None."""
    try:
        payload = json.loads(body.decode("utf-8") if body else "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return "invalid JSON body for container create"
    if not isinstance(payload, dict):
        return "container create body must be a JSON object"

    hc = payload.get("HostConfig") or {}
    if not isinstance(hc, dict):
        return "HostConfig must be a JSON object"

    if hc.get("Privileged"):
        return "privileged containers are forbidden"
    for mode_key in ("NetworkMode", "PidMode", "IpcMode", "UsernsMode", "UTSMode"):
        if str(hc.get(mode_key) or "").lower() == "host":
            return f"{mode_key}=host is forbidden"
    if hc.get("Devices"):
        return "host devices are forbidden"

    for cap in hc.get("CapAdd") or []:
        if (
            str(cap).upper().removeprefix("CAP_") in FORBIDDEN_CAPS
            or str(cap).upper() in FORBIDDEN_CAPS
        ):
            return f"capability {cap} is forbidden"
    for opt in hc.get("SecurityOpt") or []:
        if "unconfined" in str(opt).lower():
            return f"security option {opt} is forbidden"

    for bind in hc.get("Binds") or []:
        src = str(bind).split(":", 1)[0]
        if not is_path_under_roots(src, allowed_roots):
            return f"bind mount source outside allowed roots: {src}"

    for mount in hc.get("Mounts") or []:
        if isinstance(mount, dict) and str(mount.get("Type") or "").lower() == "bind":
            src = str(mount.get("Source") or "")
            if not is_path_under_roots(src, allowed_roots):
                return f"bind mount source outside allowed roots: {src}"

    return None


def check_request(
    method: str, target: str, body: bytes, allowed_roots: tuple[str, ...]
) -> str | None:
    """Return an error message if the request is denied, or None if allowed."""
    route = strip_api_version(target)
    if not any(m == method and pat.match(route) for m, pat in ALLOWED_ROUTES):
        return f"Docker API endpoint not allowed for CI: {method} {route}"
    if method == "POST" and route == "/containers/create":
        return validate_container_create(body, allowed_roots)
    return None


class UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, unix_socket: str, timeout: float = 120.0):
        super().__init__("localhost", timeout=timeout)
        self._unix_socket = unix_socket

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._unix_socket)
        self.sock = sock


def _read_http_request(conn: socket.socket) -> tuple[str, str, str, dict[str, str], bytes] | None:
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
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    length = int(headers.get("content-length", "0"))
    body = rest
    while len(body) < length:
        chunk = conn.recv(min(65536, length - len(body)))
        if not chunk:
            break
        body += chunk
    return method, target, version, headers, body[:length]


def _send_json_error(conn: socket.socket, status: int, reason: str, message: str) -> None:
    payload = json.dumps({"message": message}).encode("utf-8")
    resp = (
        f"HTTP/1.1 {status} {reason}\r\n"
        "Content-Type: application/json\r\n"
        f"Content-Length: {len(payload)}\r\n"
        "Connection: close\r\n\r\n"
    ).encode("ascii") + payload
    conn.sendall(resp)


class ThreadingUnixStreamServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def make_handler(upstream_socket: str, allowed_roots: tuple[str, ...]):
    class ProxyHandler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            try:
                parsed = _read_http_request(self.request)
                if parsed is None:
                    return
                method, target, _version, headers, body = parsed
            except Exception as exc:
                _send_json_error(self.request, 400, "Bad Request", str(exc))
                return

            err = check_request(method, target, body, allowed_roots)
            if err is not None:
                _send_json_error(self.request, 403, "Forbidden", err)
                return

            try:
                up = UnixHTTPConnection(upstream_socket)
                fwd_headers = {k: v for k, v in headers.items() if k not in ("host", "connection")}
                fwd_headers["host"] = "docker"
                up.request(method, target, body=body if body else None, headers=fwd_headers)
                resp = up.getresponse()
                data = resp.read()
                out_headers = [
                    f"HTTP/1.1 {resp.status} {resp.reason}",
                    f"Content-Length: {len(data)}",
                    "Connection: close",
                ]
                ct = resp.getheader("Content-Type")
                if ct:
                    out_headers.append(f"Content-Type: {ct}")
                self.request.sendall(("\r\n".join(out_headers) + "\r\n\r\n").encode("ascii") + data)
                up.close()
            except Exception as exc:
                _send_json_error(self.request, 502, "Bad Gateway", f"upstream docker error: {exc}")

    return ProxyHandler


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Filtered Docker Unix socket proxy for CI runners")
    parser.add_argument("--listen", required=True, help="Unix socket path to listen on")
    parser.add_argument("--upstream", default="/var/run/docker.sock", help="Upstream Docker socket")
    parser.add_argument("--group", default="ci-docker", help="Group owning the listening socket")
    parser.add_argument(
        "--allowed-bind-root",
        action="append",
        default=[],
        help="Host directory prefix allowed for container bind mounts (repeatable)",
    )
    args = parser.parse_args(argv)

    os.makedirs(os.path.dirname(args.listen), mode=0o755, exist_ok=True)
    if os.path.exists(args.listen):
        os.unlink(args.listen)

    allowed_roots = tuple(args.allowed_bind_root)
    server = ThreadingUnixStreamServer(args.listen, make_handler(args.upstream, allowed_roots))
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
