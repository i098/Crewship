import argparse
import importlib.util
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[1]


SPEC = importlib.util.spec_from_file_location("ship_config", ROOT / "scripts/ship.py")
ship = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ship)


@pytest.fixture
def configuration():
    return yaml.safe_load((ROOT / "blueprint/config/default.yml").read_text())


def test_retired_runner_is_rejected_for_every_config_value_type(configuration):
    for value in (None, False, 0, 0.5, "", [], {}, {"repos": [{"kvz": {}}]}):
        configuration["crewship"]["cloudflare_runner"] = value
        with pytest.raises(ValueError, match=r"crewship\.cloudflare_runner was removed"):
            ship.validate_config(configuration)


def test_valid_configuration_is_accepted_by_real_schema(configuration):
    assert ship.validate_config(configuration) is configuration


def test_old_host_config_is_rewritten_once_with_private_backup(configuration, tmp_path, capsys):
    old_key, new_key = ship.OLD_ROOT, ship.NEW_ROOT
    original = "# Host settings\n" + yaml.safe_dump(
        {"schema_version": 1, old_key: configuration[new_key]}, sort_keys=False
    )
    host = tmp_path / "host.yml"
    host.write_text(original)
    host.chmod(0o600)
    assert ship.load_config(host) == configuration
    backup = host.with_name("host.yml.bak")
    assert backup.read_text() == original
    assert host.stat().st_mode & 0o777 == backup.stat().st_mode & 0o777 == 0o600
    assert yaml.safe_load(host.read_text()) == configuration
    assert len(capsys.readouterr().err.splitlines()) == 1
    first = host.read_bytes(), host.stat().st_mtime_ns, backup.stat().st_mtime_ns
    assert ship.load_config(host) == configuration
    assert (host.read_bytes(), host.stat().st_mtime_ns, backup.stat().st_mtime_ns) == first
    assert not capsys.readouterr().err


def test_config_rewrite_preserves_unknown_keys_and_values(tmp_path):
    old_key, new_key = ship.OLD_ROOT, ship.NEW_ROOT
    document = {
        old_key: {"custom": {"key": "keep"}, "workspace": "/srv/custom"},
        old_key + "_future": {"key": 7},
        "unknown": [False, "keep"],
    }
    host = tmp_path / "host.yml"
    host.write_text(yaml.safe_dump(document))
    expected = {new_key: document[old_key], **{k: v for k, v in document.items() if k != old_key}}
    assert ship.migrate_config(host, document) == expected
    assert yaml.safe_load(host.read_text()) == expected


@pytest.mark.parametrize("obstacle", ["conflicting_keys", "existing_backup"])
def test_config_rewrite_refuses_to_discard_config_or_backup(configuration, tmp_path, obstacle):
    old_key, new_key = ship.OLD_ROOT, ship.NEW_ROOT
    document = {"schema_version": 1, old_key: configuration[new_key]}
    if obstacle == "conflicting_keys":
        document[new_key] = {"custom": "keep"}
    host = tmp_path / "host.yml"
    host.write_text(yaml.safe_dump(document))
    original = host.read_bytes()
    backup = host.with_name("host.yml.bak")
    if obstacle == "existing_backup":
        backup.write_bytes(b"original backup")
    with pytest.raises(ValueError):
        ship.load_config(host)
    assert host.read_bytes() == original
    if backup.exists():
        assert backup.read_bytes() == b"original backup"


def test_failed_rewrite_keeps_original_and_backup(configuration, tmp_path, monkeypatch):
    old_key, new_key = ship.OLD_ROOT, ship.NEW_ROOT
    host = tmp_path / "host.yml"
    host.write_text(yaml.safe_dump({"schema_version": 1, old_key: configuration[new_key]}))
    original = host.read_bytes()
    monkeypatch.setattr(ship.yaml, "safe_dump", lambda *a, **k: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError, match="full"):
        ship.load_config(host)
    assert host.read_bytes() == host.with_name("host.yml.bak").read_bytes() == original
    assert not list(tmp_path.glob(".host.yml.*"))


def test_legacy_obscura_keys_are_ignored_with_one_warning_and_apply_proceeds(
    configuration, tmp_path, monkeypatch, capsys
):
    legacy = tmp_path / "legacy.yml"
    current = tmp_path / "current.yml"
    current.write_text(yaml.safe_dump(configuration))
    configuration["crewship"]["browsers"].update(obscura_version="0.2.2", obscura_sha256="c" * 64)
    legacy.write_text(yaml.safe_dump(configuration))
    provisioned = []
    monkeypatch.setattr(ship, "switch", lambda document: provisioned.append(False) or 0)
    monkeypatch.setattr(ship, "questions", lambda document, config_path: 0)
    monkeypatch.setattr(ship, "firstmate_memory_ready", lambda config: True)
    for host in (current, legacy):
        monkeypatch.setattr(ship.sys, "argv", ["ship.sh", "switch", "--config", str(host)])
        assert ship.main() == 0
    warning = capsys.readouterr().err
    assert provisioned == [False, False]
    assert warning.count("WARNING") == 1
    assert "obscura_version" in warning and "obscura_sha256" in warning
    assert "no longer used" in warning


