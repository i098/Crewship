"""Dia cookie sync: offered only after `ssh mac`, off unless accepted, idempotent when on."""

import importlib.machinery
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]
SPEC = importlib.util.spec_from_file_location("ship_dia", ROOT / "scripts/ship.py")
ship = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ship)
CONFIG = Path("/host.yml")


def _offer_config(tmp_path, **mac_ssh):
    return {
        "crewship": {
            "user": ship.pwd.getpwuid(ship.os.getuid()).pw_name,
            "home": str(tmp_path),
            "workspace": str(tmp_path),
            "mac_ssh": {"host": "mac.example", "user": "operator", **mac_ssh},
        }
    }


def _offer(monkeypatch, document, tty, ssh_ok=True):
    runs = []
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(ship.sys, "stdin", types.SimpleNamespace(isatty=lambda: tty))
    monkeypatch.setattr(ship, "host_environment", lambda config: {})
    monkeypatch.setattr(ship, "omp_signed_in", lambda environment: True)
    monkeypatch.setattr(
        ship.subprocess,
        "run",
        lambda argv, **kw: runs.append(argv) or types.SimpleNamespace(returncode=0 if argv[0] != "ssh" or ssh_ok else 255),
    )
    return runs, ship.dia_cookies_offer(document, CONFIG)


def test_offer_is_made_once_with_its_own_marker_even_after_new_host_questions(tmp_path, monkeypatch):
    document = _offer_config(tmp_path)
    done = tmp_path / ".local/share/crewship"
    done.mkdir(parents=True)
    (done / "new-host-questions-done").touch()
    runs, _ = _offer(monkeypatch, document, tty=True)
    assert [str(r[0]) for r in runs] == ["ssh", str(tmp_path / ".local/bin/omp")]
    assert (done / "dia-cookies-offer-done").exists()
    runs, _ = _offer(monkeypatch, document, tty=True)
    assert runs == []


@pytest.mark.parametrize("mac_ssh", [{"dia_cookies": True}, {"dia_cookies": False}])
def test_no_offer_once_answered(tmp_path, monkeypatch, mac_ssh):
    runs, _ = _offer(monkeypatch, _offer_config(tmp_path, **mac_ssh), tty=True)
    assert runs == []


def test_no_offer_without_ssh_mac(tmp_path, monkeypatch):
    document = _offer_config(tmp_path)
    del document["crewship"]["mac_ssh"]
    runs, _ = _offer(monkeypatch, document, tty=True)
    assert runs == []


def test_failed_ssh_skips_omp_and_keeps_offer_pending(tmp_path, monkeypatch):
    runs, _ = _offer(monkeypatch, _offer_config(tmp_path), tty=True, ssh_ok=False)
    assert [r[0] for r in runs] == ["ssh"]
    assert not (tmp_path / ".local/share/crewship/dia-cookies-offer-done").exists()


def test_non_interactive_run_prints_hint_and_keeps_offer_pending(tmp_path, monkeypatch, capsys):
    runs, _ = _offer(monkeypatch, _offer_config(tmp_path), tty=False)
    assert runs == []
    assert "mac_ssh.dia_cookies" in capsys.readouterr().out
    assert not (tmp_path / ".local/share/crewship/dia-cookies-offer-done").exists()


def _refresh(tmp_path, ssh_body, umask=0o022, agent=None):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "fleet-browser").write_text(f"#!/bin/sh\necho \"$@\" >> {tmp_path}/notices\n")
    (bin_dir / "fleet-browser").chmod(0o755)
    (bin_dir / "ssh").write_text(f"#!/bin/sh\ncat >/dev/null\n{ssh_body}\n")
    (bin_dir / "ssh").chmod(0o755)
    env = {**os.environ, "HOME": str(tmp_path), "PATH": f"{bin_dir}:{os.environ['PATH']}", "DIA_COOKIES_DIR": str(tmp_path / "store" / "dia")}
    env.pop("FLEET_BROWSER_AGENT", None)
    if agent:
        env["FLEET_BROWSER_AGENT"] = agent
    return subprocess.run(
        [sys.executable, str(ROOT / "tools/dia-cookies/dia-cookies"), "refresh"],
        env=env, capture_output=True, preexec_fn=lambda: os.umask(umask),
    )


