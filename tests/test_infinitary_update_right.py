"""The Infinitary update-right account in the config schema (nix/tests/golden.nix checks the sudoers rule)."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT = yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())
SCHEMA = json.loads((ROOT / "blueprint/schemas/crewship.schema.json").read_text())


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


