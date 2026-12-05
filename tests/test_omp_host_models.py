from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
PATH = ROOT / "blueprint/config/omp-host-models.yml"
REMOVED = ("zai-glm/glm-5.4", "kimi/kimi-k3.1-pro", "xiaomi-tp/mimo-v2.6-pro-ultraspeed")


def load():
    return yaml.safe_load(PATH.read_text())


def base(model):
    return model.split(":")[0]


def test_removed_models_appear_nowhere():
    text = PATH.read_text()
    assert not [name for name in REMOVED if name in text]


def test_chain_steps_are_enabled():
    config = load()
    enabled = set(config["enabledModels"])
    for start, steps in config["retry"]["fallbackChains"].items():
        for model in steps:
            assert model.startswith("web/") or base(model) in enabled, (start, model)


def test_helper_features_use_enabled_models():
    config = load()
    enabled = set(config["enabledModels"])
    helpers = ["commit", "tiny", "memory", "judge", "smol"]
    for role in helpers:
        assert base(config["modelRoles"][role]) in enabled, role