@pytest.mark.parametrize(
    "workspace", ["/home/other/Dev", "/home/coder/../other/Dev", "/home/coder"]
)
def test_workspace_cannot_escape_operator_home(configuration, workspace):
    configuration["crewship"]["workspace"] = workspace
    with pytest.raises(ValueError, match="workspace"):
        ship.validate_config(configuration)


def test_invalid_secret_field_is_rejected_without_echoing_value(configuration):
    private_value = "PRIVATE_VALUE_MUST_NOT_APPEAR_IN_DIAGNOSTICS"
    configuration["crewship"]["api_key"] = private_value
    with pytest.raises(ValueError) as failure:
        ship.validate_config(configuration)
    assert private_value not in str(failure.value)


def test_firstmate_cannot_silently_omit_its_agent_dependencies(configuration):
    configuration["crewship"]["profiles"]["agents"] = False
    with pytest.raises(ValueError, match="Firstmate requires"):
        ship.validate_config(configuration)


def test_firstmate_revision_pin_is_rejected(configuration):
    # The checkout tracks upstream main; a sha pin would silently freeze a
    # host on an old Firstmate, so the schema refuses the key outright.
    configuration["crewship"]["firstmate"]["revision"] = "0" * 40
    with pytest.raises(ValueError):
        ship.validate_config(configuration)


@pytest.mark.parametrize("backend", ["tmux", "zellij", "orca", "cmux", "paseo", "rex"])
def test_firstmate_accepts_supported_backend_choices(configuration, backend):
    configuration["crewship"]["firstmate"]["backend"] = backend
    assert ship.validate_config(configuration)["crewship"]["firstmate"]["backend"] == backend


def test_firstmate_rejects_unknown_backend(configuration):
    configuration["crewship"]["firstmate"]["backend"] = "unsupported"
    with pytest.raises(ValueError, match="backend"):
        ship.validate_config(configuration)


def test_loading_an_old_host_does_not_insert_a_backend(configuration, tmp_path):
    configuration["crewship"]["firstmate"].pop("backend", None)
    host = tmp_path / "host.yml"
    original = yaml.safe_dump(configuration)
    host.write_text(original)
    assert "backend" not in ship.load_config(host)["crewship"]["firstmate"]
    assert host.read_text() == original


def test_fleet_guards_require_docker_and_firstmate(configuration):
    configuration["crewship"]["profiles"]["fleet_guards"] = True
    configuration["crewship"]["profiles"]["docker"] = False
    with pytest.raises(ValueError, match="fleet guards require"):
        ship.validate_config(configuration)


def test_fleet_guards_accept_the_default_document_when_enabled(configuration):
    configuration["crewship"]["profiles"].update(fleet_guards=True, docker=True)
    assert ship.validate_config(configuration) is configuration


@pytest.mark.parametrize(("machine", "accepted"), [("x86_64", True), ("aarch64", False)])
def test_signal_needs_an_x86_64_host(configuration, monkeypatch, machine, accepted):
    configuration["crewship"]["signal"] = {"account": "+15551234567"}
    monkeypatch.setattr(ship.platform, "machine", lambda: machine)
    if accepted:
        assert ship.validate_config(configuration) is configuration
    else:
        with pytest.raises(ValueError, match="x86_64 only"):
            ship.validate_config(configuration)


def test_browsers_valid_block_accepted(configuration):
    assert ship.validate_config(configuration) is configuration


def test_unknown_fleet_field_is_rejected(configuration):
    configuration["crewship"]["fleet"]["allow_migrations"] = True
    with pytest.raises(ValueError):
        ship.validate_config(configuration)


@pytest.mark.parametrize(
    "skills",
    [
        {"private_source": "/srv/private-skills"},
        {"private_source": "git@github.com:owner/skills.git", "private_ref": "main"},
        {"private_source": "https://github.com/owner/skills.git", "private_ref": "v1.2"},
        {"private_source": "ssh://git@example.com/owner/skills.git"},
        {"private_source": "file:///srv/skills.git"},
    ],
)
def test_private_skills_source_is_accepted(configuration, skills):
    configuration["crewship"]["skills"] = skills
    assert ship.validate_config(configuration) is configuration


@pytest.mark.parametrize(
    "skills",
    [
        {},
        {"private_source": ""},
        {"private_source": "relative/skills"},
        {"private_source": "--upload-pack=touch /tmp/x"},
        {"private_source": "https://token@github.com/owner/skills.git"},
        {"private_source": "https://user:token@github.com/owner/skills.git"},
        {"private_source": "git@github.com:owner/skills.git", "private_ref": "-main"},
        {"private_source": "/srv/skills", "token": "x"},
    ],
)
def test_bad_private_skills_source_is_rejected(configuration, skills):
    configuration["crewship"]["skills"] = skills
    with pytest.raises(ValueError):
        ship.validate_config(configuration)


