import argparse
import importlib.util
import shutil
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]

spec = importlib.util.spec_from_file_location("ship_config_board", ROOT / "scripts/ship.py")
ship = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ship)

BOARD = {"history": 128, "cap_mb": 32, "max_msg_kb": 16}


@pytest.fixture
def configuration():
    document = yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())
    document["crewship"]["board"] = dict(BOARD)
    return document


def test_the_defaults_leave_the_board_off():
    assert "board" not in yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())["crewship"]


@pytest.mark.parametrize("block", [{}, BOARD])
def test_the_board_block_is_accepted(configuration, block):
    configuration["crewship"]["board"] = dict(block)
    configuration["crewship"]["profiles"]["development"] = True
    assert ship.validate_config(configuration) is configuration


@pytest.mark.parametrize(
    "change", [{"history": 0}, {"cap_mb": "32"}, {"max_msg_kb": 2048}, {"socket": "/tmp/x"}]
)
def test_a_bad_board_block_is_rejected(configuration, change):
    configuration["crewship"]["board"].update(change)
    with pytest.raises(ValueError, match="board"):
        ship.validate_config(configuration)


@pytest.mark.parametrize("profile", ["firstmate", "development"])
def test_the_board_needs_firstmate_and_cargo(configuration, profile):
    configuration["crewship"]["profiles"][profile] = False
    with pytest.raises(ValueError, match="board requires the firstmate profile and the development"):
        ship.validate_config(configuration)


@pytest.mark.parametrize("sink", [
    {"repo": "owner/board", "issue": 7},
    {"repo": "owner/board", "issue": 7, "topics": ["fleet", "task/*", "*", "-ops"], "interval": 60},
    {"repo": "owner/board", "issue": 7.0, "interval": 60.0},
])
def test_the_github_sink_block_is_accepted(configuration, sink):
    configuration["crewship"]["profiles"]["development"] = True
    configuration["crewship"]["board"]["github_sink"] = sink
    assert ship.validate_config(configuration) is configuration


@pytest.mark.parametrize("change", [
    {"repo": "no-owner"}, {"repo": "../board"}, {"repo": "owner/.."},
    {"issue": 0}, {"issue": "7"}, {"interval": 59}, {"interval": "300"},
    {"topics": []}, {"topics": "fleet"}, {"topics": ["Bad"]},
    {"topics": ["fleet\n"]}, {"topics": ["task/*/x"]}, {"topics": ["a" * 65]},
    {"token": "secret"},
])
def test_a_bad_github_sink_block_is_rejected(configuration, change):
    configuration["crewship"]["profiles"]["development"] = True
    configuration["crewship"]["board"]["github_sink"] = {"repo": "owner/board", "issue": 7, **change}
    with pytest.raises(ValueError, match="github_sink"):
        ship.validate_config(configuration)


@pytest.mark.parametrize("sink", [{}, {"repo": "owner/board"}, {"issue": 7}])
def test_the_github_sink_needs_a_repository_and_issue(configuration, sink):
    configuration["crewship"]["board"]["github_sink"] = sink
    with pytest.raises(ValueError, match="github_sink"):
        ship.validate_config(configuration)


def test_the_github_sink_cannot_exist_without_the_board(configuration):
    configuration["crewship"]["github_sink"] = {"repo": "owner/board", "issue": 7}
    del configuration["crewship"]["board"]
    with pytest.raises(ValueError):
        ship.validate_config(configuration)


def test_dock_board_writes_the_block(tmp_path, monkeypatch):
    for path in ("config", "schemas"):
        shutil.copytree(ROOT / "blueprint" / path, tmp_path / "blueprint" / path)
    monkeypatch.setattr(ship, "ROOT", tmp_path)
    ship.initialize(argparse.Namespace(user="coder", home="/home/coder", container=False, with_=["board"]))
    assert ship.load_config(tmp_path / ".local/host.yml")["crewship"]["board"] == {}


# A stand-in for cargo, so the test never compiles; CI builds the crate itself.


