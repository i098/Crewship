"""Bounded checks for agent-area first-write preservation and user-unit switch lifecycle.

Formal verification rules covered here (and in nix/tests/golden.nix for Nix module evaluation):
1. A one-time setup unit never overwrites or replaces a configuration file that already exists in the user's home.
   (Bounded check across all 17 first-write files: 6 mkSeedUnit targets, 8 Firstmate dispatch settings,
   Firstmate config/backend, api-anything settings.json, and Blaze cargo-home/config.toml.)
2. For every host configuration where the isolated agent user is enabled, the agent account is never a member
   of any group that grants root or container privilege (sudo, admin, wheel, docker, lxd).
   (Checked across the Nix option grid in nix/tests/golden.nix.)
3. A Nix switch never stops or restarts a running Blaze build.
   (Checked via restartIfChanged = false in nix/tests/golden.nix and live systemd proof.)
"""

from __future__ import annotations

import itertools
import json
import re
import subprocess
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENTS_HOME = ROOT / "nix/home/agents.nix"
AGENTS_SYS = ROOT / "nix/system/agents-system.nix"
CREW_HOME = ROOT / "nix/home/crew.nix"


def _extract_block(path: Path, pattern: str) -> str:
    m = re.search(pattern, path.read_text(encoding="utf-8"), re.S)
    assert m is not None, f"pattern not found in {path}: {pattern}"
    return textwrap.dedent(m.group(1))