def test_private_ref_with_local_path_is_rejected(configuration):
    configuration["crewship"]["skills"] = {"private_source": "/srv/skills", "private_ref": "main"}
    with pytest.raises(ValueError, match="private_ref"):
        ship.validate_config(configuration)


@pytest.mark.parametrize("data_dir", ["data", "/", "/srv/../root", "/srv/data/"])
def test_data_dir_must_be_a_plain_absolute_path(configuration, data_dir):
    configuration["crewship"]["data_dir"] = data_dir
    with pytest.raises(ValueError):
        ship.validate_config(configuration)


@pytest.mark.parametrize("data_dir", ["auto", "", "/mnt/data"])
def test_data_dir_accepts_auto_empty_or_a_path(configuration, data_dir):
    configuration["crewship"]["data_dir"] = data_dir
    ship.validate_config(configuration)


def test_bad_polling_window_cannot_disable_idle_accrual(configuration):
    configuration["crewship"]["browser_prune"]["max_gap_seconds"] = 120
    with pytest.raises(ValueError, match="observation intervals"):
        ship.validate_config(configuration)


def test_init_preserves_existing_local_configuration(tmp_path, monkeypatch):
    for path in ("config", "schemas"):
        shutil.copytree(ROOT / "blueprint" / path, tmp_path / "blueprint" / path)
    monkeypatch.setattr(ship, "ROOT", tmp_path)
    args = argparse.Namespace(user="coder", home="/home/coder", container=True, with_=None)
    ship.initialize(args)
    local = tmp_path / ".local/host.yml"
    first = local.read_bytes()
    config = ship.load_config(local)["crewship"]
    assert not config["start_services"] and not config["profiles"]["docker"]
    assert config["profiles"]["agents"]
    with pytest.raises(FileExistsError):
        ship.initialize(args)
    assert local.read_bytes() == first


def test_root_operator_is_rejected_before_config_is_written(tmp_path, monkeypatch):
    for path in ("config", "schemas"):
        shutil.copytree(ROOT / "blueprint" / path, tmp_path / "blueprint" / path)
    monkeypatch.setattr(ship, "ROOT", tmp_path)
    with pytest.raises(ValueError, match="non-root"):
        ship.initialize(
            argparse.Namespace(user="root", home="/home/root", container=False, with_=None)
        )
    assert not (tmp_path / ".local/host.yml").exists()


def dock(tmp_path, monkeypatch, **options):
    for path in ("config", "schemas"):
        shutil.copytree(ROOT / "blueprint" / path, tmp_path / "blueprint" / path)
    monkeypatch.setattr(ship, "ROOT", tmp_path)
    options = {"container": False, "with_": None, **options}
    ship.initialize(argparse.Namespace(user="coder", home="/home/coder", **options))
    return ship.load_config(tmp_path / ".local/host.yml")["crewship"]


def on(config):
    return {name for name, enabled in config["profiles"].items() if enabled} | ({"board"} & config.keys())


def test_dock_writes_the_core_only_unless_a_choice_is_given(tmp_path, monkeypatch):
    config = dock(tmp_path, monkeypatch)
    assert on(config) == {"agents", "firstmate"}
    assert config["profiles"]["public_skills"] is False
    assert config["firstmate"]["backend"] == "rex"


def test_sgrep_can_be_selected_without_development(tmp_path, monkeypatch):
    config = dock(tmp_path, monkeypatch, with_=["sgrep"])
    assert on(config) == {"agents", "firstmate", "sgrep"}


@pytest.mark.parametrize("enabled", [False, True])
def test_survey_requires_sgrep_only_when_selected(configuration, monkeypatch, capsys, enabled):
    configuration["crewship"]["profiles"].update(agents=False, firstmate=False, sgrep=enabled)
    configuration["crewship"]["start_services"] = False
    true = shutil.which("true")
    monkeypatch.setattr(ship.shutil, "which", lambda name, **kwargs: None if name == "sgrep" else true)
    assert ship.doctor(configuration) == int(enabled)
    assert ("MISSING sgrep" in capsys.readouterr().out) is enabled

def test_dock_with_turns_on_the_choices_and_what_they_need(tmp_path, monkeypatch):
    config = dock(tmp_path, monkeypatch, with_=["fleet_guards,board", "public_skills"])
    assert on(config) == {"agents", "firstmate", "fleet_guards", "docker", "board", "development", "public_skills"}
    assert on(dock(tmp_path / "all", monkeypatch, with_=["all"])) == {*ship.OPT_IN, "agents", "firstmate"}


def test_dock_with_still_takes_the_old_profile_name(tmp_path, monkeypatch):
    assert on(dock(tmp_path, monkeypatch, with_=["shared_postgres"])) == {"agents", "firstmate", "project_databases", "docker"}


@pytest.mark.parametrize("with_", [[""], ["none"]])
def test_dock_with_nothing_keeps_the_core(tmp_path, monkeypatch, with_):
    assert on(dock(tmp_path, monkeypatch, with_=with_)) == {"agents", "firstmate"}


