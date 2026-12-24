"""Rex opt-in server: units, tailnet listener, socket start and the fleet builder.

The play runs against a throwaway home and local connection. With
start_services false no user manager is touched; with it on, stub rex and
systemctl programs in the home's ~/.local/bin answer, so no live server or
socket is touched.
"""

import json
from pathlib import Path

import jsonschema
import yaml

ROOT = Path(__file__).parents[1]


def test_rex_schema_accepts_the_opt_in_block_and_rejects_unknown_values():
    schema = json.loads((ROOT / "blueprint/schemas/crewship.schema.json").read_text())
    base = yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())
    validator = jsonschema.Draft202012Validator(schema)

    good = json.loads(json.dumps(base))
    good["crewship"]["rex"] = {"channel": "stable", "tailnet": True, "tailnet_hostname": "build-rex"}
    assert not list(validator.iter_errors(good))

    for bad in ({"channel": "beta"}, {"tailnet_hostname": "Bad_Name"}, {"unknown": True}):
        config = json.loads(json.dumps(base))
        config["crewship"]["rex"] = bad
        assert list(validator.iter_errors(config)), bad