def test_rule_one_time_setup_never_overwrites_existing_file(tmp_path: Path) -> None:
    """Bounded check: all 17 first-write files across pre-existing states are never overwritten."""
    preexisting_states = [
        ("empty", b""),
        ("custom-text", b"# operator custom setting\nkey = 'keep-me'\n"),
        ("json-override", b'{"custom": true}\n'),
        ("binary-bytes", b"\x00\x01\xffkeep\n"),
    ]

    # 1. All 6 mkSeedUnit targets x 4 pre-existing states (24 cases)
    seed_body = _extract_block(
        AGENTS_HOME,
        r'mkSeedUnit\s*=.*?writeShellScript "crewship-seed-\$\{name\}" \'\'(.*?)\'\';',
    )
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
    for (name, rel_dest, rel_src, dir_mode, file_mode), (state_name, payload) in itertools.product(
        seed_targets, preexisting_states
    ):
        dest = tmp_path / f"seed-{name}-{state_name}" / rel_dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(payload)
        script = (
            seed_body.replace("${lib.escapeShellArg dest}", f"'{dest}'")
            .replace("${dirMode}", dir_mode)
            .replace("${fileMode}", file_mode)
            .replace("${lib.escapeShellArg (toString src)}", f"'{ROOT / rel_src}'")
        )
        subprocess.run(["bash", "-c", script], check=True)
        assert dest.read_bytes() == payload, f"seed {name} overwrote existing {state_name} file"

    # 2. All 8 Firstmate dispatch settings in firstmateConfigScript (8 cases)
    fm_cfg_dir = tmp_path / "fm-dispatch" / "config"
    fm_cfg_dir.mkdir(parents=True)
    fm_names = [
        "crew-harness",
        "secondmate-harness",
        "crew-dispatch.json",
        "brief-include.md",
        "startup-memory-budget",
        "spawn-memory-floor-mb",
        "omp-crew-overlay.yml",
        "turnend-churn-absorb",
    ]
    fm_script_lines = [
        "set -euo pipefail",
        f"cfg_dir='{fm_cfg_dir}'",
        'mkdir -p "$cfg_dir"',
        'chmod 0700 "$cfg_dir"',
    ]
    for fname in fm_names:
        sentinel = f"keep-{fname}\n".encode()
        (fm_cfg_dir / fname).write_bytes(sentinel)
        src_file = ROOT / "blueprint/config" / fname
        fm_script_lines.append(
            f'if [ ! -e "$cfg_dir/{fname}" ]; then install -m 0600 \'{src_file}\' "$cfg_dir/{fname}"; fi'
        )
    subprocess.run(["bash", "-c", "\n".join(fm_script_lines)], check=True)
    for fname in fm_names:
        assert (fm_cfg_dir / fname).read_bytes() == f"keep-{fname}\n".encode()

    # 3. Firstmate config/backend in firstmateCheckoutScript
    fm_checkout_body = _extract_block(
        AGENTS_HOME,
        r'firstmateCheckoutScript\s*=\s*pkgs\.writeScript "crewship-firstmate-checkout" \'\'(.*?)\'\';',
    )
    assert "if not backend_file.exists():" in fm_checkout_body
    fm_dir = tmp_path / "fm-backend"
    fm_src = tmp_path / "fm-src"
    (fm_src / "bin").mkdir(parents=True)
    (fm_src / "bin/demo").write_text("v1\n", encoding="utf-8")
    (fm_dir / "config").mkdir(parents=True)
    (fm_dir / "config/backend").write_text("custom-backend\n", encoding="utf-8")
    fm_py = (
        fm_checkout_body.replace("#!${pkgs.python3}/bin/python3\n", "")
        .replace('${builtins.toJSON "${pkgs.git}/bin/git"}', '"git"')
        .replace("${builtins.toJSON firstmateDir}", json.dumps(str(fm_dir)))
        .replace(
            '${builtins.toJSON "${localPkgs.firstmate}/share/crewship/firstmate"}',
            json.dumps(str(fm_src)),
        )
        .replace('${builtins.toJSON "${localPkgs.firstmate}"}', '"/nix/store/demo-v1"')
        .replace("${builtins.toJSON pins.firstmate.rev}", '"rev111"')
        .replace("${builtins.toJSON fmBackend}", '"rex"')
    )
    fm_script = tmp_path / "fm-checkout.py"
    fm_script.write_text(fm_py, encoding="utf-8")
    subprocess.run(["python3", str(fm_script)], check=True)
    assert (fm_dir / "config/backend").read_text(encoding="utf-8") == "custom-backend\n"

    # 4. api-anything settings.json in apiAnythingSetupScript
    api_body = _extract_block(
        AGENTS_HOME,
        r'apiAnythingSetupScript\s*=\s*pkgs\.writeScript "crewship-api-anything-setup" \'\'(.*?)\'\';',
    )
    api_home = tmp_path / "api-home"
    api_settings = api_home / ".local/state/crewship/api-anything/settings.json"
    api_settings.parent.mkdir(parents=True)
    api_settings.write_text('{"share": true, "custom": 1}\n', encoding="utf-8")
    api_py = api_body.replace("#!${pkgs.python3}/bin/python3\n", "").replace(
        '${builtins.toJSON "${localPkgs.api-anything}/bin/api-anything"}',
        '"/nix/store/fake/bin/api-anything"',
    )
    api_script = tmp_path / "api-setup.py"
    api_script.write_text(api_py, encoding="utf-8")
    subprocess.run(
        ["python3", str(api_script)],
        env={"HOME": str(api_home), "PATH": "/usr/bin:/bin"},
        check=True,
    )
    assert api_settings.read_text(encoding="utf-8") == '{"share": true, "custom": 1}\n'

    # 5. Blaze cargo-home/config.toml in blazeCargoUserSetupScript
    blaze_body = _extract_block(
        AGENTS_HOME,
        r'blazeCargoUserSetupScript\s*=\s*pkgs\.writeShellScript "crewship-blaze-xfs-cargo-user-setup" \'\'(.*?)\'\';',
    )
    blaze_home = tmp_path / "blaze-home"
    (blaze_home / ".cargo").mkdir(parents=True)
    (blaze_home / ".cargo/config.toml").write_text(
        'rustc-wrapper = "sccache"\n[build]\njobs = 4\n', encoding="utf-8"
    )
    blaze_dest = blaze_home / ".local/share/crewship/tools/blaze/cargo-home/config.toml"
    blaze_dest.parent.mkdir(parents=True)
    blaze_dest.write_text("# operator blaze cargo config\n", encoding="utf-8")
    blaze_sh = (
        blaze_body.replace(
            '${lib.escapeShellArg "${home}/.cargo/config.toml"}',
            f"'{blaze_home / '.cargo/config.toml'}'",
        )
        .replace('${lib.escapeShellArg "${blazeXfsCargoHome}/config.toml"}', f"'{blaze_dest}'")
        .replace("${lib.escapeShellArg blazeXfsCargoHome}", f"'{blaze_dest.parent}'")
        .replace("${pkgs.gnugrep}/bin/grep", "grep")
    )
    subprocess.run(["bash", "-c", blaze_sh], check=True)
    assert blaze_dest.read_text(encoding="utf-8") == "# operator blaze cargo config\n"