@pytest.mark.parametrize("container, with_", [(False, ["bogus"]), (True, ["docker"]), (True, ["all,gateway"])])
def test_dock_rejects_an_unknown_choice_and_one_a_container_cannot_have(tmp_path, monkeypatch, container, with_):
    with pytest.raises(ValueError):
        dock(tmp_path, monkeypatch, container=container, with_=with_)
    assert not (tmp_path / ".local/host.yml").exists()


def test_dock_in_a_container_offers_what_a_container_can_run(tmp_path, monkeypatch):
    assert on(dock(tmp_path, monkeypatch, container=True, with_=["all"])) == {
        "agents",
        "public_skills",
        "agent_instructions",
        "development",
        "sgrep",
        "jj",
        "fdu",
        "fleet_browsers",
    }


def test_the_checklist_asks_until_the_answer_is_valid(tmp_path, monkeypatch, capsys):
    answers = iter(["bogus", "1 docker 99", f"1 4 {list(ship.OPT_IN).index('board') + 1}"])
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    config = dock(tmp_path, monkeypatch)
    assert on(config) == {"agents", "firstmate", "public_skills", "docker", "board", "development"}
    out = capsys.readouterr().out
    assert "unknown choice 'bogus'" in out and " 1. public_skills" in out and f"{list(ship.OPT_IN).index('board') + 1}. board" in out
    assert config["firstmate"]["backend"] == "rex"


def checklist(tmp_path, monkeypatch, answers, existing=()):
    # An absolute path wins the join with the home, so the files can live in tmp_path.
    files = [str(tmp_path / "files" / rel) for rel in ship.INSTRUCTION_FILES]
    monkeypatch.setattr(ship, "INSTRUCTION_FILES", files)
    for rel in existing:
        (tmp_path / "files" / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "files" / rel).write_text("mine\n")
    answers = iter(answers)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    monkeypatch.setattr(ship, "ROOT", tmp_path)
    for path in ("config", "schemas"):
        shutil.copytree(ROOT / "blueprint" / path, tmp_path / "blueprint" / path)
    ship.initialize(argparse.Namespace(user="coder", home="/home/coder", container=False, with_=None))
    return yaml.safe_load((tmp_path / ".local/host.yml").read_text())["crewship"]


@pytest.mark.parametrize("answer, mode", [("skip", "skip"), ("OVERWRITE", "overwrite"), ("", "append"), ("bogus", "append")])
def test_the_checklist_asks_the_mode_only_when_an_instructions_file_exists(tmp_path, monkeypatch, answer, mode):
    config = checklist(tmp_path, monkeypatch, ["agent_instructions", answer, "append"], [ship.INSTRUCTION_FILES[1]])
    assert config["profiles"]["agent_instructions"] is True and config["instructions_mode"] == mode


def test_the_checklist_does_not_ask_the_mode_without_a_file_or_a_choice(tmp_path, monkeypatch):
    config = checklist(tmp_path, monkeypatch, ["agent_instructions"])  # a third answer would raise StopIteration
    assert config["profiles"]["agent_instructions"] is True and "instructions_mode" not in config
    config = checklist(tmp_path / "other", monkeypatch, ["none"], ship.INSTRUCTION_FILES)
    assert config["profiles"]["agent_instructions"] is False and "instructions_mode" not in config


def test_instruction_files_match_the_installer():
    spec = importlib.util.spec_from_file_location("instructions", ROOT / "scripts/instructions.py")
    instructions = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(instructions)
    assert ship.INSTRUCTION_FILES == instructions.TARGETS


def fake_omp(launches, models=json.dumps({"models": [{"id": "model"}]}), exits=lambda n: 0):
    def run(command, **kwargs):
        if command[1:] == ["models", "--json"]:
            return subprocess.CompletedProcess(command, 0, models)
        launches.append(command)
        return subprocess.CompletedProcess(command, exits(len(launches)))

    return run


@pytest.mark.parametrize(
    "tty,ci,launched", [(False, "", False), (True, "true", False), (True, "", True)]
)
def test_questions_launch_only_on_an_interactive_terminal_outside_ci(
    configuration, tmp_path, monkeypatch, tty, ci, launched
):
    configuration["crewship"].update(
        user=ship.pwd.getpwuid(ship.os.getuid()).pw_name,
        home=str(tmp_path),
        workspace=str(tmp_path / "Dev"),
    )
    configuration["crewship"]["firstmate"].pop("checklist", None)
    launches = []
    monkeypatch.setattr(ship.sys.stdin, "isatty", lambda: tty)
    monkeypatch.setenv("CI", ci)
    monkeypatch.setattr(ship.subprocess, "run", fake_omp(launches))
    assert ship.questions(configuration, tmp_path / "host.yml") == 0
    assert [command[0] for command in launches] == [tmp_path / ".local/bin/omp"] * launched


