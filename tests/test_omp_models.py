import json
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]


def test_shipped_model_configuration_schema():
    from jsonschema import validate

    window = {"type": "integer", "minimum": 1}
    validate(yaml.safe_load((ROOT / "blueprint/config/omp-models.yml").read_text()), {
        "type": "object", "required": ["providers"], "additionalProperties": False,
        "properties": {"providers": {
            "type": "object", "required": ["openai-codex", "inception"], "additionalProperties": False,
            "properties": {
                "inception": {
                    "type": "object",
                    "required": ["baseUrl", "api", "apiKey", "models"],
                    "additionalProperties": False,
                    "properties": {
                        "baseUrl": {"type": "string", "format": "uri"},
                        "api": {"const": "openai-completions"},
                        "apiKey": {"const": "!printenv INCEPTION_API_KEY"},
                        "models": {"type": "array", "minItems": 1, "items": {
                            "type": "object",
                            "required": ["id", "name", "reasoning", "input", "contextWindow", "maxTokens"],
                            "additionalProperties": False,
                            "properties": {
                                "id": {"type": "string"}, "name": {"type": "string"},
                                "reasoning": {"type": "boolean"},
                                "input": {"type": "array", "items": {"enum": ["text", "image"]}},
                                "contextWindow": window, "maxTokens": window,
                            },
                        }},
                    },
                },
                "openai-codex": {
                "type": "object", "required": ["modelOverrides"], "additionalProperties": False,
                "properties": {"modelOverrides": {
                    "type": "object", "minProperties": 1,
                    "additionalProperties": {
                        "type": "object", "required": ["contextWindow", "maxContextWindow"],
                        "additionalProperties": False,
                        "properties": {"contextWindow": window, "maxContextWindow": window},
                    },
                }},
            }},
        }},
    })
    dispatch = json.loads((ROOT / "blueprint/config/crew-dispatch.json").read_text())
    for tier in [dispatch["default"], *(rule["use"] for rule in dispatch["rules"])]:
        assert isinstance(tier, list)
        for model in tier:
            assert {"harness", "model", "provider"} <= set(model)
            assert set(model) <= {"harness", "model", "provider", "effort"}
            assert model["harness"] == "omp"
            assert model["provider"] in {"claude", "codex", "inception"}


def test_default_role_and_fallback_models_are_enabled():
    config = yaml.safe_load((ROOT / "blueprint/config/omp.yml").read_text())
    enabled = set(config["enabledModels"])
    selected = list(config["modelRoles"].values())
    for model, fallbacks in config["retry"]["fallbackChains"].items():
        selected.extend([model, *fallbacks])
    assert {model.split(":")[0] for model in selected} <= enabled
    denied = {
        "openai/gpt-6.1-sol", "openai-codex/gpt-6.1-sol",
        "openai/gpt-6-astra", "openai-codex/gpt-6-astra",
        "anthropic/claude-fable-5-1",
    }
    assert denied.isdisjoint(enabled)


def test_worker_fallback_chains_stay_inside_worker_models():
    config = yaml.safe_load((ROOT / "blueprint/config/omp.yml").read_text())
    dispatch = json.loads((ROOT / "blueprint/config/crew-dispatch.json").read_text())
    tiers = [dispatch["default"], *(rule["use"] for rule in dispatch["rules"])]
    worker = {profile["model"] for tier in tiers for profile in tier} - {
        "anthropic/claude-opus-5-5"
    }
    for start, fallbacks in config["retry"]["fallbackChains"].items():
        if start not in worker:
            continue
        assert {model.split(":")[0] for model in fallbacks} <= worker

def test_seeded_compaction_method_order_is_snapcompact_first():
    config = yaml.safe_load((ROOT / "blueprint/config/omp.yml").read_text())
    assert config["compaction"]["methodOrder"] == [
        "snapcompact",
        "remote",
        "handoff",
        "shake",
        "soft",
    ]
