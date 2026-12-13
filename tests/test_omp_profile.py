"""Exercise profile creation with disposable homes, never the operator's Herdr session."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PROFILE = ROOT / "blueprint/maintenance/crewship-omp-profile"


def launch(root, identity="secondmate-a", pane="w1:p1", *, check=True, require=False):
    return subprocess.run(
        [
            sys.executable, PROFILE, root / "profiles", identity,
            *(["--require-existing"] if require else []),
            "--config", root / "config.yml", "--models", root / "models.yml",
        ],
        env={"HOME": str(root), "HERDR_PANE_ID": pane},
        capture_output=True, text=True, check=check,
    )


@pytest.fixture
def seeds(tmp_path):
    (tmp_path / "config.yml").write_text("theme: blue\n")
    (tmp_path / "models.yml").write_text("providers: {}\n")
    return tmp_path


def test_pane_replacement_and_reuse_preserve_agent_preferences(seeds):
    a = Path(launch(seeds).stdout.strip())
    assert (a / "config.yml").read_text() == "theme: blue\n"
    assert a.stat().st_mode & 0o777 == 0o700
    assert (a / "config.yml").stat().st_mode & 0o777 == 0o600
    assert (a / "models.yml").stat().st_mode & 0o777 == 0o600
    custom = {
        "config.yml": "theme: plum\nenabledModels: [alpha/a, beta/b]\nmodelRoles: {default: alpha/a}\n",
        "models.yml": "providers: {beta: {models: [{id: b}]}}\n",
        "agent.db": "private fixture",
    }
    for name, value in custom.items():
        (a / name).write_text(value)
    before = {name: (a / name).stat().st_ino for name in custom}
    (seeds / "config.yml").write_text("theme: red\n")
    restored = launch(seeds, pane="w80:p3")
    assert Path(restored.stdout.strip()) == a
    assert {name: (a / name).read_text() for name in custom} == custom
    assert {name: (a / name).stat().st_ino for name in custom} == before
    b = Path(launch(seeds, "secondmate-b", pane="w1:p1").stdout.strip())
    assert a != b
    assert (b / "config.yml").read_text() == "theme: red\n"
    assert (b / "models.yml").read_text() == "providers: {}\n"
    assert not (b / "agent.db").exists()


@pytest.mark.parametrize("models", ["models.yaml", "models.json"])
def test_legacy_model_file_is_not_shadowed(seeds, models):
    profile = seeds / "profiles/secondmate-a"
    profile.mkdir(parents=True)
    (profile / models).write_text('{"providers":{"extra":{}}}')
    launch(seeds)
    assert not (profile / "models.yml").exists()
    assert (profile / models).read_text() == '{"providers":{"extra":{}}}'


@pytest.mark.parametrize("name", ["", ".", "..", "../escape", "/tmp/profile", "a/b"])
def test_invalid_profile_cannot_escape_root(seeds, name):
    assert launch(seeds, name, check=False).returncode
    assert not (seeds / "profiles").exists()


def test_no_writes_through_linked_profile(seeds):
    (seeds / "profiles").mkdir()
    target = seeds / "elsewhere"
    target.mkdir()
    (seeds / "profiles/secondmate-a").symlink_to(target)
    assert launch(seeds, check=False).returncode
    assert not list(target.iterdir())


def test_concurrent_first_start_publishes_whole_files(seeds):
    with ThreadPoolExecutor(max_workers=4) as pool:
        dirs = list(pool.map(lambda i: launch(seeds, pane=f"w{i}:p1").stdout, range(8)))
    assert len(set(dirs)) == 1
    profile = Path(dirs[0].strip())
    assert {f.name: f.read_bytes() for f in profile.iterdir()} == {
        name: (seeds / name).read_bytes() for name in ("config.yml", "models.yml")
    }


def test_missing_established_profile_stops_without_seeding_defaults(seeds):
    cold = launch(seeds, require=True, check=False)
    assert cold.returncode and "incomplete profile" in cold.stderr
    assert not (seeds / "profiles").exists()
    profile = Path(launch(seeds).stdout.strip())
    launch(seeds, require=True)
    (profile / "models.yml").rename(profile / "original.yml")
    partial = launch(seeds, require=True, check=False)
    assert partial.returncode and "missing models.yml" in partial.stderr
    assert not (profile / "models.yml").exists()


def test_broken_settings_link_does_not_create_a_fallback(seeds):
    profile = seeds / "profiles/secondmate-a"
    profile.mkdir(parents=True)
    (profile / "models.yml").symlink_to(seeds / "offline")
    assert launch(seeds, check=False).returncode
    assert not (profile / "config.yml").exists()
    assert not (seeds / "offline").exists()


def test_existing_dotfile_link_and_its_contents_are_preserved(seeds):
    profile = seeds / "profiles/secondmate-a"
    profile.mkdir(parents=True)
    settings = seeds / "dotfile"
    settings.write_text("theme: plum\n")
    (profile / "config.yml").symlink_to(settings)
    launch(seeds)
    assert (profile / "config.yml").is_symlink()
    assert settings.read_text() == "theme: plum\n"
    assert (profile / "models.yml").read_text() == "providers: {}\n"