@pytest.mark.parametrize("obstacle", ["terminal", "login", "failure"])
@pytest.mark.parametrize("config_source", ["default", "absolute", "relative", "symlink"])
def test_second_apply_does_not_reopen_the_questions(
    configuration, tmp_path, monkeypatch, capsys, config_source, obstacle
):
    configuration["crewship"].update(
        user=ship.pwd.getpwuid(ship.os.getuid()).pw_name,
        home=str(tmp_path),
        workspace=str(tmp_path / "Dev"),
    )
    configuration["crewship"]["firstmate"].pop("checklist", None)
    launches = []
    monkeypatch.setattr(ship, "ROOT", tmp_path)
    monkeypatch.setattr(ship, "load_config", lambda path: yaml.safe_load(path.read_text()))
    host = tmp_path / ".local/host.yml" if config_source == "default" else tmp_path / "selected host.yml"
    host.parent.mkdir(parents=True, exist_ok=True)
    host.write_text(yaml.safe_dump(configuration))
    selected = host
    if config_source == "symlink":
        selected = tmp_path / "linked.yml"
        selected.symlink_to(host)
    monkeypatch.chdir(tmp_path)
    if config_source == "relative":
        selected = selected.relative_to(tmp_path)
    monkeypatch.setattr(ship, "switch", lambda document: 0)
    monkeypatch.setattr(ship, "firstmate_memory_ready", lambda config: True)
    monkeypatch.setattr(ship.sys.stdin, "isatty", lambda: obstacle != "terminal")
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(
        ship.subprocess, "run", fake_omp(
            launches, models='{"models":[]}' if obstacle == "login" else '{"models":[{}]}',
            exits=lambda n: 1,
        )
    )
    args = [] if config_source == "default" else ["--config", str(selected)]
    monkeypatch.setattr(ship.sys, "argv", ["ship.sh", "switch", *args])
    marker = tmp_path / ".local/share/crewship/new-host-questions-done"
    assert ship.main() == 0
    assert not marker.exists()
    recovery = shlex.split(capsys.readouterr().out.split("rerun ", 1)[1].split(" interactively", 1)[0])
    assert recovery[0] == str(tmp_path / "ship.sh")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    monkeypatch.setattr(ship.sys, "argv", recovery)
    monkeypatch.setattr(ship.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(ship.subprocess, "run", fake_omp(launches))
    assert ship.main() == 0
    assert [command[0] for command in launches] == [tmp_path / ".local/bin/omp"] * (1 + (obstacle == "failure"))
    assert f"crewship.profiles.project_databases to true in {host.resolve()} " in launches[-1][1]
    assert marker.is_file()
    capsys.readouterr()
    assert ship.main() == 0
    assert len(launches) == 1 + (obstacle == "failure")


def test_questions_wait_for_an_omp_sign_in(configuration, tmp_path, monkeypatch):
    configuration["crewship"].update(
        user=ship.pwd.getpwuid(ship.os.getuid()).pw_name,
        home=str(tmp_path),
        workspace=str(tmp_path / "Dev"),
    )
    launches = []
    monkeypatch.setattr(ship.sys.stdin, "isatty", lambda: True)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(
        ship.subprocess, "run", fake_omp(launches, models=json.dumps({"models": []}))
    )
    assert ship.questions(configuration, tmp_path / "host.yml") == 0
    assert launches == []
    assert not (tmp_path / ".local/share/crewship/new-host-questions-done").exists()


def test_another_accounts_apply_skips_questions_without_reading_the_unreadable_home(
    configuration, tmp_path, monkeypatch
):
    home = tmp_path / "coder"
    home.mkdir(mode=0o000)
    configuration["crewship"].update(user="another-account", home=str(home))
    monkeypatch.setattr(ship.sys.stdin, "isatty", lambda: True)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.setattr(ship.subprocess, "run", lambda *a, **k: pytest.fail("launched"))
    try:
        assert ship.questions(configuration, tmp_path / "host.yml") == 0
    finally:
        home.chmod(0o700)


@pytest.mark.parametrize("start_services", [True, False])
@pytest.mark.parametrize(
    "github,models,questions_done,service,available,expected",
    [
        (1, '{"models":[]}', True, 0, 8000, "Sign-ins: pending"),
        (0, '{"models":[]}', True, 0, 8000, "Sign-ins: pending"),
        (1, '{"models":[{}]}', True, 0, 8000, "Sign-ins: pending"),
        (0, 'not json', True, 0, 8000, "Sign-ins: pending"),
        (0, '{"models":"invalid"}', True, 0, 8000, "Sign-ins: pending"),
        (0, '{"models":[{}]}', False, 0, 8000, "new-host questions"),
        (0, '{"models":[{}]}', False, 1, 8000, "new-host questions"),
        (0, '{"models":[{}]}', True, 1, 8000, "Rex socket"),
        (0, '{"models":[{}]}', True, 0, 8000, "Fleet ready: setup checks passed"),
        (0, '{"models":[{}]}', True, 0, 7999, "Fleet ready: no (memory floor)"),
        (0, '{"models":[{}]}', True, 0, None, "Fleet ready: no (memory floor)"),
        (0, '{"models":[{}]}', False, 0, 7999, "new-host questions"),
        (0, '{"models":[{}]}', False, 1, 7999, "new-host questions"),
        (0, '{"models":[{}]}', True, 1, 7999, "Rex socket"),
    ],
)
def test_setup_resumes_without_claiming_readiness_before_sign_in(
    configuration, tmp_path, monkeypatch, capsys, github, models, questions_done, service, expected,
    available, start_services,
):
    real_run = subprocess.run
    started = tmp_path / "rex-started"
    configuration["crewship"].update(
        user=ship.pwd.getpwuid(ship.os.getuid()).pw_name,
        home=str(tmp_path), workspace=str(tmp_path / "Dev"),
        start_services=start_services,
    )
    firstmate = tmp_path / "Dev/firstmate/bin"
    firstmate.mkdir(parents=True)
    (firstmate / "fm-home-seed.sh").touch()
    if questions_done:
        marker = tmp_path / ".local/share/crewship/new-host-questions-done"
        marker.parent.mkdir(parents=True)
        marker.touch()
    host = tmp_path / "host config.yml"
    host.write_text(yaml.safe_dump(configuration))
    original_read = Path.read_text
    meminfo = "MemTotal: 16384000 kB\n" if available is None else (
        f"MemAvailable: {available * 1024} kB\nSwapFree: 999999999 kB\n"
    )
    monkeypatch.setattr(
        Path, "read_text",
        lambda path, *a, **kw: meminfo if str(path) == "/proc/meminfo" else original_read(path, *a, **kw),
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ship, "tool_checks", lambda *_: [("omp", True, "OK omp")])
    monkeypatch.setattr(ship, "load_config", lambda path: yaml.safe_load(path.read_text()))
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)

    def run(command, **kwargs):
        if command[0] == "gh":
            return subprocess.CompletedProcess(command, github)
        if command[0] == "omp":
            return subprocess.CompletedProcess(command, 0, models)
        if command[0] == "systemctl":
            runtime = f"/run/user/{os.getuid()}"
            connected = (
                kwargs["env"].get("XDG_RUNTIME_DIR") == runtime
                and kwargs["env"].get("DBUS_SESSION_BUS_ADDRESS") == f"unix:path={runtime}/bus"
            )
            return subprocess.CompletedProcess(command, (0 if started.exists() else service) if connected else 1)
        pytest.fail(f"unexpected provisioning or interactive command: {command}")

    monkeypatch.setattr(ship.subprocess, "run", run)
    monkeypatch.setattr(ship.sys, "argv", ["ship.sh", "setup", "--config", str(host)])
    if not start_services and expected == "Rex socket":
        expected = "Fleet ready: setup checks passed" if available == 8000 else "Fleet ready: no (memory floor)"
    ready = expected == "Fleet ready: setup checks passed"
    assert ship.main() == (0 if ready else 1)
    output = capsys.readouterr().out
    assert output.startswith("Software: ready\n")
    assert expected in output
    if not ready:
        assert "Fleet ready: no" in output
        assert "setup checks passed" not in output
        if expected != "Rex socket":
            assert shlex.quote(str(host)) in output
    if expected == "Rex socket":
        recovery = output.splitlines()[-1].split("; run: ", 1)[1]
        assert shlex.split(recovery)[2:] == ["systemctl", "--user", "start", "rex.socket"]
        systemctl = tmp_path / "systemctl"
        runtime = f"/run/user/{os.getuid()}"
        systemctl.write_text(
            "#!/bin/sh\n"
            f'test "$XDG_RUNTIME_DIR" = "{runtime}" || exit 1\n'
            f'test "$DBUS_SESSION_BUS_ADDRESS" = "unix:path={runtime}/bus" || exit 1\n'
            'test "$*" = "--user start rex.socket" || exit 1\n'
            ': > "$RECOVERY_STATE"\n'
        )
        systemctl.chmod(0o755)
        result = real_run(
            ["/bin/sh", "-c", recovery], cwd=tmp_path, capture_output=True,
            env={**os.environ, "PATH": str(tmp_path), "RECOVERY_STATE": str(started)},
        )
        assert result.returncode == 0
        assert started.is_file()
        if available != 8000:
            assert ship.main() == 1
            assert "Fleet ready: no (memory floor)" in capsys.readouterr().out
            meminfo = "MemAvailable: 8192000 kB\n"
        assert ship.main() == 0


