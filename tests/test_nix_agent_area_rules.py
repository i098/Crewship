"""Bounded checks for the three agent-area Nix invariants.

Rules checked:
1. A one-time setup unit never overwrites or replaces a configuration file that already exists in the user's home.
2. For every host configuration where the isolated agent user is enabled, the agent account has no supplementary groups that grant root or container privilege (sudo, admin, wheel, docker, lxd).
3. For every host configuration with Blaze XFS enabled, blaze-pinned.service sets restartIfChanged = false so a Nix switch never stops an in-flight Blaze build.
"""

from __future__ import annotations

import itertools
import re
import subprocess
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENTS_HOME = ROOT / "nix/home/agents.nix"
AGENTS_SYS = ROOT / "nix/system/agents-system.nix"
CREW_HOME = ROOT / "nix/home/crew.nix"


def _extract_seed_shell_body() -> str:
    text = AGENTS_HOME.read_text(encoding="utf-8")
    m = re.search(
        r'mkSeedUnit\s*=.*?writeShellScript "crewship-seed-\$\{name\}" \'\'(.*?)\'\';',
        text,
        re.S,
    )
    assert m is not None, "mkSeedUnit script not found in nix/home/agents.nix"
    return m.group(1)


def test_rule_one_time_setup_never_overwrites_existing_file(tmp_path: Path) -> None:
    """Bounded check: all 6 first-write seed targets x 4 pre-existing file states (24 cases)."""
    body = _extract_seed_shell_body()
    seed_targets = [
        ("omp-config", ".omp/agent/config.yml", "blueprint/config/omp.yml", "0700", "0600"),
        ("omp-lsp", ".omp/agent/lsp.json", "blueprint/config/omp-lsp.json", "0700", "0600"),
        (
            "no-mistakes-config",
            ".no-mistakes/config.yaml",
            "blueprint/config/no-mistakes.yaml",
            "0700",
            "0600",
        ),
        ("acpx-config", ".acpx/config.json", "blueprint/config/acpx.json", "0700", "0600"),
        (
            "chat-concord",
            ".config/concord/config.toml",
            "blueprint/config/concord.toml",
            "0755",
            "0644",
        ),
        ("chat-slk", ".config/slk/config.toml", "blueprint/config/slk.toml", "0755", "0644"),
    ]
    preexisting_states = [
        ("empty", b""),
        ("custom-text", b"# operator custom setting\nkey = 'keep-me'\n"),
        ("json-override", b'{"custom": true}\n'),
        ("binary-bytes", b"\x00\x01\xffkeep\n"),
    ]
    for (name, rel_dest, rel_src, dir_mode, file_mode), (state_name, payload) in itertools.product(
        seed_targets, preexisting_states
    ):
        home = tmp_path / f"{name}-{state_name}"
        dest = home / rel_dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        src = ROOT / rel_src
        script = (
            body.replace("${lib.escapeShellArg dest}", f"'{dest}'")
            .replace("${dirMode}", dir_mode)
            .replace("${fileMode}", file_mode)
            .replace("${lib.escapeShellArg (toString src)}", f"'{src}'")
        )
        subprocess.run(["bash", "-c", script], check=True)
        assert dest.read_bytes() == payload, f"seed {name} overwrote existing {state_name} file"


def test_rule_agent_account_never_in_privileged_groups() -> None:
    """Bounded check: agent user definition in nix/system/agents-system.nix grants zero privileged groups."""
    text = AGENTS_SYS.read_text(encoding="utf-8")
    m = re.search(r"users\.users\s*=\s*lib\.mkIf\s+agentCfg\.enable\s*\{(.*?)\n  \};", text, re.S)
    assert m is not None, "agent user block missing in nix/system/agents-system.nix"
    block = m.group(1)
    eg = re.search(r"extraGroups\s*=\s*\[([^\]]*)\];", block)
    assert eg is not None, "agent user must explicitly declare extraGroups = [ ]"
    groups = re.findall(r'"([^"]+)"', eg.group(1))
    privileged = {"sudo", "admin", "wheel", "docker", "lxd"}
    assert not (privileged & set(groups)), f"agent user has privileged groups: {groups}"