PROFILE = {"name": "Work", "cookies": [{"name": "a", "value": "v", "domain": ".x.com", "path": "/", "expires": -1, "secure": True, "httpOnly": False}]}


def test_refresh_exit_codes_separate_stale_profile_from_failure(tmp_path):
    stale = json.dumps({"profiles": {"P1": PROFILE}, "unread": {"P2": "Home"}})
    result = _refresh(tmp_path, f"echo '{stale}'")
    assert result.returncode == 3
    assert (tmp_path / "store/dia").stat().st_mode & 0o777 == 0o700
    assert _refresh(tmp_path, "echo boom >&2; exit 255").returncode == 1
    assert _refresh(tmp_path, "true").returncode == 1
    ok = json.dumps({"profiles": {"P1": PROFILE}, "unread": {}})
    assert _refresh(tmp_path, f"echo '{ok}'").returncode == 0


def test_unit_tolerates_only_the_stale_exit_code_not_a_failed_read(tmp_path):
    unit = (ROOT / "blueprint/ansible/templates/dia-cookies.service.j2").read_text()
    tolerated = {int(c) for c in re.search(r"^SuccessExitStatus=(.*)$", unit, re.M).group(1).split()}
    stale = json.dumps({"profiles": {"P1": PROFILE}, "unread": {"P2": "Home"}})
    assert _refresh(tmp_path, f"echo '{stale}'").returncode in tolerated
    assert _refresh(tmp_path, "echo boom >&2; exit 255").returncode not in tolerated


def test_debug_port_404_names_the_cause(tmp_path):
    result = _refresh(tmp_path, "echo 'urllib.error.HTTPError: HTTP Error 404: Not Found' >&2; exit 1")
    assert result.returncode == 1
    assert b"--remote-debugging-port=9222" in result.stderr and b"local.dia-debug" in result.stderr


def test_dia_notice_only_for_an_agent_not_the_timer(tmp_path):
    ok = json.dumps({"profiles": {"P1": PROFILE}, "unread": {}})
    assert _refresh(tmp_path, f"echo '{ok}'").returncode == 0
    time.sleep(0.5)
    assert not (tmp_path / "notices").exists()
    assert _refresh(tmp_path, f"echo '{ok}'", agent="builder").returncode == 0
    for _ in range(50):
        if (tmp_path / "notices").exists():
            break
        time.sleep(0.1)
    assert (tmp_path / "notices").read_text() == "notice dia\n"


def test_get_requires_explicit_output(tmp_path):
    env = {**os.environ, "HOME": str(tmp_path), "DIA_COOKIES_DIR": str(tmp_path / "store")}
    result = subprocess.run([sys.executable, str(ROOT / "tools/dia-cookies/dia-cookies"), "get", "work"], env=env, capture_output=True)
    assert result.returncode == 2 and b"--output" in result.stderr


def _import_fleet(tmp_path, monkeypatch, argv, jar=None):
    loader = importlib.machinery.SourceFileLoader("dia_cookies_tool", str(ROOT / "tools/dia-cookies/dia-cookies"))
    tool = types.ModuleType(loader.name)
    loader.exec_module(tool)
    fernet = tool.Fernet(tool.Fernet.generate_key())
    cookie = lambda domain, name, value: {  # noqa: E731
        "name": name, "value": value, "domain": domain, "path": "/", "expires": -1,
        "secure": True, "httpOnly": False, "sameSite": None,
    }
    store = tmp_path / "store/work"
    store.mkdir(parents=True)
    cookies = [cookie(".a.example", "sid", "fake-a"), cookie("b.example", "sid", "fake-b"), cookie(".google.com", "SID", "fake-g")]
    (store / "cookies.enc").write_bytes(fernet.encrypt(json.dumps(cookies).encode()))
    fleet_jar = tmp_path / "fleet/cookies.json"
    if jar is not None:
        fleet_jar.parent.mkdir()
        fleet_jar.write_text(json.dumps(jar))
    runs = []
    monkeypatch.setattr(tool, "STORE", tmp_path / "store")
    monkeypatch.setattr(tool, "FLEET_JAR", fleet_jar)
    monkeypatch.setattr(tool, "fernet", lambda: fernet)
    monkeypatch.setattr(tool.subprocess, "run", lambda argv, **kw: runs.append(argv))
    monkeypatch.setattr(sys, "argv", ["dia-cookies", "import-fleet", *argv])
    return tool, fleet_jar, runs