def test_setup_preserves_a_missing_explicit_config_path(tmp_path, monkeypatch, capsys):
    selected = tmp_path / "selected host.yml"
    monkeypatch.setattr(ship.sys, "argv", ["ship.sh", "setup", "--config", str(selected)])
    assert ship.main() == 1
    output = capsys.readouterr().out
    assert f"${{EDITOR:-nano}} {shlex.quote(str(selected))}" in output
    assert "dock" not in output


def test_apply_warns_when_firstmate_still_tracks_the_stale_fork(
    configuration, tmp_path, monkeypatch, capsys
):
    configuration["crewship"]["firstmate"]["url"] = ship.STALE_FIRSTMATE_URL
    host = tmp_path / "host.yml"
    host.write_text(yaml.safe_dump(configuration))
    monkeypatch.setattr(ship, "switch", lambda document: 0)
    monkeypatch.setattr(ship, "firstmate_memory_ready", lambda config: True)
    monkeypatch.setattr(ship.sys.stdin, "isatty", lambda: False)
    monkeypatch.setattr(ship.sys, "argv", ["ship.sh", "switch", "--config", str(host)])
    assert ship.main() == 0
    output = capsys.readouterr()
    assert output.err.startswith("WARNING: firstmate.url is the stale fork")


@pytest.mark.parametrize(
    "meminfo, enabled, expected",
    [
        ("MemAvailable: 8190976 kB\nSwapFree: 999999999 kB\n", True, 1),
        ("MemAvailable: 8192000 kB\n", True, 0),
        ("MemAvailable: 8193024 kB\n", True, 0),
        ("MemTotal: 8192000 kB\n", True, 1),
        ("MemAvailable: invalid kB\n", True, 1),
        ("MemTotal: 0 kB\n", False, 0),
    ],
)
def test_switch_checks_available_ram_before_firstmate_questions(
    configuration, tmp_path, monkeypatch, capsys, meminfo, enabled, expected
):
    configuration["crewship"]["profiles"]["firstmate"] = enabled
    original_read = Path.read_text
    monkeypatch.setattr(
        Path, "read_text",
        lambda path, *a, **kw: meminfo if str(path) == "/proc/meminfo" else original_read(path, *a, **kw),
    )
    monkeypatch.setattr(ship, "load_config", lambda path: configuration)
    monkeypatch.setattr(ship, "switch", lambda document: 0)
    questions = []
    monkeypatch.setattr(ship, "questions", lambda *a: questions.append(True))
    monkeypatch.setattr(ship.sys, "argv", ["ship.sh", "switch", "--config", str(tmp_path / "host.yml")])
    assert ship.main() == expected
    assert bool(questions) is (enabled and expected == 0)
    output = capsys.readouterr().out
    if expected:
        assert "NOT READY" in output
    elif enabled:
        assert "8,000 MB required" in output