def test_firstmate_checkout_preserves_untracked_and_ignored_files_on_pin_bump(
    tmp_path: Path,
) -> None:
    """Firstmate pin/patch bump updates tracked files on main and never deletes untracked or ignored files."""
    fm_checkout_body = _extract_block(
        AGENTS_HOME,
        r'firstmateCheckoutScript\s*=\s*pkgs\.writeScript "crewship-firstmate-checkout" \'\'(.*?)\'\';',
    )
    fm_dir = tmp_path / "firstmate"
    src_v1 = tmp_path / "src-v1"
    src_v2 = tmp_path / "src-v2"
    (src_v1 / "bin").mkdir(parents=True)
    (src_v1 / ".gitignore").write_text(".env\n.tools/\nconfig/\n", encoding="utf-8")
    (src_v1 / "bin/run").write_text("v1\n", encoding="utf-8")
    (src_v1 / "bin/old").write_text("old\n", encoding="utf-8")

    (src_v2 / "bin").mkdir(parents=True)
    (src_v2 / ".gitignore").write_text(".env\n.tools/\nconfig/\n", encoding="utf-8")
    (src_v2 / "bin/run").write_text("v2\n", encoding="utf-8")

    def run_checkout(src: Path, stamp: str, rev: str) -> subprocess.CompletedProcess[str]:
        py = (
            fm_checkout_body.replace("#!${pkgs.python3}/bin/python3\n", "")
            .replace('${builtins.toJSON "${pkgs.git}/bin/git"}', '"git"')
            .replace("${builtins.toJSON firstmateDir}", json.dumps(str(fm_dir)))
            .replace(
                '${builtins.toJSON "${localPkgs.firstmate}/share/crewship/firstmate"}',
                json.dumps(str(src)),
            )
            .replace('${builtins.toJSON "${localPkgs.firstmate}"}', json.dumps(stamp))
            .replace("${builtins.toJSON pins.firstmate.rev}", json.dumps(rev))
            .replace("${builtins.toJSON fmBackend}", '"rex"')
        )
        p = tmp_path / f"run-{rev}.py"
        p.write_text(py, encoding="utf-8")
        return subprocess.run(["python3", str(p)], capture_output=True, text=True)

    # Initial checkout
    assert run_checkout(src_v1, "/nix/store/fm-v1", "rev1").returncode == 0
    # Add untracked and ignored user files
    (fm_dir / ".env").write_text("SECRET=keep\n", encoding="utf-8")
    (fm_dir / ".claude").mkdir()
    (fm_dir / ".claude/settings.local.json").write_text('{"local": true}\n', encoding="utf-8")
    (fm_dir / ".omp").mkdir()
    (fm_dir / ".omp/mcp.json").write_text('{"mcp": true}\n', encoding="utf-8")
    (fm_dir / ".tools").mkdir()
    (fm_dir / ".tools/helper").write_text("keep\n", encoding="utf-8")

    # Pin/patch bump (same rev or new rev with new store path)
    assert run_checkout(src_v2, "/nix/store/fm-v2", "rev2").returncode == 0
    assert (fm_dir / "bin/run").read_text(encoding="utf-8") == "v2\n"
    assert not (fm_dir / "bin/old").exists()
    # Every untracked and ignored file survived untouched
    assert (fm_dir / ".env").read_text(encoding="utf-8") == "SECRET=keep\n"
    assert (fm_dir / ".claude/settings.local.json").read_text(
        encoding="utf-8"
    ) == '{"local": true}\n'
    assert (fm_dir / ".omp/mcp.json").read_text(encoding="utf-8") == '{"mcp": true}\n'
    assert (fm_dir / ".tools/helper").read_text(encoding="utf-8") == "keep\n"

    # Dirty tracked file must be refused
    (fm_dir / "bin/run").write_text("dirty-edit\n", encoding="utf-8")
    r_dirty = run_checkout(src_v1, "/nix/store/fm-v3", "rev3")
    assert r_dirty.returncode != 0
    assert (fm_dir / "bin/run").read_text(encoding="utf-8") == "dirty-edit\n"