def test_rule_blaze_daemon_never_restarts_on_switch() -> None:
    """Bounded check: blaze-pinned service declares restartIfChanged = false and uses bin/blaze-bin."""
    text = AGENTS_SYS.read_text(encoding="utf-8")
    m = re.search(r"blaze-pinned\s*=\s*\{(.*?)\n    \};", text, re.S)
    assert m is not None, "blaze-pinned service missing in nix/system/agents-system.nix"
    block = m.group(1)
    assert re.search(r"\brestartIfChanged\s*=\s*false;", block), (
        "blaze-pinned.service must set restartIfChanged = false"
    )
    assert "/bin/blaze-bin serve" in block, "blaze-pinned.service must execute bin/blaze-bin serve"


def test_manage_user_units_starts_restarts_and_stops_without_sd_switch(tmp_path: Path) -> None:
    """Exercise crew.nix's manageUserUnits script across initial add, X-Restart-Triggers update, and removal."""
    text = CREW_HOME.read_text(encoding="utf-8")
    m = re.search(
        r'manageUserUnitsScript\s*=\s*pkgs\.writeScript "crewship-manage-user-units" \'\'(.*?)\'\';',
        text,
        re.S,
    )
    assert m is not None, "manageUserUnitsScript not found in nix/home/crew.nix"
    script_body = (
        textwrap.dedent(m.group(1))
        .replace("#!${pkgs.python3}/bin/python3\n", "")
        .replace("${builtins.toJSON config.systemd.user.systemctlPath}", '"/usr/bin/systemctl"')
    )
    script_path = tmp_path / "manage-user-units.py"
    script_path.write_text(script_body, encoding="utf-8")

    log_file = tmp_path / "systemctl.log"
    fake_ctl = tmp_path / "systemctl"
    fake_ctl.write_text(f'#!/usr/bin/env bash\necho "$*" >> "{log_file}"\n', encoding="utf-8")
    fake_ctl.chmod(0o755)

    home = tmp_path / "home"
    unit_dir = home / ".config/systemd/user"
    (unit_dir / "default.target.wants").mkdir(parents=True)
    (unit_dir / "timers.target.wants").mkdir(parents=True)

    def write_unit(name: str, content: str, wants: str) -> None:
        (unit_dir / name).write_text(content, encoding="utf-8")
        link = unit_dir / wants / name
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(unit_dir / name)

    # Switch 1: add oneshot setup, long-running service, and timer.
    write_unit(
        "crewship-seed.service",
        "[Service]\nType=oneshot\nExecStart=/bin/true\n",
        "default.target.wants",
    )
    write_unit(
        "crewboard.service",
        "[Unit]\nX-Restart-Triggers=/nix/store/aaa\n[Service]\nType=simple\n",
        "default.target.wants",
    )
    write_unit("chrome-autoprune.timer", "[Timer]\nOnBootSec=5min\n", "timers.target.wants")

    env = {"HOME": str(home), "CREWSHIP_SYSTEMCTL": str(fake_ctl), "PATH": "/usr/bin:/bin"}
    subprocess.run(["python3", str(script_path)], env=env, check=True)
    calls1 = log_file.read_text(encoding="utf-8").splitlines()
    assert "--user daemon-reload" in calls1
    assert "--user start --no-block chrome-autoprune.timer" in calls1
    assert "--user start crewship-seed.service" in calls1
    assert "--user start --no-block crewboard.service" in calls1

    # Switch 2: change X-Restart-Triggers on crewboard.service -> must restart, not merely start.
    log_file.write_text("", encoding="utf-8")
    write_unit(
        "crewboard.service",
        "[Unit]\nX-Restart-Triggers=/nix/store/bbb\n[Service]\nType=simple\n",
        "default.target.wants",
    )
    subprocess.run(["python3", str(script_path)], env=env, check=True)
    calls2 = log_file.read_text(encoding="utf-8").splitlines()
    assert "--user restart --no-block crewboard.service" in calls2

    # Switch 3: remove crewboard.service -> must stop it.
    log_file.write_text("", encoding="utf-8")
    (unit_dir / "default.target.wants/crewboard.service").unlink()
    subprocess.run(["python3", str(script_path)], env=env, check=True)
    calls3 = log_file.read_text(encoding="utf-8").splitlines()
    assert "--user stop crewboard.service" in calls3