@pytest.mark.parametrize("available, status", [(7999, 1), (8000, 0)])
def test_survey_fails_below_memory_floor_even_when_software_passes(
    configuration, monkeypatch, capsys, available, status
):
    original_read = Path.read_text
    monkeypatch.setattr(
        Path, "read_text",
        lambda path, *a, **kw: f"MemAvailable: {available * 1024} kB\n"
        if str(path) == "/proc/meminfo" else original_read(path, *a, **kw),
    )
    true = shutil.which("true")
    monkeypatch.setattr(ship.shutil, "which", lambda *a, **kw: true)
    assert ship.doctor(configuration) == status
    assert "Software checks: passed" in capsys.readouterr().out


def test_rex_setup_requires_the_user_socket_not_herdr(configuration, tmp_path, monkeypatch):
    config = configuration["crewship"]
    config.update(home=str(tmp_path), workspace=str(tmp_path), start_services=True)
    calls = []
    def probe(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 1)
    monkeypatch.setattr(ship.subprocess, "run", probe)
    pending = ship.firstmate_checks(config, {})
    assert calls == [["systemctl", "--user", "is-active", "--quiet", "rex.socket"]]
    assert "Rex socket" in pending
    assert "rex.socket" in ship.firstmate_recovery_command(pending, "switch")


def test_switch_refuses_a_host_that_a_04_release_set_up(tmp_path, monkeypatch, capsys):
    """Intent (brief: keep docs/recovery.md's way back for a host on an old release): switch refuses a host whose units
    a 0.4 release wrote and names the recovery section; a host that an earlier takeover moved to Nix switches."""
    home = tmp_path / "home"
    system_units = tmp_path / "etc/systemd/system"
    system_units.mkdir(parents=True)
    backup = tmp_path / "var/lib/crewship/ansible-backup"
    monkeypatch.setattr(ship, "SYSTEM_UNITS", system_units)
    monkeypatch.setattr(ship, "TAKEOVER_BACKUP", backup)
    monkeypatch.setattr(ship, "write_host_flake", lambda document, source: pytest.fail("switch wrote a host flake"))
    # The head of fm-agents.slice as the 0.4 template wrote it: Ansible's `ansible_managed | comment` block.
    (system_units / "fm-agents.slice").write_text(
        "#\n# Ansible managed\n#\n# Firstmate workers that fm-agent-scope places, each in its own capped scope\n"
        "\n[Unit]\nDescription=Firstmate workers (fm-agent-scope)\n\n[Slice]\nMemoryMax=60%\nMemorySwapMax=0M\n"
    )
    document = {"crewship": {"user": "crew", "home": str(home)}}
    assert ship.switch(document) == 1
    assert "docs/recovery.md#upgrade-a-host-from-a-04-release" in capsys.readouterr().err

    backup.mkdir(parents=True)
    monkeypatch.setattr(ship, "write_host_flake", lambda document, source: "after-takeover")
    monkeypatch.setattr(ship, "source_flake", lambda: "path:/unused")
    monkeypatch.setattr(ship, "has_systemd", lambda: False)
    monkeypatch.setattr(ship, "switch_home_only", lambda config, name: 0 if name == "after-takeover" else 9)
    assert ship.switch(document) == 0


