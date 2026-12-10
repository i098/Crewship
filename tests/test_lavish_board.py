"""blueprint/maintenance/lavish-board makes the systemd unit the only server before lavish-axi runs."""

import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "blueprint/maintenance/lavish-board"

# The fake unit: `systemctl restart` brings the server up (file `up`), `lavish-axi stop` takes it down.
FAKE_SYSTEMCTL = """#!/bin/sh
shift  # --user
echo "systemctl $*" >> "$FAKE/log"
case "$1" in
  is-active) cat "$FAKE/active" 2>/dev/null || echo inactive ;;
  restart)
    [ -e "$FAKE/unit-broken" ] && { echo "unit failed" >&2; exit 1; }
    echo active > "$FAKE/active"; echo "$CLI_VERSION" > "$FAKE/server-version"; touch "$FAKE/up" ;;
esac
"""
FAKE_CLI = """#!/bin/sh
case "$1" in
  --version) echo "$CLI_VERSION" ;;
  stop) echo "cli stop" >> "$FAKE/log"; rm -f "$FAKE/up" ;;
  *) [ -e "$FAKE/up" ] && echo "cli $* (server up)" >> "$FAKE/log" || echo "cli $* (server DOWN)" >> "$FAKE/log" ;;
esac
"""


class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        fake = Path(os.environ["FAKE"])
        if not (fake / "up").exists():
            self.send_error(503)
            return
        body = {"app": "lavish-axi", "version": (fake / "server-version").read_text().strip()}
        if (fake / "stale").exists():
            body["network_stale"] = True
        data = json.dumps(body).encode()
        self.send_response(200)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def host(tmp_path, monkeypatch):
    fake = tmp_path / "fake"
    bin_dir = tmp_path / "bin"
    fake.mkdir()
    bin_dir.mkdir()
    for name, text in (("systemctl", FAKE_SYSTEMCTL), ("lavish-axi", FAKE_CLI)):
        (bin_dir / name).write_text(text)
        (bin_dir / name).chmod(0o755)
    monkeypatch.setenv("FAKE", str(fake))
    server = HTTPServer(("127.0.0.1", 0), Health)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    env = {
        **os.environ,
        "FAKE": str(fake),
        "CLI_VERSION": "0.1.95",
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "LAVISH_AXI_PORT": str(server.server_port),
    }
    yield fake, env
    server.shutdown()


def run(env, *args):
    return subprocess.run([str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=60)


def log(fake):
    path = fake / "log"
    return path.read_text().splitlines() if path.exists() else []


def serving(fake, version="0.1.95", active="active"):
    (fake / "up").touch()
    (fake / "server-version").write_text(version)
    (fake / "active").write_text(active)


def test_stopped_unit_is_restarted_before_the_cli_runs(host):
    fake, env = host
    assert run(env, "poll", "b.html").returncode == 0
    assert log(fake) == [
        "systemctl reset-failed lavish-axi-server.service",
        "systemctl restart lavish-axi-server.service",
        "cli poll b.html (server up)",
    ]


def test_healthy_managed_server_is_left_alone(host):
    fake, env = host
    serving(fake)
    assert run(env, "b.html").returncode == 0
    assert log(fake) == [
        "systemctl is-active lavish-axi-server.service",
        "cli b.html (server up)",
    ]


def test_server_the_unit_does_not_own_is_replaced_by_the_unit(host):
    fake, env = host
    serving(fake, active="inactive")
    assert run(env, "b.html").returncode == 0
    assert log(fake)[1:] == [
        "cli stop",
        "systemctl reset-failed lavish-axi-server.service",
        "systemctl restart lavish-axi-server.service",
        "cli b.html (server up)",
    ]


def test_server_older_than_the_cli_is_restarted_through_the_unit(host):
    fake, env = host
    serving(fake, version="0.1.87-sketch3")
    assert run(env, "b.html").returncode == 0
    assert "systemctl restart lavish-axi-server.service" in log(fake)
    assert log(fake)[-1] == "cli b.html (server up)"


def test_server_with_stale_network_is_restarted_through_the_unit(host):
    fake, env = host
    serving(fake)
    (fake / "stale").touch()
    assert run(env, "b.html").returncode == 0
    assert "systemctl restart lavish-axi-server.service" in log(fake)


def test_newer_server_is_kept(host):
    fake, env = host
    serving(fake, version="0.1.96")
    assert run(env, "b.html").returncode == 0
    assert not [line for line in log(fake) if line.startswith("systemctl restart")]


def test_unit_that_cannot_start_stops_the_run_before_the_cli(host):
    fake, env = host
    (fake / "unit-broken").touch()
    result = run(env, "b.html")
    assert result.returncode == 1
    assert "lavish-axi-server.service did not come up" in result.stderr
    assert not [line for line in log(fake) if line.startswith("cli")]


def test_unit_own_commands_skip_the_guard(host):
    fake, env = host
    assert run(env, "server", "--port", "1").returncode == 0
    assert log(fake) == ["cli server --port 1 (server DOWN)"]