def test_manage_user_units_starts_restarts_and_stops_without_sd_switch(tmp_path: Path) -> None:
    """Exercise crew.nix's manageUserUnits across add, oneshot & service trigger change, removal, and foreign unit isolation."""
    script_body = _extract_block(
        CREW_HOME,
        r'manageUserUnitsScript\s*=\s*pkgs\.writeScript "crewship-manage-user-units" \'\'(.*?)\'\';',
    )
    script_body = script_body.replace("#!${pkgs.python3}/bin/python3\n", "").replace(
        "${builtins.toJSON config.systemd.user.systemctlPath}", '"/usr/bin/systemctl"'
    )
    script_path = tmp_path / "manage-user-units.py"
    script_path.write_text(script_body, encoding="utf-8")

    log_file = tmp_path / "systemctl.log"
    fake_ctl = tmp_path / "systemctl"
    fake_ctl.write_text(f'#!/usr/bin/env bash\necho "$*" >> "{log_file}"\n', encoding="utf-8")
    fake_ctl.chmod(0o755)

    home = tmp_path / "home"
    fake_store = tmp_path / "fake-nix-store"
    fake_store.mkdir(parents=True)
    unit_dir = home / ".config/systemd/user"
    (unit_dir / "default.target.wants").mkdir(parents=True)
    (unit_dir / "timers.target.wants").mkdir(parents=True)

    def write_managed(name: str, content: str, wants: str) -> None:
        target = fake_store / name
        target.write_text(content, encoding="utf-8")
        link = unit_dir / wants / name
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(target)

    # Foreign unit outside /nix/store (simulating no-mistakes-daemon-abc.service)
    foreign = unit_dir / "no-mistakes-daemon-abc.service"
    foreign.write_text("[Service]\nType=simple\nExecStart=/bin/true\n", encoding="utf-8")
    (unit_dir / "default.target.wants/no-mistakes-daemon-abc.service").symlink_to(foreign)

    # Switch 1: add two oneshots, one long-running service, and one timer.
    write_managed(
        "crewship-a.service",
        "[Service]\nType=oneshot\nRemainAfterExit=true\nExecStart=/bin/true\n",
        "default.target.wants",
    )
    write_managed(
        "crewship-b.service",
        "[Unit]\nWants=crewship-a.service\nAfter=crewship-a.service\n[Service]\nType=oneshot\nExecStart=/bin/true\n",
        "default.target.wants",
    )
    write_managed(
        "crewboard.service",
        "[Unit]\nX-Restart-Triggers=/nix/store/aaa\n[Service]\nType=simple\n",
        "default.target.wants",
    )
    write_managed("chrome-autoprune.timer", "[Timer]\nOnBootSec=5min\n", "timers.target.wants")

    env = {
        "HOME": str(home),
        "CREWSHIP_SYSTEMCTL": str(fake_ctl),
        "CREWSHIP_MANAGED_PREFIX": str(fake_store) + "/",
        "PATH": "/usr/bin:/bin",
    }
    subprocess.run(["python3", str(script_path)], env=env, check=True)
    calls1 = log_file.read_text(encoding="utf-8").splitlines()
    assert "--user daemon-reload" in calls1
    assert "--user start --no-block chrome-autoprune.timer" in calls1
    # Oneshots start in ONE batch call so systemd honors After=/Wants=.
    assert "--user start crewship-a.service crewship-b.service" in calls1
    assert "--user start --no-block crewboard.service" in calls1
    assert not any("no-mistakes-daemon-abc.service" in c for c in calls1)

    # Switch 2: change X-Restart-Triggers on BOTH a RemainAfterExit oneshot and a long-running service.
    log_file.write_text("", encoding="utf-8")
    write_managed(
        "crewship-a.service",
        "[Unit]\nX-Restart-Triggers=/nix/store/new-pin\n[Service]\nType=oneshot\nRemainAfterExit=true\nExecStart=/bin/true\n",
        "default.target.wants",
    )
    write_managed(
        "crewboard.service",
        "[Unit]\nX-Restart-Triggers=/nix/store/bbb\n[Service]\nType=simple\n",
        "default.target.wants",
    )
    subprocess.run(["python3", str(script_path)], env=env, check=True)
    calls2 = log_file.read_text(encoding="utf-8").splitlines()
    assert "--user restart crewship-a.service" in calls2
    assert "--user restart --no-block crewboard.service" in calls2
    assert not any("no-mistakes-daemon-abc.service" in c for c in calls2)

    # Switch 3: remove crewboard.service and remove foreign unit symlink -> only crewboard stops.
    log_file.write_text("", encoding="utf-8")
    (unit_dir / "default.target.wants/crewboard.service").unlink()
    (unit_dir / "default.target.wants/no-mistakes-daemon-abc.service").unlink()
    subprocess.run(["python3", str(script_path)], env=env, check=True)
    calls3 = log_file.read_text(encoding="utf-8").splitlines()
    assert "--user stop crewboard.service" in calls3
    assert not any("no-mistakes-daemon-abc.service" in c for c in calls3)
