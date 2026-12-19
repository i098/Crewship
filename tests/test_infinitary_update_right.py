"""Tests for the Infinitary update-right config, rendered sudoers rule, and schema."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import jsonschema
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())
SCHEMA = json.loads((ROOT / "blueprint/schemas/crewship.schema.json").read_text())
LATEST = {
    "rex": {"version": "1.0.1"},
    "omp": "14.0.0",
    "psutil": {"version": "7.0.0", "sha256": ["0" * 64]},
    "obscura": {
        "version": "1.0.0",
        "assets": {"linux-x86_64": {"url": "https://example.invalid/asset", "sha256": "0" * 64}},
    },
    "voxl": {
        "version": "1.0.0",
        "assets": {"linux-x86_64": {"url": "https://example.invalid/asset", "sha256": "0" * 64}},
    },
}


def _render(tmp_path: Path, overrides: dict) -> Path:
    doc = {
        "user": "crew",
        "home": "/home/crew",
        "workspace": "/home/crew/Dev",
        "data_dir": "",
        **overrides,
    }
    spec = {
        "root": "/",
        "exclude": "/home/crew",
        "profileDefaults": DEFAULT["crewship"]["profiles"],
        "tasks": ["infinitary.yml"],
        "ported": [],
        "vars": {
            "crewship": doc,
            "crewship_repo": str(ROOT),
            "ansible_facts": {
                "architecture": "x86_64",
                "user_id": "crew",
                "processor_vcpus": 8,
                "memtotal_mb": 16384,
                "distribution_release": "noble",
            },
            "ansible_managed": "Crewship managed (Nix)",
            "crewship_group": "crew",
            "crewship_user_uid": "1000",
            "crewship_account_ready": True,
            "crewship_retired_found": {"existing": []},
            "crewship_latest": LATEST,
        },
    }
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    out = tmp_path / "out"
    subprocess.run(
        [sys.executable, str(ROOT / "nix/render.py"), str(ROOT), str(spec_path), str(out)],
        check=True,
    )
    return out / "files"


def test_render_agents_writes_the_narrow_update_right_for_the_crew_account(
    tmp_path: Path,
) -> None:
    files = _render(tmp_path, {})
    rule = files / "etc/sudoers.d/91-crew-infinitary-update"
    assert rule.is_file(), sorted(str(p.relative_to(files)) for p in files.rglob("*"))
    content = rule.read_text(encoding="utf-8")
    assert (
        "crew ALL=(root) NOPASSWD: /usr/bin/true, /bin/true, /usr/bin/sh, /bin/sh" in content
    )
    assert "ALL=(ALL)" not in content
    visudo = shutil.which("visudo") or (
        "/usr/sbin/visudo" if Path("/usr/sbin/visudo").is_file() else None
    )
    if visudo:
        parsed = subprocess.run(
            [visudo, "-cf", str(rule)], capture_output=True, text=True, check=False
        )
        assert parsed.returncode == 0, parsed.stderr


def test_render_uses_the_configured_infinitary_account(tmp_path: Path) -> None:
    files = _render(tmp_path, {"infinitary": {"account": "infworker"}})
    rule = files / "etc/sudoers.d/91-infworker-infinitary-update"
    assert rule.is_file()
    content = rule.read_text(encoding="utf-8")
    assert (
        "infworker ALL=(root) NOPASSWD: /usr/bin/true, /bin/true, /usr/bin/sh, /bin/sh"
        in content
    )
    assert "crew ALL=" not in content


def test_render_omits_the_update_right_when_agents_profile_is_off(tmp_path: Path) -> None:
    files = _render(tmp_path, {"profiles": {"agents": False}})
    assert not (files / "etc/sudoers.d/91-crew-infinitary-update").exists()


def test_default_config_accepts_empty_or_named_infinitary_account() -> None:
    validator = jsonschema.Draft202012Validator(SCHEMA)
    validator.validate(DEFAULT)
    named = yaml.safe_load(yaml.safe_dump(DEFAULT))
    named["crewship"]["infinitary"]["account"] = "infworker"
    validator.validate(named)
    bad = yaml.safe_load(yaml.safe_dump(DEFAULT))
    bad["crewship"]["infinitary"]["account"] = "Bad Name"
    with pytest.raises(jsonschema.ValidationError):
        validator.validate(bad)


def _write_exe(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def test_verify_runs_update_rights_as_the_infinitary_account_from_root(
    tmp_path: Path,
) -> None:
    stub_bin = tmp_path / "bin"
    become_log = tmp_path / "become.log"
    runuser_log = tmp_path / "runuser.log"
    _write_exe(
        stub_bin / "getent",
        """#!/bin/sh
if [ "$1" = passwd ] && [ "$2" = crew ]; then
  printf 'crew:x:1001:1001::/home/crew:/bin/bash\\n'
  exit 0
fi
exit 2
""",
    )
    _write_exe(
        stub_bin / "sudo",
        """#!/bin/sh
printf 'SUDO %s\n' "$*" >> "$BECOME_LOG"
user=root
while [ $# -gt 0 ]; do
  case "$1" in
    -u) user=$2; shift 2 ;;
    -H|-S|-n) shift ;;
    -p) shift 2 ;;
    --) shift; break ;;
    *) break ;;
  esac
done
printf 'AS %s\n' "$user" >> "$BECOME_LOG"
if printf '%s' "$*" | grep -q 'id -u'; then
  [ "$user" = root ] && { printf '0\n'; exit 0; }
fi
SUDO_TARGET_USER="$user" exec "$@"
""",
    )
    _write_exe(
        stub_bin / "runuser",
        """#!/bin/sh
printf 'RUNUSER %s\n' "$*" >> "$RUNUSER_LOG"
if [ "${SUDO_TARGET_USER:-}" != root ]; then
  printf 'runuser: may not be used by non-root users\n' >&2
  exit 1
fi
shift 3
exec "$@"
""",
    )
    env = {
        **os.environ,
        "PATH": f"{stub_bin}:{os.environ['PATH']}",
        "BECOME_LOG": str(become_log),
        "RUNUSER_LOG": str(runuser_log),
    }
    variables = {
        "crewship_repo": str(ROOT),
        "crewship_blueprint": str(ROOT / "blueprint"),
        "crewship_account_ready": True,
        "crewship_become_target": False,
        "crewship_user_env": {},
        "crewship_manage_services": False,
        "crewship_infinitary_account": "crew",
        "crewship_cfg": {
            "user": "coder",
            "home": "/home/coder",
            "profiles": {
                "agents": True,
                "firstmate": False,
                "docker": False,
                "tailscale": False,
                "desktop": False,
                "gateway": False,
            },
        },
    }
    playbook = tmp_path / "verify.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "tasks": [
                        {
                            "name": "Verify provisioning outputs",
                            "ansible.builtin.import_tasks": str(
                                ROOT / "blueprint/ansible/tasks/verify.yml"
                            ),
                            "become": "{{ crewship_become_target | bool }}",
                            "become_user": "{{ crewship_cfg.user }}",
                        }
                    ],
                }
            ]
        )
    )
    result = subprocess.run(
        [
            Path(sys.executable).parent / "ansible-playbook",
            "-i",
            "localhost,",
            str(playbook),
            "--start-at-task",
            "Read the Infinitary account entry",
            "--extra-vars",
            json.dumps(variables),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "AS root" in become_log.read_text(encoding="utf-8")
    runuser_call = runuser_log.read_text(encoding="utf-8")
    assert (
        "-u crew -- env HOME=/home/crew USER=crew LOGNAME=crew" in runuser_call
    ), runuser_call