def test_switch_without_systemd_runs_the_setup_units_a_user_manager_would_start(tmp_path, monkeypatch):
    """Intent: a worker image has no systemd, so ship.sh switch runs the oneshot setup units itself (container
    smoke found ~/.no-mistakes/config.yaml missing). A seed runs after the unit it is After=, once."""
    monkeypatch.delenv("CREWSHIP_INSTALL_LOG", raising=False)
    generation = tmp_path / "home-manager-generation"
    units = generation / "home-files/.config/systemd/user"
    (units / "default.target.wants").mkdir(parents=True)
    log = tmp_path / "ran"
    seed_dest = tmp_path / ".no-mistakes/config.yaml"

    def unit(name, body):
        script = tmp_path / f"{name}.sh"
        script.write_text(f"#!/bin/sh\necho {name} >> {log}\n{body}\n")
        script.chmod(0o755)
        return script

    seed = unit("seed", f"mkdir -p {seed_dest.parent} && echo agent: pi > {seed_dest}")
    setup = unit("setup", f"test -e {seed_dest}")
    service = unit("service", "")
    (units / "crewship-seed.service").write_text(
        f"[Unit]\nConditionPathExists=!{seed_dest}\n[Service]\nType=oneshot\nExecStart={seed}\n"
    )
    (units / "crewship-agent-setup.service").write_text(
        f"[Unit]\nAfter=crewship-seed.service\n[Service]\nType=oneshot\nExecStart={setup}\n"
    )
    (units / "crewship-long.service").write_text(f"[Service]\nType=simple\nExecStart={service}\n")
    for name in ("crewship-agent-setup.service", "crewship-seed.service", "crewship-long.service"):
        (units / "default.target.wants" / name).symlink_to(units / name)
    profile = tmp_path / ".local/state/nix/profiles"
    profile.mkdir(parents=True)
    (profile / "home-manager").symlink_to(generation)

    assert ship.run_oneshot_units(tmp_path) == 0
    assert log.read_text().split() == ["seed", "setup"]
    assert seed_dest.read_text() == "agent: pi\n"

    assert ship.run_oneshot_units(tmp_path) == 0
    assert log.read_text().split() == ["seed", "setup", "setup"]

    setup.write_text("#!/bin/sh\nexit 3\n")
    assert ship.run_oneshot_units(tmp_path) == 3


@pytest.mark.skipif(shutil.which("nix") is None, reason="needs nix to read the host flake")
def test_host_flake_gives_nix_every_host_value_as_written(tmp_path, monkeypatch):
    """Intent (review of the Nix installer): a host.yml value reaches Nix unchanged, non-ASCII included, and a new
    account gets a uid no existing account has."""
    monkeypatch.setattr(ship, "HOST_FLAKE", tmp_path / "host-flake")
    monkeypatch.setattr(ship, "host_facts", lambda: {"architecture": "x86_64"})
    monkeypatch.setattr(ship.platform, "machine", lambda: "x86_64")
    document = {"crewship": {"user": "crewship-test-new-account", "home": "/home/zoë", "data_dir": "/srv/café ${x}"}}
    ship.write_host_flake(document, "path:/unused")
    host = json.loads(
        subprocess.run(
            ["nix", "eval", "--json", "--impure", "--expr",
             f"builtins.fromJSON (builtins.readFile {tmp_path / 'host-flake/host.json'})"],
            capture_output=True, text=True, check=True,
        ).stdout
    )
    assert host["config"]["home"] == "/home/zoë"
    assert host["config"]["data_dir"] == "/srv/café ${x}"
    assert host["config"]["uid"] >= 1000
    assert host["config"]["uid"] not in {entry.pw_uid for entry in ship.pwd.getpwall()}
    assert "builtins.readFile ./host.json" in (tmp_path / "host-flake/flake.nix").read_text()


def test_host_flake_refuses_a_machine_the_nix_packages_are_not_built_for(tmp_path, monkeypatch):
    """Intent (review of the Nix installer): an arm64 server stops before Nix, not in evaluation."""
    monkeypatch.setattr(ship, "HOST_FLAKE", tmp_path / "host-flake")
    monkeypatch.setattr(ship.platform, "machine", lambda: "aarch64")
    with pytest.raises(SystemExit, match="x86_64 only; this host is aarch64"):
        ship.write_host_flake({"crewship": {"user": "crew", "home": "/home/crew"}}, "path:/unused")
    assert not (tmp_path / "host-flake").exists()