def test_import_fleet_needs_a_domain_and_writes_nothing(tmp_path, monkeypatch):
    tool, fleet_jar, runs = _import_fleet(tmp_path, monkeypatch, ["work"])
    with pytest.raises(SystemExit) as stop:
        tool.main()
    assert stop.value.code != 0 and "--domain" in str(stop.value.code)
    assert not fleet_jar.exists() and runs == []


def test_import_fleet_merges_one_site_without_google_and_syncs(tmp_path, monkeypatch):
    tool, fleet_jar, runs = _import_fleet(tmp_path, monkeypatch, ["work", "--domain", "a.example"])
    with pytest.raises(SystemExit) as stop:
        tool.main()
    assert stop.value.code == 0
    jar = json.loads(fleet_jar.read_text())
    assert list(jar) == ["a.example|/|sid"]
    assert "sameSite" not in jar["a.example|/|sid"] and jar["a.example|/|sid"]["value"] == "fake-a"
    assert fleet_jar.stat().st_mode & 0o777 == 0o600
    assert runs == [["fleet-browser", "sync"]]


def test_import_fleet_keeps_other_jar_entries(tmp_path, monkeypatch):
    other = {"name": "x", "value": "fake-x", "domain": "c.example", "path": "/"}
    tool, fleet_jar, _ = _import_fleet(tmp_path, monkeypatch, ["work", "--domain", "b.example"], jar={"c.example|/|x": other})
    with pytest.raises(SystemExit):
        tool.main()
    assert json.loads(fleet_jar.read_text()).keys() == {"c.example|/|x", "b.example|/|sid"}


def _apply(tmp_path, home, enabled):
    if not (tmp_path / "templates").exists():
        (tmp_path / "templates").symlink_to(ROOT / "blueprint/ansible/templates")
    playbook = tmp_path / "playbook.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "handlers": [
                        {"name": "reload", "ansible.builtin.debug": {"msg": "reload"}, "listen": "reload user systemd"}
                    ],
                    "tasks": [
                        {
                            "ansible.builtin.import_tasks": str(ROOT / "blueprint/ansible/tasks/dia_cookies.yml"),
                            "when": "crewship_cfg.mac_ssh.dia_cookies | default(false) | bool",
                        }
                    ],
                }
            ]
        )
    )
    mac_ssh = {"host": "mac.example", "user": "operator", **({"dia_cookies": True} if enabled else {})}
    variables = {
        "crewship_cfg": {"user": "coder", "home": str(home), "mac_ssh": mac_ssh},
        "crewship_repo": str(ROOT),
        "crewship_dia_cookies_bin": str(home / ".local/bin/dia-cookies"),
        "crewship_user_units": str(home / ".config/systemd/user"),
        "crewship_manage_services": False,
    }
    (home / ".local/bin").mkdir(parents=True, exist_ok=True)
    (home / ".config/systemd/user").mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [str(Path(sys.executable).parent / "ansible-playbook"), "-i", "localhost,", str(playbook),
         "--extra-vars", json.dumps(variables)],
        cwd=tmp_path, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_declining_installs_nothing(tmp_path):
    home = tmp_path / "home"
    _apply(tmp_path, home, enabled=False)
    assert not (home / ".local/bin/dia-cookies").exists()
    assert not list((home / ".config/systemd/user").iterdir())


def test_accepting_installs_script_and_timer_idempotently(tmp_path):
    home = tmp_path / "home"
    _apply(tmp_path, home, enabled=True)
    units = home / ".config/systemd/user"
    script = home / ".local/bin/dia-cookies"
    assert script.stat().st_mode & 0o777 == 0o755
    assert (units / "timers.target.wants/dia-cookies.timer").is_symlink()
    service = (units / "dia-cookies.service").read_text()
    assert f"ExecStart={script} refresh" in service and "UMask=0077" in service
    assert "OnUnitActiveSec=30min" in (units / "dia-cookies.timer").read_text()
    assert "changed=0" in _apply(tmp_path, home, enabled=True)
