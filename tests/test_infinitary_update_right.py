"""Tests for the Infinitary update-right config, rendered sudoers rule, and schema."""

from __future__ import annotations

import json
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
