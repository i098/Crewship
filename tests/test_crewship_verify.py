"""Tests for blueprint/maintenance/crewship-verify and post-switch rollback wiring."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
VERIFY_BIN = ROOT / "blueprint/maintenance/crewship-verify"
PULL_BIN = ROOT / "blueprint/maintenance/crewship-pull"
NIXOS_SWITCH_BIN = ROOT / "blueprint/maintenance/crewship-nixos-switch"
OLD_SPECTRUM = '{"name": "spectrum-ts", "version": "0.4.1"}\n'
BOOTSTRAP_BIN = ROOT / "blueprint/nix/bootstrap.sh"
RESTORE_BIN = ROOT / "blueprint/maintenance/crewship-restore-pre-nix-paths"
FLEET_NIX_CONF = (
    "experimental-features = nix-command flakes\nmax-jobs = "
    + re.search(r"max-jobs = (?:lib.mkDefault )?(\d+);", (ROOT / "nix/cache.nix").read_text(encoding="utf-8"))[1]
    + "\n"
)


def _q(value: object) -> str:
    return shlex.quote(str(value))


def _write_exe(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _setup_valid_root(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "root"
    home = root / "home/crew"
    home.mkdir(parents=True)
    home.chmod(0o700)

    for rel in (".omp", ".omp/antigravity-cli", ".config/crewship"):
        d = home / rel
        d.mkdir(parents=True, exist_ok=True)
        d.chmod(0o700)

    (root / "etc").mkdir(parents=True, exist_ok=True)
    (root / "etc/passwd").write_text("crew:x:1000:1000::/home/crew:/bin/bash\n", encoding="utf-8")
    (root / "etc/group").write_text("crew:x:1000:\n", encoding="utf-8")

    (home / ".local/bin").mkdir(parents=True)
    (home / ".local/bin/btop").write_text("#!/bin/sh\n", encoding="utf-8")
    (home / ".profile").write_text(
        'export PATH="$HOME/.local/bin:$PATH"\n'
        'export CHROME_DEVTOOLS_AXI_MCP_PATH="$HOME/.local/bin/chrome-devtools-mcp"\n'
        'export BLAZE_CACHE_MAX="${BLAZE_CACHE_MAX:-20G}"\n',
        encoding="utf-8",
    )
    (home / ".config/systemd/user").mkdir(parents=True)
    (home / ".config/systemd/user/chrome-autoprune.service").write_text(
        "[Service]\nExecStart=/home/crew/pruner --apply\n",
        encoding="utf-8",
    )

    for rel, val in (
        ("proc/sys/fs/suid_dumpable", "0\n"),
        ("proc/sys/net/ipv4/conf/all/log_martians", "1\n"),
        ("proc/sys/net/ipv4/conf/default/log_martians", "1\n"),
        (
            "proc/self/mountinfo",
            "36 1 0:35 / / rw,relatime - ext4 /dev/root rw\n"
            "37 1 0:36 / /tmp rw,nosuid,nodev,relatime - tmpfs tmpfs rw\n"
            "38 1 0:35 /var/tmp /var/tmp rw,nosuid,nodev,noexec,relatime - ext4 /dev/root rw\n",
        ),
    ):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(val, encoding="utf-8")

    stub_bin = tmp_path / "stubs"
    _write_exe(
        stub_bin / "systemctl",
        """#!/bin/sh
if [ "$1" = "is-active" ] && [ "$2" = "--quiet" ]; then exit 0; fi
if [ "$1" = "--user" ] && [ "$2" = "show" ]; then printf 'ActiveState=active\nSubState=running\n'; exit 0; fi
exit 0
""",
    )
    _write_exe(stub_bin / "ss", "#!/bin/sh\necho 'LISTEN 0 128 127.0.0.1:6080 0.0.0.0:*'\n")
    _write_exe(stub_bin / "nft", "#!/bin/sh\nexit 1\n")
    _write_exe(stub_bin / "ufw", "#!/bin/sh\necho 'Status: active'\n")
    _write_exe(
        stub_bin / "runuser",
        """#!/bin/sh
shift 3
exec "$@"
""",
    )

    update_rights_script = tmp_path / "update-rights/check.sh"
    _write_exe(update_rights_script, "#!/bin/sh\nprintf 'ok package 0.8.20~alpha.220\\n'\n")

    cfg_path = tmp_path / "verify.json"
    cfg = {
        "user": "crew",
        "group": "crew",
        "uid": 1000,
        "home": "/home/crew",
        "workspace": "/home/crew/Dev",
        "data_dir": "",
        "start_services": True,
        "manage_profile_path": True,
        "lockdown_private_home": True,
        "lockdown_sysctl": True,
        "lockdown_tmp_mounts": True,
        "lockdown_tmp_noexec": False,
        "lockdown_var_tmp_noexec": True,
        "profiles": {
            "agents": True,
            "desktop": True,
            "docker": False,
            "firstmate": False,
            "browser_prune_enabled": True,
        },
        "desktop_novnc_port": 6080,
        "desktop_vnc_rfb_port": 5901,
        "bulk_env_keys": ["BLAZE_CACHE_MAX"],
        "expected_user_units": ["rex.socket"],
        "expected_paths": ["/home/crew/.local/bin/btop"],
        "infinitary_account": "crew",
        "update_rights_script": str(update_rights_script),
    }
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    return root, cfg_path, stub_bin


def _run_verify(
    root: Path,
    cfg_path: Path,
    stub_bin: Path,
    extra_env: dict[str, str] | None = None,
    verify_bin: Path = VERIFY_BIN,
) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PATH": f"{stub_bin}:{os.environ['PATH']}", **(extra_env or {})}
    return subprocess.run(
        [sys.executable, str(verify_bin), "--config", str(cfg_path), "--root", str(root)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_crewship_verify_help_exits_zero() -> None:
    assert stat.S_IMODE(VERIFY_BIN.stat().st_mode) & 0o111
    res = subprocess.run(
        [sys.executable, str(VERIFY_BIN), "--help"], capture_output=True, text=True, check=False
    )
    assert res.returncode == 0
    assert "crewship-verify" in res.stdout


def test_verify_checks_the_managed_docker_root_not_the_host_file(tmp_path: Path) -> None:
    root, cfg_path, stub_bin = _setup_valid_root(tmp_path)
    cfg = json.loads(cfg_path.read_text())
    cfg["profiles"]["docker"] = True
    cfg.update(data_dir="/mnt/data", docker_config="/nix/store/ci-daemon.json", docker_data_root="/sdb-disk/docker")
    cfg_path.write_text(json.dumps(cfg))
    (root / "mnt/data").mkdir(parents=True)
    managed = root / cfg["docker_config"].lstrip("/")
    managed.parent.mkdir(parents=True)
    managed.write_text('{"data-root":"/sdb-disk/docker"}')
    result = _run_verify(root, cfg_path, stub_bin)
    assert result.returncode == 0, result.stderr

    managed.write_text('{"data-root":"/mnt/data/docker"}')
    result = _run_verify(root, cfg_path, stub_bin)
    assert result.returncode == 1
    assert "data-root is '/mnt/data/docker', expected '/sdb-disk/docker'" in result.stderr


def test_crewship_verify_checks_tmp_mount_flags(tmp_path: Path) -> None:
    root, cfg_path, stub_bin = _setup_valid_root(tmp_path)
    ok = _run_verify(root, cfg_path, stub_bin)
    assert ok.returncode == 0, ok.stderr

    mountinfo = root / "proc/self/mountinfo"
    base = "36 1 0:35 / / rw,relatime - ext4 /dev/root rw\n"
    good_var = "38 1 0:35 /var/tmp /var/tmp rw,nosuid,nodev,noexec,relatime - ext4 /dev/root rw\n"
    good_tmp = "37 1 0:36 / /tmp rw,nosuid,nodev,noexec,relatime - tmpfs tmpfs rw\n"

    mountinfo.write_text(
        base
        + "37 1 0:36 / /tmp rw,nosuid,nodev,relatime - tmpfs tmpfs rw\n"
        + "38 1 0:35 /var/tmp /var/tmp rw,relatime - ext4 /dev/root rw\n",
        encoding="utf-8",
    )
    bad_var = _run_verify(root, cfg_path, stub_bin)
    assert bad_var.returncode == 1
    assert "mount /var/tmp lacks nosuid,nodev,noexec" in bad_var.stderr

    mountinfo.write_text(base + "37 1 0:36 / /tmp rw,nosuid,nodev,relatime - tmpfs tmpfs rw\n" + good_var, encoding="utf-8")
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["lockdown_tmp_noexec"] = True
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    bad_tmp = _run_verify(root, cfg_path, stub_bin)
    assert bad_tmp.returncode == 1
    assert "mount /tmp lacks noexec" in bad_tmp.stderr

    mountinfo.write_text(base + good_tmp + good_var, encoding="utf-8")
    ok_tmp = _run_verify(root, cfg_path, stub_bin)
    assert ok_tmp.returncode == 0, ok_tmp.stderr

    cfg["lockdown_tmp_mounts"] = False
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    mountinfo.write_text(base, encoding="utf-8")
    skipped = _run_verify(root, cfg_path, stub_bin)
    assert skipped.returncode == 0, skipped.stderr

    cfg["lockdown_tmp_mount"] = True
    cfg["lockdown_var_tmp_mount"] = False
    cfg["lockdown_tmp_noexec"] = True
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    mountinfo.write_text(base + good_tmp, encoding="utf-8")
    tmp_only_ok = _run_verify(root, cfg_path, stub_bin)
    assert tmp_only_ok.returncode == 0, tmp_only_ok.stderr

    mountinfo.write_text(base + "37 1 0:36 / /tmp rw,nosuid,nodev,relatime - tmpfs tmpfs rw\n", encoding="utf-8")
    tmp_only_bad = _run_verify(root, cfg_path, stub_bin)
    assert tmp_only_bad.returncode == 1
    assert "mount /tmp lacks noexec" in tmp_only_bad.stderr

    cfg["lockdown_tmp_mount"] = False
    cfg["lockdown_var_tmp_mount"] = True
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    mountinfo.write_text(base + good_var, encoding="utf-8")
    var_tmp_only_ok = _run_verify(root, cfg_path, stub_bin)
    assert var_tmp_only_ok.returncode == 0, var_tmp_only_ok.stderr

    mountinfo.write_text(base, encoding="utf-8")
    var_tmp_only_bad = _run_verify(root, cfg_path, stub_bin)
    assert var_tmp_only_bad.returncode == 1
    assert "/var/tmp is not a separate mount" in var_tmp_only_bad.stderr


def test_crewship_verify_passes_on_valid_host_and_catches_faults(tmp_path: Path) -> None:
    root, cfg_path, stub_bin = _setup_valid_root(tmp_path)
    ok = _run_verify(root, cfg_path, stub_bin)
    assert ok.returncode == 0, ok.stderr
    assert "crewship-verify: ok" in ok.stdout

    # Private home mode 0755 fails
    (root / "home/crew").chmod(0o755)
    bad_home = _run_verify(root, cfg_path, stub_bin)
    assert bad_home.returncode == 1
    assert "expected 0700" in bad_home.stderr
    (root / "home/crew").chmod(0o700)

    # Token directory mode 0755 fails
    (root / "home/crew/.omp/antigravity-cli").chmod(0o755)
    bad_tok = _run_verify(root, cfg_path, stub_bin)
    assert bad_tok.returncode == 1
    assert "antigravity-cli" in bad_tok.stderr
    (root / "home/crew/.omp/antigravity-cli").chmod(0o700)

    # Sysctl suid_dumpable=2 fails
    (root / "proc/sys/fs/suid_dumpable").write_text("2\n", encoding="utf-8")
    bad_sysctl = _run_verify(root, cfg_path, stub_bin)
    assert bad_sysctl.returncode == 1
    assert "fs.suid_dumpable" in bad_sysctl.stderr
    (root / "proc/sys/fs/suid_dumpable").write_text("0\n", encoding="utf-8")

    # Sysctl log_martians=0 fails
    (root / "proc/sys/net/ipv4/conf/all/log_martians").write_text("0\n", encoding="utf-8")
    bad_martians = _run_verify(root, cfg_path, stub_bin)
    assert bad_martians.returncode == 1
    assert "log_martians" in bad_martians.stderr
    (root / "proc/sys/net/ipv4/conf/all/log_martians").write_text("1\n", encoding="utf-8")

    # Public desktop listener fails
    _write_exe(stub_bin / "ss", "#!/bin/sh\necho 'LISTEN 0 128 0.0.0.0:6080 0.0.0.0:*'\n")
    bad_desk = _run_verify(root, cfg_path, stub_bin)
    assert bad_desk.returncode == 1
    assert "outside loopback" in bad_desk.stderr
    _write_exe(stub_bin / "ss", "#!/bin/sh\necho 'LISTEN 0 128 127.0.0.1:6080 0.0.0.0:*'\n")

    # Inactive user unit fails
    _write_exe(
        stub_bin / "systemctl",
        """#!/bin/sh
if [ "$1" = "is-active" ] && [ "$2" = "--quiet" ]; then exit 0; fi
if [ "$1" = "--user" ] && [ "$2" = "show" ]; then printf 'ActiveState=failed\nSubState=failed\n'; exit 0; fi
exit 0
""",
    )
    bad_unit = _run_verify(root, cfg_path, stub_bin)
    assert bad_unit.returncode == 1
    assert "rex.socket" in bad_unit.stderr
    _write_exe(
        stub_bin / "systemctl",
        """#!/bin/sh
if [ "$1" = "is-active" ] && [ "$2" = "--quiet" ]; then exit 0; fi
if [ "$1" = "--user" ] && [ "$2" = "show" ]; then printf 'ActiveState=active\nSubState=running\n'; exit 0; fi
exit 0
""",
    )

    # Missing expected path fails
    (root / "home/crew/.local/bin/btop").unlink()
    bad_path = _run_verify(root, cfg_path, stub_bin)
    assert bad_path.returncode == 1
    assert "missing expected outputs" in bad_path.stderr
    (root / "home/crew/.local/bin/btop").write_text("#!/bin/sh\n", encoding="utf-8")

    # Inactive firewall fails
    _write_exe(stub_bin / "ufw", "#!/bin/sh\necho 'Status: inactive'\n")
    bad_fw = _run_verify(root, cfg_path, stub_bin)
    assert bad_fw.returncode == 1
    assert "host firewall is not active" in bad_fw.stderr
    _write_exe(stub_bin / "ufw", "#!/bin/sh\necho 'Status: active'\n")

    # Refused Nix firewall ruleset fails even when UFW is still active; accepted ruleset passes.
    fw_etc = root / "etc/nftables.d/crewship-firewall.nft"
    fw_etc.parent.mkdir(parents=True, exist_ok=True)
    fw_etc.write_text("table inet crewship_firewall { # v2\n}\n", encoding="utf-8")
    fw_acc = root / "var/lib/crewship/firewall-accepted.nft"
    fw_acc.parent.mkdir(parents=True, exist_ok=True)
    fw_acc.write_text("table inet crewship_firewall { # v1\n}\n", encoding="utf-8")
    refused_fw = _run_verify(root, cfg_path, stub_bin)
    assert refused_fw.returncode == 1
    assert "was not accepted" in refused_fw.stderr
    fw_acc.write_text(fw_etc.read_text(encoding="utf-8"), encoding="utf-8")
    accepted_fw = _run_verify(root, cfg_path, stub_bin)
    assert accepted_fw.returncode == 0, accepted_fw.stderr
    fw_etc.unlink()
    fw_acc.unlink()

    # UID mismatch fails
    (root / "etc/passwd").write_text("crew:x:1001:1000::/home/crew:/bin/bash\n", encoding="utf-8")
    bad_uid = _run_verify(root, cfg_path, stub_bin)
    assert bad_uid.returncode == 1
    assert "uid is 1001, expected 1000" in bad_uid.stderr
    (root / "etc/passwd").write_text("crew:x:1000:1000::/home/crew:/bin/bash\n", encoding="utf-8")

    # Missing --apply in pruner unit fails
    pruner = root / "home/crew/.config/systemd/user/chrome-autoprune.service"
    pruner.write_text("[Service]\nExecStart=/home/crew/pruner\n", encoding="utf-8")
    bad_pruner = _run_verify(root, cfg_path, stub_bin)
    assert bad_pruner.returncode == 1
    assert "--apply" in bad_pruner.stderr
    pruner.write_text("[Service]\nExecStart=/home/crew/pruner --apply\n", encoding="utf-8")

    # Primary group mismatch fails
    (root / "etc/group").write_text("staff:x:1000:\n", encoding="utf-8")
    bad_gid = _run_verify(root, cfg_path, stub_bin)
    assert bad_gid.returncode == 1
    assert "primary group is 'staff', expected 'crew'" in bad_gid.stderr
    (root / "etc/group").write_text("crew:x:1000:\n", encoding="utf-8")

    # Missing bulk env key fails
    profile = root / "home/crew/.profile"
    orig_profile = profile.read_text(encoding="utf-8")
    profile.write_text(
        'export PATH="$HOME/.local/bin:$PATH"\n'
        'export CHROME_DEVTOOLS_AXI_MCP_PATH="$HOME/.local/bin/chrome-devtools-mcp"\n',
        encoding="utf-8",
    )
    bad_bulk = _run_verify(root, cfg_path, stub_bin)
    assert bad_bulk.returncode == 1
    assert "BLAZE_CACHE_MAX" in bad_bulk.stderr
    profile.write_text(orig_profile, encoding="utf-8")

    # Firstmate origin and omp-as-pi run through runuser when euid==0 (CREWSHIP_VERIFY_FORCE_RUNUSER=1)
    runuser_log = tmp_path / "runuser.log"
    _write_exe(
        stub_bin / "runuser",
        f"""#!/bin/sh
echo "$*" >> {_q(runuser_log)}
shift 3
exec "$@"
""",
    )
    fm_dir = root / "home/crew/Dev/firstmate"
    fm_dir.mkdir(parents=True)
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    subprocess.run(["git", "init", "-q", str(fm_dir)], env=git_env, check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(fm_dir),
            "remote",
            "add",
            "origin",
            "https://example.invalid/firstmate.git",
        ],
        check=True,
    )
    omp_check = root / "home/crew/.no-mistakes/omp-as-pi/omp-as-pi"
    _write_exe(
        omp_check,
        """#!/bin/sh
case ":$PATH:" in
  *":/home/crew/.local/bin:"*) exit 0 ;;
  *) echo "missing ~/.local/bin on PATH" >&2; exit 1 ;;
esac
""",
    )
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["profiles"]["firstmate"] = True
    cfg["firstmate_dir"] = "/home/crew/Dev/firstmate"
    cfg["firstmate_url"] = "https://example.invalid/firstmate.git"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")

    ok_ru = _run_verify(root, cfg_path, stub_bin, extra_env={"CREWSHIP_VERIFY_FORCE_RUNUSER": "1"})
    assert ok_ru.returncode == 0, ok_ru.stderr
    ru_lines = runuser_log.read_text(encoding="utf-8")
    assert "-u crew -- env" in ru_lines
    assert "omp-as-pi --omp-as-pi-check" in ru_lines
    assert "remote.origin.url" in ru_lines

    # Firstmate origin mismatch fails
    subprocess.run(
        [
            "git",
            "-C",
            str(fm_dir),
            "remote",
            "set-url",
            "origin",
            "https://example.invalid/wrong.git",
        ],
        check=True,
    )
    bad_fm = _run_verify(root, cfg_path, stub_bin, extra_env={"CREWSHIP_VERIFY_FORCE_RUNUSER": "1"})
    assert bad_fm.returncode == 1
    assert "firstmate origin URL" in bad_fm.stderr
    subprocess.run(
        [
            "git",
            "-C",
            str(fm_dir),
            "remote",
            "set-url",
            "origin",
            "https://example.invalid/firstmate.git",
        ],
        check=True,
    )

    # omp-as-pi preflight failure fails
    _write_exe(omp_check, "#!/bin/sh\necho 'bad omp' >&2\nexit 1\n")
    bad_omp = _run_verify(
        root, cfg_path, stub_bin, extra_env={"CREWSHIP_VERIFY_FORCE_RUNUSER": "1"}
    )
    assert bad_omp.returncode == 1
    assert "omp-as-pi preflight failed" in bad_omp.stderr
    _write_exe(omp_check, "#!/bin/sh\nexit 0\n")

    # Missing host command returns clean failure instead of FileNotFoundError traceback
    (stub_bin / "ufw").unlink()
    (stub_bin / "nft").unlink()
    no_fw_cmd = subprocess.run(
        [sys.executable, str(VERIFY_BIN), "--config", str(cfg_path), "--root", str(root)],
        env={**os.environ, "PATH": str(stub_bin)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert no_fw_cmd.returncode == 1
    assert "Traceback" not in no_fw_cmd.stderr
    assert "host firewall is not active" in no_fw_cmd.stderr


# Each SubState a unit can report, under the ActiveState it maps to, typed from
# state_translation_table in systemd v259 src/core/service.c, socket.c and timer.c.
SYSTEMD_STATES = {
    "service": {
        "inactive": "dead dead-before-auto-restart dead-resources-pinned",
        "activating": "condition start-pre start start-post auto-restart auto-restart-queued",
        "active": "running exited",
        "reloading": "reload reload-signal reload-notify reload-post",
        "refreshing": "refresh-extensions mounting",
        "deactivating": "stop stop-watchdog stop-sigterm stop-sigkill stop-post"
        " final-watchdog final-sigterm final-sigkill",
        "failed": "failed failed-before-auto-restart",
        "maintenance": "cleaning",
    },
    "socket": {
        "inactive": "dead",
        "activating": "start-pre start-open start-chown start-post",
        "active": "listening deferred running",
        "deactivating": "stop-pre stop-pre-sigterm stop-pre-sigkill stop-post"
        " final-sigterm final-sigkill",
        "failed": "failed",
        "maintenance": "cleaning",
    },
    "timer": {"inactive": "dead", "active": "waiting running elapsed", "failed": "failed"},
}
# The substates of a start, as opposed to the wait before an automatic restart.
START_SUBSTATES = {"condition", "start-pre", "start", "start-post", "start-open", "start-chown"}


def test_crewship_verify_fails_restart_loop_and_accepts_first_start(tmp_path: Path) -> None:
    """A user unit that systemd restarts automatically fails; one on its first start passes.

    Bug: a desktop VNC unit failed at every start after a reboot (NRestarts 54 in
    about five minutes), and verify passed it because `systemctl is-active` says
    "activating" during the wait between restarts. Bounded check: every
    (ActiveState, SubState) pair systemd v259 can report, with NRestarts 0, 1 and
    54 for services; sockets and timers have no NRestarts ("-").
    """
    root, cfg_path, stub_bin = _setup_valid_root(tmp_path)
    cases = [
        f"{kind}:{active}:{sub}:{restarts}"
        for kind, states in SYSTEMD_STATES.items()
        for active, subs in states.items()
        for sub in subs.split()
        for restarts in (("0", "1", "54") if kind == "service" else ("-",))
    ]
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["expected_user_units"] = cases
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    _write_exe(
        stub_bin / "systemctl",
        """#!/bin/sh
if [ "$1" = "is-active" ] && [ "$2" = "--quiet" ]; then exit 0; fi
for unit; do :; done
IFS=: read -r kind active sub restarts <<EOF
$unit
EOF
printf 'ActiveState=%s\\nSubState=%s\\n' "$active" "$sub"
[ "$restarts" = "-" ] || printf 'NRestarts=%s\\n' "$restarts"
""",
    )

    res = _run_verify(root, cfg_path, stub_bin)

    passing = {
        case
        for case in cases
        if case.split(":")[1] == "active"
        or (case.split(":")[2] in START_SUBSTATES and case.split(":")[3] in ("-", "0"))
    }
    failed = {
        line.split()[4]
        for line in res.stderr.splitlines()
        if line.startswith("crewship-verify: FAIL: user unit ")
    }
    assert res.returncode == 1
    assert failed == set(cases) - passing
    assert (
        "user unit service:activating:auto-restart:54 is restarting"
        " (auto-restart, 54 automatic restarts) (expected active)"
    ) in res.stderr


def _firewall_generations(
    tmp_path: Path, log_file: Path, new_firewall: bool
) -> tuple[dict[str, str], str, str]:
    """Give the old and the new system generation Crewship's nftables firewall or none.

    A generation with the firewall has its unit in /etc, and its load saved the accepted copy and
    stopped UFW's running rules. Activating a generation without it removes only the unit, as on a
    live host: system-manager never runs the stop command of a unit that a switch removes.
    Returns the release script's env and the shell commands that activate the old and the new generation.
    """
    unit = tmp_path / "etc/systemd/system/crewship-firewall.service"
    accepted = _accepted_copy(tmp_path)
    accepted.parent.mkdir(parents=True, exist_ok=True)
    unit.parent.mkdir(parents=True, exist_ok=True)
    stub_bin = tmp_path / "fw-bin"
    _write_exe(
        stub_bin / "ufw",
        f'#!/bin/sh\necho "ufw:$*" >> {_q(log_file)}\n[ "$1" != status ] || echo "Status: active"\n',
    )
    _write_exe(stub_bin / "ufw-init", f'#!/bin/sh\necho "ufw-init:$*" >> {_q(log_file)}\n')
    _write_exe(stub_bin / "nft", f'#!/bin/sh\necho "nft:$*" >> {_q(log_file)}\n')
    with_fw = f"touch {_q(unit)}; echo '    tcp dport {{ 22 }} accept' > {_q(accepted)}"
    without_fw = f"rm -f {_q(unit)}"
    if not new_firewall:
        subprocess.run(["sh", "-c", with_fw], check=True)
    env = {
        "CREWSHIP_FIREWALL_UNIT": str(unit),
        "CREWSHIP_FIREWALL_ACCEPTED": str(accepted),
        "CREWSHIP_UFW_BIN": str(stub_bin / "ufw"),
        "CREWSHIP_UFW_INIT": str(stub_bin / "ufw-init"),
        "CREWSHIP_NFT_BIN": str(stub_bin / "nft"),
        # Keep the test host's own sshd and sysctl files out of the release.
        "CREWSHIP_SSHD_BIN": "",
        "CREWSHIP_LOCKDOWN_SYSCTL": str(tmp_path / "no-lockdown.conf"),
    }
    if new_firewall:
        return env, without_fw, with_fw
    return env, with_fw, without_fw


def _accepted_copy(tmp_path: Path) -> Path:
    return tmp_path / "var/lib/crewship/firewall-accepted.nft"


def _assert_firewall_released(tmp_path: Path, events: list[str], after: str) -> None:
    """After the given activation, UFW runs again with the SSH port and the Nix firewall's state is gone."""
    assert not _accepted_copy(tmp_path).exists()
    start = events.index("ufw-init:start")
    assert start > events.index(after)
    assert events.index("ufw:allow 22/tcp comment Crewship SSH") > start
    assert events.index("nft:delete table inet crewship_firewall") > start


def _nix_env(store: Path, nix_conf: Path, log_file: Path, sys_old: Path, sys_profile: Path) -> str:
    """nix-env as pull, crewship-nixos-switch, and bootstrap run it: `-i <home>` enforces max-jobs for local
    user-environment builds, and `-p <profile>` handles `--switch-generation`, `--set`, and `--rollback` on
    `<profile>-N-link` symlinks (falling back to sys_old on `--rollback` only for direct-symlink callers)."""
    return f"""#!/bin/sh
if [ "$1" = -i ]; then
  out={_q(store)}/user-environment-$(basename "$2")
  jobs=$({{ cat {_q(nix_conf)}; printf '%s\\n' "${{NIX_CONFIG-}}"; }} | sed -n 's/^max-jobs = //p' | tail -n 1)
  if [ ! -e "$out" ] && [ "$jobs" = 0 ]; then
    echo "error: Cannot build '$out.drv'." >&2
    echo "       Reason: local builds are disabled (max-jobs = 0)" >&2
    exit 1
  fi
  touch "$out"
  echo "install:$(basename "$2")" >> {_q(log_file)}
  exit 0
fi
if [ "$1" = -p ]; then
  prof=$2; op=$3; arg=${{4-}}
  dir=$(dirname "$prof"); base=$(basename "$prof")
  case "$op" in
    --switch-generation)
      echo "switch-gen:$arg" >> {_q(log_file)}
      link="$dir/$base-$arg-link"
      [ -L "$link" ] || {{ echo "error: profile version $arg does not exist" >&2; exit 1; }}
      ln -sfn "$base-$arg-link" "$prof"
      exit 0
      ;;
    --set)
      echo "set:$(basename "$arg")" >> {_q(log_file)}
      [ "${{CREWSHIP_TEST_REFUSE_SET-}}" != 1 ] || {{ echo "error: refusing --set" >&2; exit 1; }}
      if [ -L "$prof" ] && [ "$(readlink -f "$prof")" = "$(readlink -f "$arg")" ]; then exit 0; fi
      max=0
      for f in "$dir/$base-"*-link; do
        [ -L "$f" ] || continue
        n=$(basename "$f"); n=${{n#"$base"-}}; n=${{n%-link}}
        case "$n" in *[!0-9]*|"") continue ;; esac
        [ "$n" -le "$max" ] || max=$n
      done
      next=$((max + 1))
      ln -sfn "$arg" "$dir/$base-$next-link"
      ln -sfn "$base-$next-link" "$prof"
      exit 0
      ;;
    --rollback)
      echo 'rollback:system' >> {_q(log_file)}
      cur_link=$(readlink "$prof" 2>/dev/null || true)
      cur_base=$(basename "$cur_link")
      case "$cur_base" in
        "$base"-*-link)
          cur=${{cur_base#"$base"-}}; cur=${{cur%-link}}
          prev=0
          for f in "$dir/$base-"*-link; do
            [ -L "$f" ] || continue
            n=$(basename "$f"); n=${{n#"$base"-}}; n=${{n%-link}}
            case "$n" in *[!0-9]*|"") continue ;; esac
            if [ "$n" -lt "$cur" ] && [ "$n" -gt "$prev" ]; then prev=$n; fi
          done
          [ "$prev" -gt 0 ] || {{ echo "error: no older generation" >&2; exit 1; }}
          ln -sfn "$base-$prev-link" "$prof"
          exit 0
          ;;
      esac
      ln -sfn {_q(sys_old)} {_q(sys_profile)}
      exit 0
      ;;
  esac
fi
echo "unexpected nix-env args: $*" >&2
exit 1
"""


def _make_gen_profile(profile: Path, gens: dict[int, Path], current: int) -> None:
    profile.parent.mkdir(parents=True, exist_ok=True)
    for num, target in gens.items():
        link = profile.parent / f"{profile.name}-{num}-link"
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(target)
    if profile.is_symlink() or profile.exists():
        profile.unlink()
    profile.symlink_to(f"{profile.name}-{current}-link")


def _home_rollback(home_new: Path, log_file: Path) -> None:
    """The failed generation's crewship-home-rollback (nix/home/crew.nix), which logs the generations it gets."""
    _write_exe(home_new / "crewship-home-rollback", f'#!/bin/sh\necho "home-rollback:$1 $2" >> {_q(log_file)}\n')


def test_crewship_verify_runs_update_rights_as_the_infinitary_account(tmp_path: Path) -> None:
    root, cfg_path, stub_bin = _setup_valid_root(tmp_path)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["infinitary_account"] = "infworker"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    with (root / "etc/passwd").open("a", encoding="utf-8") as passwd:
        passwd.write("infworker:x:1002:1002::/var/lib/infinitary-worker:/usr/sbin/nologin\n")
    runuser_log = tmp_path / "runuser.log"
    _write_exe(
        stub_bin / "runuser",
        f"""#!/bin/sh
echo "$*" >> {_q(runuser_log)}
shift 3
exec "$@"
""",
    )

    ok = _run_verify(root, cfg_path, stub_bin, extra_env={"CREWSHIP_VERIFY_FORCE_RUNUSER": "1"})
    assert ok.returncode == 0, ok.stderr
    log = runuser_log.read_text(encoding="utf-8")
    assert (
        "-u infworker -- env HOME=/var/lib/infinitary-worker USER=infworker" in log
    ), log
    assert str(Path(cfg["update_rights_script"])) in log

    lost = tmp_path / "update-rights/check.sh"
    _write_exe(lost, "#!/bin/sh\nprintf 'LOST: sudo -n true: no\\n'\nexit 1\n")
    bad = _run_verify(root, cfg_path, stub_bin, extra_env={"CREWSHIP_VERIFY_FORCE_RUNUSER": "1"})
    assert bad.returncode == 1
    assert (
        "update-rights/check.sh as infworker did not print ok (rc=1): LOST: sudo -n true: no"
        in bad.stderr
    )

    _write_exe(lost, "#!/bin/sh\nprintf 'not ok\\n'\n")
    bad_text = _run_verify(
        root, cfg_path, stub_bin, extra_env={"CREWSHIP_VERIFY_FORCE_RUNUSER": "1"}
    )
    assert bad_text.returncode == 1
    assert "did not print ok (rc=0): not ok" in bad_text.stderr

    _write_exe(lost, "#!/bin/sh\nprintf 'ok package 0.8.20~alpha.220\\n'\nexit 1\n")
    bad_rc = _run_verify(
        root, cfg_path, stub_bin, extra_env={"CREWSHIP_VERIFY_FORCE_RUNUSER": "1"}
    )
    assert bad_rc.returncode == 1
    assert "did not print ok (rc=1): ok package" in bad_rc.stderr

    _write_exe(lost, "#!/bin/sh\nexit 1\n")
    cfg["profiles"]["agents"] = False
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    skipped = _run_verify(
        root, cfg_path, stub_bin, extra_env={"CREWSHIP_VERIFY_FORCE_RUNUSER": "1"}
    )
    assert skipped.returncode == 0, skipped.stderr


def test_crewship_verify_finds_the_default_update_rights_script_beside_itself(
    tmp_path: Path,
) -> None:
    root, cfg_path, stub_bin = _setup_valid_root(tmp_path)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    del cfg["update_rights_script"]
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    copied = tmp_path / "maintenance/crewship-verify"
    _write_exe(copied, VERIFY_BIN.read_text(encoding="utf-8"))
    _write_exe(
        tmp_path / "maintenance/update-rights/check.sh",
        "#!/bin/sh\nprintf 'ok package 0.8.20~alpha.220\\n'\n",
    )

    ok = _run_verify(root, cfg_path, stub_bin, verify_bin=copied)
    assert ok.returncode == 0, ok.stderr

    _write_exe(
        tmp_path / "maintenance/update-rights/check.sh",
        "#!/bin/sh\nprintf 'LOST: sudo -n true: refused\\n'\nexit 1\n",
    )
    bad = _run_verify(root, cfg_path, stub_bin, verify_bin=copied)
    assert bad.returncode == 1
    assert "update-rights/check.sh as crew did not print ok" in bad.stderr


def _find_gnu_sha256sum() -> str:
    for name in ("gnusha256sum", "sha256sum"):
        path = shutil.which(name)
        if not path:
            continue
        res = subprocess.run([path, "--version"], capture_output=True, text=True, check=False)
        if "GNU coreutils" in res.stdout:
            return path
    raise AssertionError("no GNU coreutils sha256sum binary found on host")


def test_crewship_verify_requires_gnu_coreutils_sha256sum(tmp_path: Path) -> None:
    """sha256sum must be GNU coreutils, print the file name, and hash stdin."""
    root, cfg_path, stub_bin = _setup_valid_root(tmp_path)
    sw_bin = root / "run/system-manager/sw/bin"
    sw_bin.mkdir(parents=True)
    nix_profile_bin = root / "home/crew/.nix-profile/bin"
    # Stand-in matching bazelisk-1.31.0/bin/sha256sum: hash only, rejects --version and stdin.
    _write_exe(
        nix_profile_bin / "sha256sum",
        "#!/bin/sh\n"
        'if [ "$#" -ne 1 ]; then echo "Usage: $0 <file>" >&2; exit 1; fi\n'
        'if [ "$1" = "--version" ]; then echo "open --version: no such file" >&2; exit 1; fi\n'
        "printf 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad\\n'\n",
    )

    # Missing sw/bin/sha256sum lets bazelisk in ~/.nix-profile/bin win.
    missing = _run_verify(root, cfg_path, stub_bin)
    assert missing.returncode == 1
    assert "not GNU coreutils" in missing.stderr

    gnu_bin = _find_gnu_sha256sum()
    sw_sha = sw_bin / "sha256sum"
    sw_sha.symlink_to(gnu_bin)
    ok = _run_verify(root, cfg_path, stub_bin)
    assert ok.returncode == 0, ok.stderr

    # uutils prints the filename, but reports uutils coreutils rather than GNU coreutils.
    sw_sha.unlink()
    _write_exe(
        sw_sha,
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ]; then echo "sha256sum (uutils coreutils) 0.10.0"; exit 0; fi\n'
        'printf "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  %s\\n" "$1"\n',
    )
    uutils = _run_verify(root, cfg_path, stub_bin)
    assert uutils.returncode == 1
    assert "not GNU coreutils" in uutils.stderr

    # Claims GNU coreutils, but omits the file name.
    _write_exe(
        sw_sha,
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ]; then echo "sha256sum (GNU coreutils) 9.7"; exit 0; fi\n'
        "printf 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad\\n'\n",
    )
    no_name = _run_verify(root, cfg_path, stub_bin)
    assert no_name.returncode == 1
    assert "file output mismatch" in no_name.stderr

    # Prints the file name on file args, but fails on stdin.
    _write_exe(
        sw_sha,
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ]; then echo "sha256sum (GNU coreutils) 9.7"; exit 0; fi\n'
        'if [ "$#" -eq 0 ]; then echo "stdin unsupported" >&2; exit 1; fi\n'
        'printf "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  %s\\n" "$1"\n',
    )
    bad_stdin = _run_verify(root, cfg_path, stub_bin)
    assert bad_stdin.returncode == 1
    assert "stdin check failed" in bad_stdin.stderr

    # Prints something wrong on stdin without exiting non-zero.
    _write_exe(
        sw_sha,
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ]; then echo "sha256sum (GNU coreutils) 9.7"; exit 0; fi\n'
        'if [ "$#" -eq 0 ]; then printf "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad\\n"; exit 0; fi\n'
        'printf "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  %s\\n" "$1"\n',
    )
    bad_stdin_fmt = _run_verify(root, cfg_path, stub_bin)
    assert bad_stdin_fmt.returncode == 1
    assert "stdin output mismatch" in bad_stdin_fmt.stderr


def test_crewship_verify_checks_sha256sum_for_the_infinitary_account_login_shells(
    tmp_path: Path,
) -> None:
    """CREW-245: an infworker ~/.profile that puts uutils sha256sum first fails its login shells."""
    root, cfg_path, stub_bin = _setup_valid_root(tmp_path)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["infinitary_account"] = "infworker"
    cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
    with (root / "etc/passwd").open("a", encoding="utf-8") as passwd:
        passwd.write("infworker:x:997:982::/var/lib/infinitary-worker:/bin/bash\n")
    (root / "run/system-manager/sw/bin").mkdir(parents=True)
    (root / "run/system-manager/sw/bin/sha256sum").symlink_to(_find_gnu_sha256sum())
    worker_home = root / "var/lib/infinitary-worker"
    # The agents infworker ~/.profile puts ~/.local/bin ahead of /run/system-manager/sw/bin.
    (worker_home / ".profile").parent.mkdir(parents=True)
    (worker_home / ".profile").write_text('PATH="$HOME/.local/bin:$PATH"\n', encoding="utf-8")
    _write_exe(
        worker_home / ".local/bin/sha256sum",
        "#!/bin/sh\n"
        'if [ "$1" = "--version" ]; then echo "sha256sum (uutils coreutils) 0.10.0"; exit 0; fi\n'
        'printf "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  %s\\n" "$1"\n',
    )

    bad = _run_verify(root, cfg_path, stub_bin)
    assert bad.returncode == 1
    failed = sorted(re.findall(r"sha256sum check failed for (\S+ \([^)]*\))", bad.stderr))
    assert failed == ["infworker (bash -lc)", "infworker (sh -lc)"], bad.stderr
    assert "uutils coreutils) 0.10.0" in bad.stderr

    # bash reads ~/.bash_profile instead of ~/.profile, so only sh still finds uutils.
    (worker_home / ".bash_profile").write_text("\n", encoding="utf-8")
    bash_profile = _run_verify(root, cfg_path, stub_bin)
    failed = sorted(re.findall(r"sha256sum check failed for (\S+ \([^)]*\))", bash_profile.stderr))
    assert failed == ["infworker (sh -lc)"], bash_profile.stderr

    (worker_home / ".local/bin/sha256sum").unlink()
    ok = _run_verify(root, cfg_path, stub_bin)
    assert ok.returncode == 0, ok.stderr

    # The host's /etc/profile reaches every shell of both accounts.
    (root / "etc/profile").write_text(
        f'PATH="{worker_home / ".local/bin"}:$PATH"\n', encoding="utf-8"
    )
    _write_exe(
        worker_home / ".local/bin/sha256sum",
        "#!/bin/sh\nprintf 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad\\n'\n",
    )
    etc = _run_verify(root, cfg_path, stub_bin)
    failed = sorted(re.findall(r"sha256sum check failed for (\S+ \([^)]*\))", etc.stderr))
    assert failed == [
        f"{account} ({shell})"
        for account in ("crew", "infworker")
        for shell in ("/etc/profile", "bash -lc", "sh -lc")
    ], etc.stderr


def _setup_pull_env(
    tmp_path: Path,
    verify_rc: int,
    new_firewall: bool,
    fail_at: str = "",
    old_env_in_store: bool = True,
) -> tuple[dict[str, str], Path, Path, Path]:
    """A host with the fleet nix.conf, one pull from the old generations to the new ones.

    fail_at names the step that fails: system (after its new generation), home-before-links,
    home-after-links, home-after-install or health; verify_rc fails crewship-verify. old_env_in_store
    False is a store that no longer has the old home's user-environment, so the rollback builds it again.
    """
    stub_bin = tmp_path / "bin"
    state = tmp_path / "state"
    state.mkdir()
    log_file = tmp_path / "events.log"
    # A host with Nix installed has the real nix-daemon.sh, whose PATH prepends real Nix ahead of the stubs.
    nix_profile = tmp_path / "nix-daemon.sh"
    nix_profile.write_text(
        "CREWSHIP_TEST_NIX_PROFILE_SOURCED=1\nexport CREWSHIP_TEST_NIX_PROFILE_SOURCED\n",
        encoding="utf-8",
    )
    fw_env, old_fw, new_fw = _firewall_generations(tmp_path, log_file, new_firewall)
    home_dir = tmp_path / "home"
    (home_dir / ".local/state/nix/profiles").mkdir(parents=True)

    sys_old = tmp_path / "sys-gen-1"
    sys_new = tmp_path / "sys-gen-2"
    home_old = tmp_path / "home-gen-1"
    home_new = tmp_path / "home-gen-2"
    _write_exe(
        sys_old / "bin/activate", f"#!/bin/sh\n{old_fw}\necho 'activate:sys-old' >> {_q(log_file)}\n"
    )
    _write_exe(sys_new / "bin/activate", f"#!/bin/sh\necho 'activate:sys-new' >> {_q(log_file)}\n")
    home_profile = home_dir / ".local/state/nix/profiles/home-manager"
    current_home = home_dir / ".local/state/home-manager/gcroots/current-home"
    for d, label in ((home_old, "home-old"), (home_new, "home-new")):
        # As home-manager's activate run directly: the generation current-home names is the old one.
        # writeBoundary moves the profile only when the two differ, linkGeneration removes the old one's
        # links that this one lacks, installPackages runs nix-env -i, and current-home moves last.
        _write_exe(
            d / "activate",
            f"""#!/bin/sh
if [ "${{CREWSHIP_TEST_NIX_PROFILE_SOURCED-}}" != 1 ]; then
  echo 'nix-daemon.sh was not sourced' >&2
  exit 1
fi
old=$(readlink -f {_q(current_home)})
if [ "$old" = {_q(d)} ]; then
  echo 'No change so reusing latest profile generation'
else
  ln -sfn {_q(d)} {_q(home_profile)}
  (cd "$old/home-files" 2>/dev/null && find . -type l | sed 's|^[.]/||') | while read -r rel; do
    [ -e "{d}/home-files/$rel" ] || [ "$(readlink "{home_dir}/$rel")" != "$old/home-files/$rel" ] || rm "{home_dir}/$rel"
  done
fi
nix-env -i {_q(d)} || exit 1
echo 'activate:{label}' >> {_q(log_file)}
ln -sfn {_q(d)} {_q(current_home)}
""",
        )
    # The 0.4 release's node_modules folder, and the new home's link for the same place.
    node_modules = home_dir / ".local/share/crewship/imessage/node_modules"
    (node_modules / "spectrum-ts").mkdir(parents=True)
    (node_modules / "spectrum-ts/package.json").write_text(OLD_SPECTRUM, encoding="utf-8")
    store = tmp_path / "store"
    store_modules = store / "node_modules"
    store_modules.mkdir(parents=True)
    if old_env_in_store:
        (store / f"user-environment-{home_old.name}").touch()
    new_link = home_new / "home-files/.local/share/crewship/imessage/node_modules"
    new_link.parent.mkdir(parents=True)
    new_link.symlink_to(store_modules)
    backup = home_dir / ".local/state/crewship/pre-nix-backup/20261216-010203"

    sys_profile = tmp_path / "system-manager"
    sys_profile.symlink_to(sys_old)
    home_profile.symlink_to(home_old)
    current_home.parent.mkdir(parents=True)
    current_home.symlink_to(home_old)
    nix_conf = tmp_path / "nix.conf"
    nix_conf.write_text(FLEET_NIX_CONF, encoding="utf-8")

    # Minimal git repo with origin/release pointing at a real commit
    repo = state / "fleet"
    repo.mkdir()
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }
    subprocess.run(["git", "init", "-q", str(repo)], env=git_env, check=True)
    (repo / "flake.nix").write_text("{}\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "flake.nix"], env=git_env, check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], env=git_env, check=True)
    rev = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    ).stdout.strip()
    subprocess.run(
        ["git", "-C", str(repo), "update-ref", "refs/remotes/origin/release", rev], check=True
    )

    _write_exe(
        stub_bin / "git",
        f"""#!/bin/sh
if [ "$3" = "fetch" ]; then exit 0; fi
exec {_q(shutil.which("git") or "git")} "$@"
""",
    )
    _write_exe(stub_bin / "docker", "#!/bin/sh\nexit 0\n")
    _write_exe(
        stub_bin / "getent",
        f"#!/bin/sh\necho {_q(f'crew:x:1000:1000::{home_dir}:/bin/bash')}\n",
    )
    _write_exe(
        stub_bin / "runuser",
        """#!/bin/sh
shift 3
exec "$@"
""",
    )
    _write_exe(
        stub_bin / "nix",
        f"""#!/bin/sh
if [ "$1" = "flake" ] && [ "$2" = "archive" ]; then
  echo '{{"path":"/nix/store/fake"}}'
  exit 0
fi
case "$*" in
  *system-manager*switch*)
    ln -sfn {_q(sys_new)} {_q(sys_profile)}
    {new_fw}
    echo 'switch:system' >> {_q(log_file)}
    [ "{fail_at}" != system ] || exit 1
    exit 0
    ;;
  *home-manager*switch*)
    # The CLI sets the profile, then the activate runs crewshipBackupOldPaths, linkGeneration and
    # installPackages in that order; current-home moves only when the activation ends well.
    ln -sfn {_q(home_new)} {_q(home_profile)}
    echo 'switch:home' >> {_q(log_file)}
    mkdir -p {_q(backup)}/.local/share/crewship/imessage && mv {_q(node_modules)} {_q(backup)}/.local/share/crewship/imessage/
    [ "{fail_at}" != home-before-links ] || exit 1
    ln -s {_q(new_link)} {_q(node_modules)}
    [ "{fail_at}" != home-after-links ] || exit 1
    nix-env -i {_q(home_new)} || exit 1
    [ "{fail_at}" != home-after-install ] || exit 1
    ln -sfn {_q(home_new)} {_q(current_home)}
    exit 0
    ;;
esac
exit 0
""",
    )
    _write_exe(stub_bin / "nix-env", _nix_env(store, nix_conf, log_file, sys_old, sys_profile))
    manifest = sys_new / "services/services.json"
    manifest.parent.mkdir()
    managed = [
        "runner-up-demo.service", "runner-up-image-boot.service", "runner-up-guard.timer",
        "crewship-tmp-quota.service", "crewship-koncreet-seed.service", "crewship-pull.service",
    ]
    manifest.write_text(json.dumps({name: {"masked": False} for name in managed}))
    _write_exe(
        stub_bin / "systemctl",
        f"""#!/bin/sh
if [ "$1" = "start" ] && [ "$2" = "crewship-verify.service" ]; then
  echo 'verify:{verify_rc}' >> {_q(log_file)}
  exit {verify_rc}
fi
if [ "$1" = "list-dependencies" ]; then printf 'system-manager.target\\n  docker.service\\n'; fi
if [ "$1" = show ]; then
  for unit do
    case "$unit" in *.service|*.target|*.timer) ;; *) continue ;; esac
    state=active
    echo "Id=$unit"
    echo LoadState=loaded
    echo UnitFileState=enabled
    case "$unit" in
      runner-up-demo.service) echo ConditionTimestampMonotonic=0 ;;
      crewship-pull.service) state=activating; echo Type=oneshot; echo RemainAfterExit=no ;;
      runner-up-image-boot.service|crewship-tmp-quota.service)
        state=inactive
        echo Type=oneshot
        echo RemainAfterExit=no ;;
      crewship-koncreet-seed.service)
        state=inactive
        echo ConditionResult=no
        echo ConditionTimestampMonotonic=123 ;;
    esac
    if [ "$unit" = "$TEST_UNIT" ]; then
      state=$TEST_STATE
      if [ -n "$TEST_RESULT" ]; then echo "Type=$TEST_TYPE"; echo "RemainAfterExit=$TEST_REMAIN"; echo "Result=$TEST_RESULT"; fi
    fi
    echo "ActiveState=$state"
    echo
  done
fi
if [ "$1" = "is-active" ]; then [ "{fail_at}" != health ]; exit; fi
exit 0
""",
    )

    env = {
        **os.environ,
        "PATH": f"{stub_bin}:{os.environ['PATH']}",
        "CREWSHIP_PULL_FLEET": "i098/fake-fleet",
        "CREWSHIP_PULL_HOST": "test-host",
        "CREWSHIP_PULL_USER": "crew",
        "CREWSHIP_PULL_SETTLE": "0",
        "STATE_DIRECTORY": str(state),
        "CREWSHIP_PULL_SYSTEM_PROFILE": str(sys_profile),
        "CREWSHIP_PULL_NIXOS_MARK": str(tmp_path / "NIXOS"),
        "RUNNER_UP_GUARD_STATE": str(tmp_path / "guard.paused"),
        "RUNNER_UP_IO_STATE": str(tmp_path / "io.paused"),
        "CREWSHIP_PULL_NIX_CONF": str(nix_conf),
        "CREWSHIP_PULL_NIX_PROFILE": str(nix_profile),
        **fw_env,
    }
    return env, sys_profile, home_profile, log_file


@pytest.mark.parametrize("unit", [
    "docker.service", "runner-up-demo.service", "runner-up-image-boot.service", "runner-up-guard.timer",
])
@pytest.mark.parametrize("state", ["active", "inactive", "failed"])
def test_pull_checks_target_and_boot_units(tmp_path: Path, unit: str, state: str) -> None:
    env, system, home, _ = _setup_pull_env(tmp_path, verify_rc=0, new_firewall=True)
    env.update(TEST_UNIT=unit, TEST_STATE=state)
    result = subprocess.run(["bash", str(PULL_BIN)], env=env, capture_output=True, text=True)
    healthy = state == "active" or (state == "inactive" and unit == "runner-up-image-boot.service")
    assert result.returncode == (0 if healthy else 1), result.stdout + result.stderr
    generation = 2 if healthy else 1
    assert system.resolve().name == f"sys-gen-{generation}"
    assert home.resolve().name == f"home-gen-{generation}"
    if not healthy:
        assert unit in result.stdout and state in result.stdout


@pytest.mark.parametrize("hold", ["guard", "io", "new"])
def test_pull_allows_a_paused_or_new_coordinator_but_not_failure(tmp_path: Path, hold: str) -> None:
    env, system, _, _ = _setup_pull_env(tmp_path, verify_rc=0, new_firewall=True)
    env.update(TEST_UNIT="runner-up-demo.service", TEST_STATE="inactive")
    if hold == "new":
        previous = system / "services/services.json"
        previous.parent.mkdir()
        previous.write_text('{"system-manager.target": {"masked": false}}')
    elif hold == "guard":
        (tmp_path / "guard.paused").write_text("demo\n")
    else:
        (tmp_path / "io.paused").write_text("runner-up-demo.service\n")
    subprocess.run(["bash", PULL_BIN], env=env, check=True)
    env.update(TEST_STATE="failed", CREWSHIP_HEALTH_SETTLE="0")
    result = subprocess.run(
        ["bash", PULL_BIN.with_name("crewship-health")], env=env, capture_output=True, text=True
    )
    assert result.returncode == 1 and env["TEST_UNIT"] in result.stdout


SYSTEMD_SERVICE_RESULTS = (
    "success", "resources", "protocol", "timeout", "exit-code", "signal", "core-dump", "watchdog",
    "start-limit-hit", "oom-kill", "exec-condition",
)


@pytest.mark.parametrize("kind", [("oneshot", "no"), ("oneshot", "yes"), ("simple", "no")])
def test_health_accepts_a_stopping_unit_only_when_it_is_a_timer_job_without_a_failure(
    tmp_path: Path, kind: tuple[str, str]
) -> None:
    """A slow Blaze prune run made crewship-health reject a release; a run that really fails must still fail it."""
    env, system, _, _ = _setup_pull_env(tmp_path, verify_rc=0, new_firewall=True)
    unit = "infinitary-blaze-prune.service"
    manifest = system / "services/services.json"
    manifest.parent.mkdir()
    manifest.write_text(json.dumps({unit: {"masked": False}}))
    env.update(
        CREWSHIP_HEALTH_SETTLE="0", TEST_UNIT=unit, TEST_STATE="deactivating",
        TEST_TYPE=kind[0], TEST_REMAIN=kind[1],
    )
    accepted = set()
    for result in SYSTEMD_SERVICE_RESULTS:
        health = subprocess.run(
            ["bash", PULL_BIN.with_name("crewship-health")],
            env={**env, "TEST_RESULT": result}, capture_output=True, text=True,
        )
        if health.returncode == 0:
            accepted.add(result)
        else:
            assert health.stdout == f"{unit} is deactivating ({result})\n"
    assert accepted == ({"success"} if kind == ("oneshot", "no") else set())


@pytest.mark.parametrize("unit", ["runner-up-demo.service", "extra.timer"])
def test_nixos_health_checks_boot_units_in_the_system_profile(tmp_path: Path, unit: str) -> None:
    env, _, _, _ = _setup_pull_env(tmp_path, verify_rc=0, new_firewall=True)
    (tmp_path / "NIXOS").touch()
    profile = tmp_path / "nixos"
    units = profile / "etc/systemd/system"
    units.mkdir(parents=True)
    previous = tmp_path / "previous-nixos"
    previous_units = previous / "etc/systemd/system"
    previous_units.mkdir(parents=True)
    env.update(
        CREWSHIP_NIXOS_PROFILE=str(profile), CREWSHIP_HEALTH_PREVIOUS_PROFILE=str(previous),
        CREWSHIP_HEALTH_SETTLE="0", TEST_UNIT=unit, TEST_STATE="inactive",
    )
    health = ["bash", PULL_BIN.with_name("crewship-health")]
    subprocess.run(health, env=env, check=True)
    description = "Description=Schedule updates (Crewship managed)\n" if unit == "extra.timer" else ""
    (units / unit).write_text(description)
    result = subprocess.run(health, env=env, capture_output=True, text=True)
    if unit == "runner-up-demo.service":
        assert result.returncode == 0, result.stdout + result.stderr
    else:
        assert result.returncode == 1 and env["TEST_UNIT"] in result.stdout


@pytest.mark.parametrize("outcome", ["healthy", "rolled back", "archive failed"])
def test_crewship_pull_busy_deadline_survives_new_releases(tmp_path: Path, outcome: str) -> None:
    """Automatic pull: a busy host waited another six hours each time release advanced."""
    env, _, _, _ = _setup_pull_env(
        tmp_path, verify_rc=int(outcome == "rolled back"), new_firewall=True
    )
    state = Path(env["STATE_DIRECTORY"])
    repo = state / "fleet"
    _write_exe(tmp_path / "bin/docker", "#!/bin/sh\necho 58a77c8fbfe0\n")
    _write_exe(tmp_path / "bin/date", '#!/bin/sh\necho "$NOW"\n')
    if outcome == "archive failed":
        _write_exe(tmp_path / "bin/nix", "#!/bin/sh\nexit 1\n")

    def release() -> str:
        git = ["git", "-C", repo, "-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "release"], check=True)
        subprocess.run([*git, "update-ref", "refs/remotes/origin/release", "HEAD"], check=True)
        return subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip()

    def tick(now: int, expected_rc: int = 0) -> str:
        result = subprocess.run(
            ["bash", PULL_BIN], env={**env, "NOW": str(now)}, capture_output=True, text=True
        )
        assert result.returncode == expected_rc, result.stdout + result.stderr
        return result.stdout

    first = 1798522290
    deadline = first + 6 * 3600
    assert "wait: a container runs" in tick(first)
    latest = release()
    assert "wait: a container runs" in tick(1798533534)
    assert "wait: a container runs" in tick(deadline - 1)
    attempt = tick(deadline, int(outcome != "healthy"))
    assert "waited 21600s (forced)" in attempt
    assert (state / "rev").read_text().strip() == latest
    if outcome != "archive failed":
        assert outcome in attempt
        assert tick(deadline + 300) == ""
    release()
    assert "wait: a container runs" in tick(deadline + 600)


def test_crewship_pull_keeps_generation_when_verify_passes(tmp_path: Path) -> None:
    """The new generation turns the Nix firewall off, so the pull also turns UFW back on."""
    env, sys_profile, home_profile, log_file = _setup_pull_env(
        tmp_path, verify_rc=0, new_firewall=False
    )
    res = subprocess.run(
        ["bash", str(PULL_BIN)], env=env, capture_output=True, text=True, check=False
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert sys_profile.resolve().name == "sys-gen-2"
    assert home_profile.resolve().name == "home-gen-2"
    assert "verify:0" in log_file.read_text(encoding="utf-8")
    _assert_firewall_released(
        tmp_path, log_file.read_text(encoding="utf-8").splitlines(), "switch:system"
    )


def test_crewship_pull_rolls_back_and_does_not_retry_when_verify_fails(tmp_path: Path) -> None:
    """The old generation has no Nix firewall, so the rollback also turns UFW back on (a live rollback left it off)."""
    env, sys_profile, home_profile, log_file = _setup_pull_env(
        tmp_path, verify_rc=1, new_firewall=True
    )
    home_dir = tmp_path / "home"
    backup_voxl = (
        home_dir / ".local/state/crewship/pre-nix-backup/20261216-010203/oss-fleet/browsers/voxl"
    )
    backup_voxl.parent.mkdir(parents=True)
    backup_voxl.write_text("legacy-voxl\n", encoding="utf-8")
    res = subprocess.run(
        ["bash", str(PULL_BIN)], env=env, capture_output=True, text=True, check=False
    )
    assert res.returncode == 1
    assert sys_profile.resolve().name == "sys-gen-1"
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert "verify:1" in events
    assert "set:sys-gen-1" in events
    assert "rollback:system" not in events
    assert "activate:sys-old" in events
    assert "activate:home-old" in events
    _assert_firewall_released(tmp_path, events, "activate:sys-old")
    restored_voxl = home_dir / "oss-fleet/browsers/voxl"
    assert restored_voxl.is_file() and restored_voxl.read_text(encoding="utf-8") == "legacy-voxl\n"

    # Second run on the same commit must be a no-op (Pull.tla NoRetry).
    before = log_file.read_text(encoding="utf-8")
    second = subprocess.run(
        ["bash", str(PULL_BIN)], env=env, capture_output=True, text=True, check=False
    )
    assert second.returncode == 0
    assert log_file.read_text(encoding="utf-8") == before


def test_crewship_pull_rolls_back_the_home_through_the_failed_generation(tmp_path: Path) -> None:
    """Review finding: the old home can be main's generation, whose activation leaves a unit the failed switch started
    running, so the rollback runs the failed generation's crewship-home-rollback with both generations."""
    env, _, _, log_file = _setup_pull_env(tmp_path, verify_rc=1, new_firewall=True)
    _home_rollback(tmp_path / "home-gen-2", log_file)
    res = subprocess.run(["bash", str(PULL_BIN)], env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 1
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert f"home-rollback:{(tmp_path / 'home-gen-2').resolve()} {(tmp_path / 'home-gen-1').resolve()}" in events
    assert "activate:home-old" not in events


@pytest.mark.parametrize("has_home_rollback", [True, False])
def test_crewship_pull_clears_state_directory_on_every_runuser_call(
    tmp_path: Path, has_home_rollback: bool
) -> None:
    """Goal: crewship-pull runs under systemd StateDirectory=/var/lib/crewship-pull; no command
    it launches as the crew user via runuser (rex-crew, home-manager switch, home rollback with or
    without crewship-home-rollback, and crewship-restore-pre-nix-paths) may inherit STATE_DIRECTORY."""
    env, _, _, _ = _setup_pull_env(tmp_path, verify_rc=1, new_firewall=True)
    check_log = tmp_path / "state-dir-checks.log"
    record = (
        f'if [ -n "${{STATE_DIRECTORY+x}}" ]; then '
        f'echo "$1:SET=$STATE_DIRECTORY" >> {_q(check_log)}; '
        f'else echo "$1:UNSET" >> {_q(check_log)}; fi'
    )
    probe = tmp_path / "probe-state-dir"
    _write_exe(probe, f"#!/bin/sh\n{record}\n")

    libexec = tmp_path / "libexec"
    libexec.mkdir()
    pull_copy = libexec / "crewship-pull"
    pull_copy.write_bytes(PULL_BIN.read_bytes())
    pull_copy.chmod(0o755)
    for helper in ("crewship-firewall-release", "crewship-health", "crewship-switch-lib.sh"):
        (libexec / helper).symlink_to(ROOT / "blueprint/maintenance" / helper)
    _write_exe(
        libexec / "crewship-restore-pre-nix-paths",
        f'#!/bin/sh\n{_q(probe)} restore\nexec {_q(RESTORE_BIN)} "$@"\n',
    )

    _write_exe(
        tmp_path / "home/.local/bin/rex-crew",
        f'#!/bin/sh\n{_q(probe)} rex-crew\nprintf \'{{"result":{{"agents":[]}}}}\\n\'\n',
    )

    nix_stub = tmp_path / "bin/nix"
    nix_text = nix_stub.read_text(encoding="utf-8")
    nix_stub.write_text(
        nix_text.replace(
            "  *home-manager*switch*)\n",
            f"  *home-manager*switch*)\n    {_q(probe)} home-switch\n",
            1,
        ),
        encoding="utf-8",
    )

    if has_home_rollback:
        _write_exe(
            tmp_path / "home-gen-2/crewship-home-rollback",
            f'#!/bin/sh\n{_q(probe)} home-rollback\n',
        )
        expected_rollback = "home-rollback:UNSET"
    else:
        old_activate = tmp_path / "home-gen-1/activate"
        old_activate.write_text(
            old_activate.read_text(encoding="utf-8").replace(
                "#!/bin/sh\n", f"#!/bin/sh\n{_q(probe)} home-activate\n", 1
            ),
            encoding="utf-8",
        )
        old_activate.chmod(0o755)
        expected_rollback = "home-activate:UNSET"

    res = subprocess.run(["bash", str(pull_copy)], env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 1, res.stdout + res.stderr
    assert check_log.read_text(encoding="utf-8").splitlines() == [
        "rex-crew:UNSET",
        "home-switch:UNSET",
        expected_rollback,
        "restore:UNSET",
    ]


def test_crewship_pull_rollback_takes_back_the_links_of_a_failed_home(tmp_path: Path) -> None:
    """A home switch that fails after its links leaves current-home on the old home, which home-manager moves
    only after a good activation. The rollback still puts the old node_modules folder and the old home profile
    back, as docs/agent-host-move.md (Roll back) promises; a live rollback kept the failed home's link."""
    env, _, home_profile, _ = _setup_pull_env(
        tmp_path, verify_rc=0, new_firewall=True, fail_at="home-after-links"
    )
    res = subprocess.run(
        ["bash", str(PULL_BIN)], env=env, capture_output=True, text=True, check=False
    )
    assert res.returncode == 1, res.stdout + res.stderr
    assert home_profile.resolve().name == "home-gen-1"
    node_modules = tmp_path / "home/.local/share/crewship/imessage/node_modules"
    assert not node_modules.is_symlink()
    assert (node_modules / "spectrum-ts/package.json").read_text(encoding="utf-8") == OLD_SPECTRUM


@pytest.mark.parametrize("old_env_in_store", [True, False])
@pytest.mark.parametrize(
    "fail_at",
    [
        "",
        "system",
        "home-before-links",
        "home-after-links",
        "home-after-install",
        "health",
        "verify",
    ],
)
def test_crewship_pull_ends_on_the_new_home_or_the_old_one(
    tmp_path: Path, fail_at: str, old_env_in_store: bool
) -> None:
    """Bounded check, under the fleet nix.conf: a pull with no failure installs the new home's user-environment,
    and a pull that fails leaves the home-manager profile, current-home and node_modules as before the run.
    Cases: every failure point of one pull, each with the old home's user-environment in the store and gone.
    A live pull failed its home switch at max-jobs 0, and its rollback kept the failed home's profile."""
    env, sys_profile, home_profile, log_file = _setup_pull_env(
        tmp_path,
        verify_rc=int(fail_at == "verify"),
        new_firewall=True,
        fail_at=fail_at,
        old_env_in_store=old_env_in_store,
    )
    res = subprocess.run(
        ["bash", str(PULL_BIN)], env=env, capture_output=True, text=True, check=False
    )
    out = res.stdout + res.stderr
    current_home = tmp_path / "home/.local/state/home-manager/gcroots/current-home"
    node_modules = tmp_path / "home/.local/share/crewship/imessage/node_modules"
    if not fail_at:
        assert res.returncode == 0, out
        assert "install:home-gen-2" in log_file.read_text(encoding="utf-8").split()
        assert home_profile.resolve().name == "home-gen-2"
        assert current_home.resolve().name == "home-gen-2"
        assert node_modules.is_symlink()
        return
    assert res.returncode == 1, out
    assert "rolled back to" in res.stdout, out
    assert sys_profile.resolve().name == "sys-gen-1"
    assert home_profile.resolve().name == "home-gen-1"
    assert current_home.resolve().name == "home-gen-1"
    assert not node_modules.is_symlink()
    assert (node_modules / "spectrum-ts/package.json").read_text(encoding="utf-8") == OLD_SPECTRUM


def test_crewship_pull_reloads_sysctl_before_verify_after_manual_ufw_enable(tmp_path: Path) -> None:
    """Bug: a hand-run `ufw enable` loads /etc/ufw/sysctl.conf, which sets log_martians to 0.

    crewship-sysctl loads the declared files only at boot or when they change, so the real
    crewship-verify failed and every later pull rolled back until a reboot (issue #1851).
    """
    root, cfg_path, verify_stubs = _setup_valid_root(tmp_path)
    for conf in ("all", "default"):
        (root / f"proc/sys/net/ipv4/conf/{conf}/log_martians").write_text("0\n", encoding="utf-8")
    env, sys_profile, home_profile, log_file = _setup_pull_env(
        tmp_path, verify_rc=0, new_firewall=True
    )
    systemctl = tmp_path / "bin/systemctl"
    original = systemctl.rename(tmp_path / "bin/systemctl-host")
    _write_exe(
        systemctl,
        f"""#!/bin/sh
case "$*" in
  "restart crewship-sysctl.service")
    echo restart:crewship-sysctl >> {_q(log_file)}
    echo 1 > {_q(root / 'proc/sys/net/ipv4/conf/all/log_martians')}
    echo 1 > {_q(root / 'proc/sys/net/ipv4/conf/default/log_martians')}
    ;;
  "start crewship-verify.service")
    echo verify >> {_q(log_file)}
    PATH={_q(verify_stubs)}:"$PATH" exec {_q(sys.executable)} {_q(VERIFY_BIN)} --config {_q(cfg_path)} --root {_q(root)}
    ;;
  *) exec {_q(original)} "$@" ;;
esac
exit 0
""",
    )
    res = subprocess.run(
        ["bash", str(PULL_BIN)], env=env, capture_output=True, text=True, check=False
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert sys_profile.resolve().name == "sys-gen-2"
    assert home_profile.resolve().name == "home-gen-2"
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert not any(e.startswith(("rollback:", "switch-gen:", "set:")) for e in events)
    assert events.index("restart:crewship-sysctl") < events.index("verify")


@pytest.mark.parametrize("fail_at", ["system", "health", "verify"])
def test_crewship_pull_rolls_back_to_exact_saved_generation_with_higher_gen(
    tmp_path: Path, fail_at: str
) -> None:
    """CREW-278 / Pull.tla: when gen 4 is active and stale gen 5 already exists, a failed switch that appends
    gen 6 must restore gen 4 directly instead of stepping back one link to gen 5 or appending gen 7."""
    env, sys_profile, home_profile, log_file = _setup_pull_env(
        tmp_path,
        verify_rc=int(fail_at == "verify"),
        new_firewall=True,
        fail_at="" if fail_at == "verify" else fail_at,
    )
    sys_3 = tmp_path / "sys-gen-3"
    sys_4 = tmp_path / "sys-gen-1"
    sys_5 = tmp_path / "sys-gen-5"
    sys_6 = tmp_path / "sys-gen-2"
    sys_3.mkdir()
    sys_5.mkdir()
    _make_gen_profile(sys_profile, {3: sys_3, 4: sys_4, 5: sys_5}, current=4)
    nix_stub = tmp_path / "bin/nix"
    nix_stub.write_text(
        nix_stub.read_text(encoding="utf-8").replace(
            f"ln -sfn {_q(sys_6)} {_q(sys_profile)}",
            f"nix-env -p {_q(sys_profile)} --set {_q(sys_6)}",
        ),
        encoding="utf-8",
    )

    res = subprocess.run(["bash", str(PULL_BIN)], env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 1, res.stdout + res.stderr
    assert os.readlink(sys_profile) == "system-manager-4-link"
    assert sys_profile.resolve() == sys_4.resolve()
    assert not (sys_profile.parent / "system-manager-7-link").exists()
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert "switch-gen:4" in events
    assert "rollback:system" not in events
    assert "activate:sys-old" in events
    if fail_at != "system":
        assert "activate:home-old" in events
    else:
        assert "activate:home-old" not in events

    manual = subprocess.run(
        ["nix-env", "-p", str(sys_profile), "--rollback"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert manual.returncode == 0, manual.stderr
    assert os.readlink(sys_profile) == "system-manager-3-link"
    assert sys_profile.resolve() == sys_3.resolve()


def test_crewship_pull_replay_bad_commits_never_lands_on_stale_bad_gen(tmp_path: Path) -> None:
    """Replays the Pull.tla trace (MaxRev = 3, Bad = {2, 3}): rev 1 succeeds as gen 2, rev 2 appends gen 3
    and rolls back to gen 2, and rev 3 appends gen 4 and rolls back to gen 2 instead of stale gen 3."""
    env, sys_profile, home_profile, log_file = _setup_pull_env(tmp_path, verify_rc=0, new_firewall=True)
    sys_0 = tmp_path / "sys-gen-0"
    sys_1 = tmp_path / "sys-gen-1"
    sys_bad_2 = tmp_path / "sys-gen-2"
    sys_bad_3 = tmp_path / "sys-gen-3"
    sys_0.mkdir()
    _write_exe(sys_bad_3 / "bin/activate", f"#!/bin/sh\necho 'activate:sys-bad-3' >> {_q(log_file)}\n")
    _make_gen_profile(sys_profile, {1: sys_0, 2: sys_1}, current=2)
    repo = tmp_path / "state/fleet"
    git_env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.invalid",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.invalid",
    }

    for rev_idx, target in ((2, sys_bad_2), (3, sys_bad_3)):
        (repo / "flake.nix").write_text(f"{{ rev = {rev_idx}; }}\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(repo), "add", "flake.nix"], env=git_env, check=True)
        subprocess.run(
            ["git", "-C", str(repo), "commit", "-q", "-m", f"rev-{rev_idx}"], env=git_env, check=True
        )
        sha = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
        subprocess.run(
            ["git", "-C", str(repo), "update-ref", "refs/remotes/origin/release", sha], check=True
        )
        nix_stub = tmp_path / "bin/nix"
        nix_stub.write_text(
            re.sub(
                r"system-manager\*switch\*\)\n    [^\n]+",
                f"system-manager*switch*)\n    nix-env -p {_q(sys_profile)} --set {_q(target)}",
                nix_stub.read_text(encoding="utf-8"),
            ),
            encoding="utf-8",
        )
        _write_exe(
            tmp_path / "bin/systemctl",
            f"""#!/bin/sh
if [ "$1" = "start" ] && [ "$2" = "crewship-verify.service" ]; then
  echo 'verify:1' >> {_q(log_file)}
  exit 1
fi
exit 0
""",
        )
        res = subprocess.run(["bash", str(PULL_BIN)], env=env, capture_output=True, text=True, check=False)
        assert res.returncode == 1, res.stdout + res.stderr
        assert os.readlink(sys_profile) == "system-manager-2-link"
        assert sys_profile.resolve() == sys_1.resolve()
        assert home_profile.resolve().name == "home-gen-1"
    assert (sys_profile.parent / "system-manager-3-link").resolve() == sys_bad_2.resolve()
    assert (sys_profile.parent / "system-manager-4-link").resolve() == sys_bad_3.resolve()
    assert not (sys_profile.parent / "system-manager-5-link").exists()


@pytest.mark.parametrize("mutation", ["deleted", "repointed"])
def test_crewship_pull_rollback_falls_back_to_set_when_old_gen_missing_or_repointed(
    tmp_path: Path, mutation: str
) -> None:
    """If the saved generation link vanishes or moves before rollback, crewship-pull falls back to
    `nix-env --set $old` so the profile still returns to the exact saved store path."""
    env, sys_profile, home_profile, log_file = _setup_pull_env(tmp_path, verify_rc=1, new_firewall=True)
    sys_4 = tmp_path / "sys-gen-1"
    sys_5 = tmp_path / "sys-gen-5"
    sys_6 = tmp_path / "sys-gen-2"
    sys_5.mkdir()
    _make_gen_profile(sys_profile, {4: sys_4, 5: sys_5}, current=4)
    mutate = (
        f"rm {_q(sys_profile.parent / 'system-manager-4-link')}"
        if mutation == "deleted"
        else f"ln -sfn {_q(sys_5)} {_q(sys_profile.parent / 'system-manager-4-link')}"
    )
    nix_stub = tmp_path / "bin/nix"
    nix_stub.write_text(
        nix_stub.read_text(encoding="utf-8").replace(
            f"ln -sfn {_q(sys_6)} {_q(sys_profile)}",
            f"{mutate}\n    nix-env -p {_q(sys_profile)} --set {_q(sys_6)}",
        ),
        encoding="utf-8",
    )

    res = subprocess.run(["bash", str(PULL_BIN)], env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 1, res.stdout + res.stderr
    assert sys_profile.resolve() == sys_4.resolve()
    assert home_profile.resolve().name == "home-gen-1"
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert "switch-gen:4" in events
    assert "set:sys-gen-1" in events
    assert "activate:sys-old" in events
    assert "activate:home-old" in events


def test_crewship_pull_rollback_exits_when_set_cannot_reach_old(tmp_path: Path) -> None:
    """When neither --switch-generation nor --set can restore $old, crewship-pull reports the error and
    exits 1 without activating $old."""
    env, sys_profile, _, log_file = _setup_pull_env(tmp_path, verify_rc=1, new_firewall=True)
    sys_4 = tmp_path / "sys-gen-1"
    sys_6 = tmp_path / "sys-gen-2"
    _make_gen_profile(sys_profile, {4: sys_4}, current=4)
    nix_stub = tmp_path / "bin/nix"
    nix_stub.write_text(
        nix_stub.read_text(encoding="utf-8").replace(
            f"ln -sfn {_q(sys_6)} {_q(sys_profile)}",
            f"rm {_q(sys_profile.parent / 'system-manager-4-link')}\n    ln -sfn {_q(sys_6)} {_q(sys_profile)}",
        ),
        encoding="utf-8",
    )
    env["CREWSHIP_TEST_REFUSE_SET"] = "1"

    res = subprocess.run(["bash", str(PULL_BIN)], env=env, capture_output=True, text=True, check=False)
    assert res.returncode == 1
    assert f"rollback did not reach {sys_4.resolve()}" in res.stdout
    assert "activate:sys-old" not in log_file.read_text(encoding="utf-8").splitlines()


@pytest.mark.parametrize(
    "case",
    ["healthy", "fail-switch", "fail-health", "old-gen-deleted", "old-gen-repointed", "same-gen-fail"],
)
def test_crewship_nixos_switch_rolls_back_to_exact_saved_generation(tmp_path: Path, case: str) -> None:
    """Same pattern as CREW-278 in crewship-nixos-switch: restore the saved pre-switch generation number
    (falling back to --set if vanished or repointed), and keep it when new == old."""
    stub_bin = tmp_path / "bin"
    libexec = tmp_path / "libexec"
    libexec.mkdir()
    log_file = tmp_path / "nixos.log"
    switch_bin = libexec / "crewship-nixos-switch"
    switch_bin.symlink_to(NIXOS_SWITCH_BIN)
    (libexec / "crewship-switch-lib.sh").symlink_to(ROOT / "blueprint/maintenance/crewship-switch-lib.sh")
    health_rc = 1 if case in {"fail-health", "old-gen-deleted", "old-gen-repointed", "same-gen-fail"} else 0
    _write_exe(libexec / "crewship-health", f"#!/bin/sh\necho health:{health_rc} >> {_q(log_file)}\nexit {health_rc}\n")

    sys_3 = tmp_path / "sys-gen-3"
    sys_4 = tmp_path / "sys-gen-4"
    sys_5 = tmp_path / "sys-gen-5"
    sys_6 = tmp_path / "sys-gen-6"
    for d, name in ((sys_3, "3"), (sys_4, "4"), (sys_5, "5"), (sys_6, "6")):
        _write_exe(
            d / "bin/switch-to-configuration",
            f"#!/bin/sh\necho switch-to-cfg:{name}:$1 >> {_q(log_file)}\n"
            f"if [ '{name}' = 6 ] && [ '{case}' = old-gen-deleted ]; then rm {_q(tmp_path / 'system-4-link')}; fi\n"
            f"if [ '{name}' = 6 ] && [ '{case}' = old-gen-repointed ]; then ln -sfn {_q(sys_5)} {_q(tmp_path / 'system-4-link')}; fi\n"
            f"if [ '{name}' = 6 ] && [ '{case}' = fail-switch ]; then exit 1; fi\n"
            "exit 0\n",
        )
    profile = tmp_path / "system"
    _make_gen_profile(profile, {3: sys_3, 4: sys_4, 5: sys_5}, current=4)
    nix_conf = tmp_path / "nix.conf"
    nix_conf.write_text(FLEET_NIX_CONF, encoding="utf-8")
    _write_exe(stub_bin / "nix-env", _nix_env(tmp_path / "store", nix_conf, log_file, sys_4, profile))
    env = {
        **os.environ,
        "PATH": f"{stub_bin}:{os.environ['PATH']}",
        "CREWSHIP_NIXOS_PROFILE": str(profile),
        "CREWSHIP_HEALTH_SETTLE": "0",
    }
    target = sys_4 if case == "same-gen-fail" else sys_6

    res = subprocess.run(["bash", str(switch_bin), str(target)], env=env, capture_output=True, text=True, check=False)
    events = log_file.read_text(encoding="utf-8").splitlines()
    if case == "healthy":
        assert res.returncode == 0, res.stdout + res.stderr
        assert os.readlink(profile) == "system-6-link"
        assert profile.resolve() == sys_6.resolve()
        return
    assert res.returncode == 1, res.stdout + res.stderr
    assert profile.resolve() == sys_4.resolve()
    assert "switch-to-cfg:4:switch" in events
    assert "rollback:system" not in events
    if case in {"fail-switch", "fail-health"}:
        assert os.readlink(profile) == "system-4-link"
        assert not (tmp_path / "system-7-link").exists()
        assert "switch-gen:4" in events
        manual = subprocess.run(
            ["nix-env", "-p", str(profile), "--rollback"], env=env, capture_output=True, text=True, check=False
        )
        assert manual.returncode == 0, manual.stderr
        assert os.readlink(profile) == "system-3-link"
        assert profile.resolve() == sys_3.resolve()
    elif case in {"old-gen-deleted", "old-gen-repointed"}:
        assert "switch-gen:4" in events
        assert "set:sys-gen-4" in events
    else:
        assert os.readlink(profile) == "system-4-link"
        assert "switch-gen:4" not in events
        assert events.count("set:sys-gen-4") == 1


def _setup_bootstrap_env(
    tmp_path: Path,
    verify_rc: int,
    new_firewall: bool,
    old_env_in_store: bool = True,
    home_rc: int = 0,
    daemon_rc: int = 0,
) -> tuple[dict[str, str], Path, Path, Path]:
    stub_bin = tmp_path / "bin"
    log_file = tmp_path / "bootstrap.log"
    fw_env, old_fw, new_fw = _firewall_generations(tmp_path, log_file, new_firewall)
    home_dir = tmp_path / "home"
    (home_dir / ".local/state/nix/profiles").mkdir(parents=True)
    nix_store = tmp_path / "nix-store"
    nix_store.mkdir()
    nix_profile = tmp_path / "nix-daemon.sh"
    nix_profile.write_text("# noop\n", encoding="utf-8")
    os_release = tmp_path / "os-release"
    os_release.write_text("ID=ubuntu\nID_LIKE=debian\n", encoding="utf-8")

    sys_old = tmp_path / "sys-gen-1"
    sys_new = tmp_path / "sys-gen-2"
    home_old = tmp_path / "home-gen-1"
    home_new = tmp_path / "home-gen-2"
    _write_exe(
        sys_old / "bin/activate", f"#!/bin/sh\n{old_fw}\necho 'activate:sys-old' >> {_q(log_file)}\n"
    )
    _write_exe(sys_new / "bin/activate", f"#!/bin/sh\necho 'activate:sys-new' >> {_q(log_file)}\n")
    for d, label in ((home_old, "home-old"), (home_new, "home-new")):
        _write_exe(
            d / "activate",
            f"#!/bin/sh\nnix-env -i {_q(d)} || exit 1\necho 'activate:{label}' >> {_q(log_file)}\n",
        )
    store = tmp_path / "store"
    store.mkdir()
    if old_env_in_store:
        (store / f"user-environment-{home_old.name}").touch()
    nix_conf = tmp_path / "nix.conf"
    nix_conf.write_text(FLEET_NIX_CONF, encoding="utf-8")

    sys_profile = tmp_path / "system-manager"
    sys_profile.symlink_to(sys_old)
    home_profile = home_dir / ".local/state/nix/profiles/home-manager"
    home_profile.symlink_to(home_old)

    _write_exe(stub_bin / "id", "#!/bin/sh\necho 0\n")
    _write_exe(stub_bin / "apt-get", "#!/bin/sh\nexit 0\n")
    _write_exe(
        stub_bin / "getent",
        f"#!/bin/sh\necho {_q(f'crew:x:1000:1000::{home_dir}:/bin/bash')}\n",
    )
    _write_exe(
        stub_bin / "sudo",
        """#!/bin/sh
while [ $# -gt 0 ]; do
  case "$1" in
    -u) shift 2 ;;
    -H) shift ;;
    *) break ;;
  esac
done
exec "$@"
""",
    )
    _write_exe(
        stub_bin / "nix",
        f"""#!/bin/sh
if [ "$1" = "flake" ] && [ "$2" = "archive" ]; then
  echo '{{"path":"/nix/store/fake"}}'
  exit 0
fi
case "$*" in
  *system-manager*switch*)
    ln -sfn {_q(sys_new)} {_q(sys_profile)}
    {new_fw}
    echo 'switch:system' >> {_q(log_file)}
    exit 0
    ;;
  *home-manager*switch*)
    ln -sfn {_q(home_new)} {_q(home_profile)}
    nix-env -i {_q(home_new)} || exit 1
    echo 'switch:home' >> {_q(log_file)}
    exit {home_rc}
    ;;
esac
exit 0
""",
    )
    _write_exe(stub_bin / "nix-env", _nix_env(store, nix_conf, log_file, sys_old, sys_profile))
    _write_exe(
        stub_bin / "systemctl",
        f"""#!/bin/sh
if [ "$1" = "start" ] && [ "$2" = "crewship-verify.service" ]; then
  echo 'verify:{verify_rc}' >> {_q(log_file)}
  exit {verify_rc}
fi
if [ "$1" = "restart" ] && [ "$2" = "nix-daemon" ]; then
  echo 'restart:nix-daemon' >> {log_file}
  exit {daemon_rc}
fi
if [ "$1" = "enable" ]; then
  echo "systemctl:$*" >> {log_file}
fi
exit 0
""",
    )

    env = {
        **os.environ,
        "PATH": f"{stub_bin}:{os.environ['PATH']}",
        "CREWSHIP_BOOTSTRAP_OS_RELEASE": str(os_release),
        "CREWSHIP_BOOTSTRAP_NIX_STORE": str(nix_store),
        "CREWSHIP_BOOTSTRAP_NIX_CONF": str(tmp_path / "etc-nix.conf"),
        "CREWSHIP_BOOTSTRAP_NIX_PROFILE": str(nix_profile),
        "CREWSHIP_BOOTSTRAP_SYSTEM_PROFILE": str(sys_profile),
        "CREWSHIP_BOOTSTRAP_LINGER_DIR": str(tmp_path / "linger"),
        **fw_env,
    }
    return env, sys_profile, home_profile, log_file


@pytest.mark.parametrize("daemon_rc", [0, 1])
def test_bootstrap_adds_fleet_cache_to_existing_nix(tmp_path: Path, daemon_rc: int) -> None:
    """A host with Nix from older tooling (the rebuilt agents box) gets the fleet cache of nix/cache.nix
    before its first max-jobs 0 switch; a nix-daemon that does not restart stops the bootstrap."""
    env, sys_profile, _, log_file = _setup_bootstrap_env(
        tmp_path, verify_rc=0, new_firewall=False, daemon_rc=daemon_rc
    )
    conf = tmp_path / "etc-nix.conf"
    conf.write_text("substituters = https://cache.nixos.org\n", encoding="utf-8")
    res = subprocess.run(
        ["sh", str(BOOTSTRAP_BIN), "--flake", "path:/tmp/fake#test-host", "--user", "crew"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    cache_nix = (ROOT / "nix/cache.nix").read_text(encoding="utf-8")
    url = re.search(r'substituters = \[ "([^"]+)" \]', cache_nix)[1]
    keys = " ".join(re.findall(r'"(crewship-nix-cache-\d+:[^"]+)"', cache_nix))
    assert conf.read_text(encoding="utf-8").splitlines() == [
        "substituters = https://cache.nixos.org",
        "experimental-features = nix-command flakes",
        f"extra-substituters = {url}",
        f"extra-trusted-public-keys = {keys}",
    ]
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert "restart:nix-daemon" in events
    if daemon_rc:
        assert res.returncode == 1
        assert "nix-daemon did not restart" in res.stderr
        assert "switch:system" not in events
        assert sys_profile.resolve().name == "sys-gen-1"
    else:
        assert res.returncode == 0, res.stdout + res.stderr
        assert events.index("restart:nix-daemon") < events.index("switch:system")


def test_bootstrap_runs_verify_and_keeps_generation_on_pass(tmp_path: Path) -> None:
    """The new generation turns the Nix firewall off, so bootstrap also turns UFW back on."""
    env, sys_profile, home_profile, log_file = _setup_bootstrap_env(
        tmp_path, verify_rc=0, new_firewall=False
    )
    res = subprocess.run(
        ["sh", str(BOOTSTRAP_BIN), "--flake", "path:/tmp/fake#test-host", "--user", "crew"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert sys_profile.resolve().name == "sys-gen-2"
    assert home_profile.resolve().name == "home-gen-2"
    assert "verify:0" in log_file.read_text(encoding="utf-8")
    _assert_firewall_released(
        tmp_path, log_file.read_text(encoding="utf-8").splitlines(), "switch:system"
    )


def test_bootstrap_reloads_sysctl_before_verify_after_manual_ufw_enable(tmp_path: Path) -> None:
    """Bug: a hand-run `ufw enable` loads /etc/ufw/sysctl.conf, which sets log_martians to 0.

    A re-run of bootstrap.sh with unchanged sysctl files did not restart crewship-sysctl, so the
    real crewship-verify failed and rolled the switch back.
    """
    root, cfg_path, verify_stubs = _setup_valid_root(tmp_path)
    for conf in ("all", "default"):
        (root / f"proc/sys/net/ipv4/conf/{conf}/log_martians").write_text("0\n", encoding="utf-8")
    env, sys_profile, home_profile, log_file = _setup_bootstrap_env(
        tmp_path, verify_rc=0, new_firewall=True
    )
    # Stands in for systemd: a restart of crewship-sysctl runs `sysctl -p` on the declared files.
    _write_exe(
        tmp_path / "bin/systemctl",
        f"""#!/bin/sh
case "$*" in
  "is-active --quiet crewship-sysctl.service")
    exit 0
    ;;
  "restart crewship-sysctl.service")
    echo restart:crewship-sysctl >> '{log_file}'
    echo 1 > '{root}/proc/sys/net/ipv4/conf/all/log_martians'
    echo 1 > '{root}/proc/sys/net/ipv4/conf/default/log_martians'
    ;;
  "start crewship-verify.service")
    echo verify >> '{log_file}'
    PATH='{verify_stubs}':"$PATH" exec '{sys.executable}' '{VERIFY_BIN}' --config '{cfg_path}' --root '{root}'
    ;;
esac
exit 0
""",
    )
    res = subprocess.run(
        ["sh", str(BOOTSTRAP_BIN), "--flake", "path:/tmp/fake#test-host", "--user", "crew"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert sys_profile.resolve().name == "sys-gen-2"
    assert home_profile.resolve().name == "home-gen-2"
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert not any(e.startswith(("rollback:", "switch-gen:", "set:")) for e in events)
    assert events.index("restart:crewship-sysctl") < events.index("verify")


@pytest.mark.parametrize("old_env_in_store", [True, False])
def test_bootstrap_rolls_back_when_verify_fails(tmp_path: Path, old_env_in_store: bool) -> None:
    """The old generation has no Nix firewall, so the rollback also turns UFW back on. The old home's
    activate also builds its user-environment again under the fleet nix.conf when the store lacks it."""
    env, sys_profile, home_profile, log_file = _setup_bootstrap_env(
        tmp_path, verify_rc=1, new_firewall=True, old_env_in_store=old_env_in_store
    )
    home_dir = tmp_path / "home"
    backup_voxl = (
        home_dir / ".local/state/crewship/pre-nix-backup/20261216-010203/oss-fleet/browsers/voxl"
    )
    backup_voxl.parent.mkdir(parents=True)
    backup_voxl.write_text("legacy-voxl\n", encoding="utf-8")
    res = subprocess.run(
        ["sh", str(BOOTSTRAP_BIN), "--flake", "path:/tmp/fake#test-host", "--user", "crew"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 1
    assert sys_profile.resolve().name == "sys-gen-1"
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert "verify:1" in events
    assert "set:sys-gen-1" in events
    assert "rollback:system" not in events
    assert not any(e.startswith("switch-gen:") for e in events)
    assert "activate:sys-old" in events
    assert "activate:home-old" in events
    _assert_firewall_released(tmp_path, events, "activate:sys-old")
    restored_voxl = home_dir / "oss-fleet/browsers/voxl"
    assert restored_voxl.is_file() and restored_voxl.read_text(encoding="utf-8") == "legacy-voxl\n"


def test_bootstrap_clears_state_directory_and_sets_current_home_on_fallback_rollback(
    tmp_path: Path,
) -> None:
    """Unifying bootstrap.sh on crewship-switch-lib.sh clears STATE_DIRECTORY on every user call
    and points current-home at the failed generation when crewship-home-rollback is absent."""
    env, sys_profile, home_profile, log_file = _setup_bootstrap_env(
        tmp_path, verify_rc=1, new_firewall=True
    )
    home_dir = tmp_path / "home"
    check_log = tmp_path / "bootstrap-state-dir.log"
    record = (
        f'if [ -n "${{STATE_DIRECTORY+x}}" ]; then '
        f'echo "$1:SET=$STATE_DIRECTORY" >> {_q(check_log)}; '
        f'else echo "$1:UNSET" >> {_q(check_log)}; fi'
    )
    probe = tmp_path / "probe-state-dir"
    _write_exe(probe, f"#!/bin/sh\n{record}\n")
    nix_stub = tmp_path / "bin/nix"
    nix_stub.write_text(
        nix_stub.read_text(encoding="utf-8").replace(
            "  *home-manager*switch*)\n",
            f"  *home-manager*switch*)\n    {_q(probe)} home-switch\n",
            1,
        ),
        encoding="utf-8",
    )
    old_activate = tmp_path / "home-gen-1/activate"
    old_activate.write_text(
        "#!/bin/sh\n"
        f"{_q(probe)} home-activate\n"
        f"readlink {_q(home_dir / '.local/state/home-manager/gcroots/current-home')} > {_q(tmp_path / 'current-home')}\n"
        f"nix-env -i {_q(tmp_path / 'home-gen-1')} || exit 1\n"
        f"echo 'activate:home-old' >> {_q(log_file)}\n",
        encoding="utf-8",
    )
    old_activate.chmod(0o755)
    env["STATE_DIRECTORY"] = str(tmp_path / "caller-state")

    res = subprocess.run(
        ["sh", str(BOOTSTRAP_BIN), "--flake", "path:/tmp/fake#test-host", "--user", "crew"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 1, res.stdout + res.stderr
    assert sys_profile.resolve().name == "sys-gen-1"
    assert home_profile.resolve().name == "home-gen-2"
    assert (tmp_path / "current-home").read_text(encoding="utf-8").strip() == str(
        (tmp_path / "home-gen-2").resolve()
    )
    assert check_log.read_text(encoding="utf-8").splitlines() == [
        "home-switch:UNSET",
        "home-activate:UNSET",
    ]


def test_restore_pre_nix_paths_replaces_nix_home_link_only_on_undo(tmp_path: Path) -> None:
    """first-switch-undo.sh runs it with `undo`, so a node_modules link into the Nix home gives way to the
    backed-up folder (docs/agent-host-move.md, Undo); a rollback's run without `undo` keeps it."""
    rel = ".local/share/crewship/imessage/node_modules"
    store_link = f"/nix/store/7x2k9q-home-manager-files/{rel}"
    for mode in ("", "undo"):
        home_dir = tmp_path / (mode or "rollback")
        backed_up = home_dir / ".local/state/crewship/pre-nix-backup/20261216-010203" / rel
        (backed_up / "spectrum-ts").mkdir(parents=True)
        (backed_up / "spectrum-ts/package.json").write_text(
            '{"version": "0.4.1"}\n', encoding="utf-8"
        )
        dest = home_dir / rel
        dest.parent.mkdir(parents=True)
        dest.symlink_to(store_link)
        res = subprocess.run(
            ["sh", str(RESTORE_BIN), str(home_dir), *([mode] if mode else [])],
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode == 0, res.stderr
        if mode == "undo":
            assert not dest.is_symlink()
            assert (dest / "spectrum-ts/package.json").read_text(
                encoding="utf-8"
            ) == '{"version": "0.4.1"}\n'
        else:
            assert os.readlink(dest) == store_link
            assert (backed_up / "spectrum-ts/package.json").is_file()


def test_bootstrap_rolls_back_when_the_home_switch_fails(tmp_path: Path) -> None:
    """Review finding: a home switch that fails during activation leaves its profile on the failed generation, so
    bootstrap returns both the system and the home to the generations from before the run."""
    env, sys_profile, home_profile, log_file = _setup_bootstrap_env(tmp_path, verify_rc=0, new_firewall=True, home_rc=1)
    res = subprocess.run(
        ["sh", str(BOOTSTRAP_BIN), "--flake", "path:/tmp/fake#test-host", "--user", "crew"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 1
    assert sys_profile.resolve().name == "sys-gen-1"
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert "switch:home" in events
    assert "set:sys-gen-1" in events
    assert "rollback:system" not in events
    assert "activate:sys-old" in events
    assert "activate:home-old" in events
    assert not any(e.startswith("verify:") for e in events)


@pytest.mark.parametrize("fail_at", ["home-switch", "verify"])
def test_bootstrap_rolls_back_to_exact_saved_generation_with_higher_gen(
    tmp_path: Path, fail_at: str
) -> None:
    """When gen 4 is active and stale gen 5 already exists, a failed bootstrap switch that appends
    gen 6 must restore gen 4 directly instead of stepping back one link to gen 5 or appending gen 7."""
    env, sys_profile, _, log_file = _setup_bootstrap_env(
        tmp_path,
        verify_rc=int(fail_at == "verify"),
        new_firewall=True,
        home_rc=int(fail_at == "home-switch"),
    )
    sys_3 = tmp_path / "sys-gen-3"
    sys_4 = tmp_path / "sys-gen-1"
    sys_5 = tmp_path / "sys-gen-5"
    sys_6 = tmp_path / "sys-gen-2"
    sys_3.mkdir()
    sys_5.mkdir()
    _make_gen_profile(sys_profile, {3: sys_3, 4: sys_4, 5: sys_5}, current=4)
    nix_stub = tmp_path / "bin/nix"
    nix_stub.write_text(
        nix_stub.read_text(encoding="utf-8").replace(
            f"ln -sfn {_q(sys_6)} {_q(sys_profile)}",
            f"nix-env -p {_q(sys_profile)} --set {_q(sys_6)}",
        ),
        encoding="utf-8",
    )

    res = subprocess.run(
        ["sh", str(BOOTSTRAP_BIN), "--flake", "path:/tmp/fake#test-host", "--user", "crew"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 1, res.stdout + res.stderr
    assert os.readlink(sys_profile) == "system-manager-4-link"
    assert sys_profile.resolve() == sys_4.resolve()
    assert not (sys_profile.parent / "system-manager-7-link").exists()
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert "switch-gen:4" in events
    assert "rollback:system" not in events
    assert "activate:sys-old" in events
    assert "activate:home-old" in events
    if fail_at == "verify":
        _assert_firewall_released(tmp_path, events, "activate:sys-old")
    else:
        assert not any(e.startswith("verify:") for e in events)

    manual = subprocess.run(
        ["nix-env", "-p", str(sys_profile), "--rollback"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert manual.returncode == 0, manual.stderr
    assert os.readlink(sys_profile) == "system-manager-3-link"
    assert sys_profile.resolve() == sys_3.resolve()


@pytest.mark.parametrize("mutation", ["deleted", "repointed"])
def test_bootstrap_rollback_falls_back_to_set_when_old_gen_missing_or_repointed(
    tmp_path: Path, mutation: str
) -> None:
    """If the saved generation link vanishes or moves before rollback, bootstrap.sh falls back to
    `nix-env --set $old` so the profile still returns to the exact saved store path."""
    env, sys_profile, _, log_file = _setup_bootstrap_env(
        tmp_path, verify_rc=1, new_firewall=True
    )
    sys_4 = tmp_path / "sys-gen-1"
    sys_5 = tmp_path / "sys-gen-5"
    sys_6 = tmp_path / "sys-gen-2"
    sys_5.mkdir()
    _make_gen_profile(sys_profile, {4: sys_4, 5: sys_5}, current=4)
    mutate = (
        f"rm {_q(sys_profile.parent / 'system-manager-4-link')}"
        if mutation == "deleted"
        else f"ln -sfn {_q(sys_5)} {_q(sys_profile.parent / 'system-manager-4-link')}"
    )
    nix_stub = tmp_path / "bin/nix"
    nix_stub.write_text(
        nix_stub.read_text(encoding="utf-8").replace(
            f"ln -sfn {_q(sys_6)} {_q(sys_profile)}",
            f"{mutate}\n    nix-env -p {_q(sys_profile)} --set {_q(sys_6)}",
        ),
        encoding="utf-8",
    )

    res = subprocess.run(
        ["sh", str(BOOTSTRAP_BIN), "--flake", "path:/tmp/fake#test-host", "--user", "crew"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 1, res.stdout + res.stderr
    assert sys_profile.resolve() == sys_4.resolve()
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert "switch-gen:4" in events
    assert "set:sys-gen-1" in events
    assert "activate:sys-old" in events
    assert "activate:home-old" in events


def test_bootstrap_rollback_exits_when_set_cannot_reach_old(tmp_path: Path) -> None:
    """When neither --switch-generation nor --set can restore $old, bootstrap.sh reports the error
    and exits 1 without activating $old or rolling back the home profile."""
    env, sys_profile, _, log_file = _setup_bootstrap_env(
        tmp_path, verify_rc=1, new_firewall=True
    )
    sys_4 = tmp_path / "sys-gen-1"
    sys_6 = tmp_path / "sys-gen-2"
    _make_gen_profile(sys_profile, {4: sys_4}, current=4)
    nix_stub = tmp_path / "bin/nix"
    nix_stub.write_text(
        nix_stub.read_text(encoding="utf-8").replace(
            f"ln -sfn {_q(sys_6)} {_q(sys_profile)}",
            f"rm {_q(sys_profile.parent / 'system-manager-4-link')}\n    ln -sfn {_q(sys_6)} {_q(sys_profile)}",
        ),
        encoding="utf-8",
    )
    env["CREWSHIP_TEST_REFUSE_SET"] = "1"

    res = subprocess.run(
        ["sh", str(BOOTSTRAP_BIN), "--flake", "path:/tmp/fake#test-host", "--user", "crew"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 1
    assert f"rollback did not reach {sys_4.resolve()}" in res.stderr
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert "activate:sys-old" not in events
    assert "activate:home-old" not in events


def test_bootstrap_rolls_back_the_home_through_the_failed_generation(tmp_path: Path) -> None:
    """Review finding: bootstrap.sh goes back to main's home on a first upgrade, so it runs the failed generation's
    crewship-home-rollback, which stops what the failed switch started."""
    env, _, _, log_file = _setup_bootstrap_env(tmp_path, verify_rc=0, new_firewall=True, home_rc=1)
    _home_rollback(tmp_path / "home-gen-2", log_file)
    res = subprocess.run(
        ["sh", str(BOOTSTRAP_BIN), "--flake", "path:/tmp/fake#test-host", "--user", "crew"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 1
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert f"home-rollback:{(tmp_path / 'home-gen-2').resolve()} {(tmp_path / 'home-gen-1').resolve()}" in events
    assert "activate:home-old" not in events



@pytest.mark.parametrize("fail", ["verify", "home-switch", None])
def test_bootstrap_undoes_a_first_switch(tmp_path: Path, fail: str | None) -> None:
    """Review finding: on a host with no system-manager or Home Manager generation (the rebuilt agents box), a failed
    first switch had nothing to roll back to and kept the switched config. bootstrap.sh now runs
    first-switch-undo.sh: deactivate (which puts back nix.conf), the account files from before, and the home's links
    and crewship-bak files; a verify that passes keeps the switch and stops the undo timer."""
    run_env, sys_profile, home_profile, log_file = _setup_bootstrap_env(
        tmp_path, verify_rc=1 if fail == "verify" else 0, new_firewall=True, home_rc=1 if fail == "home-switch" else 0
    )
    sys_profile.unlink()
    home_profile.unlink()
    unit = Path(run_env["CREWSHIP_FIREWALL_UNIT"])
    accounts = tmp_path / "etc/passwd"
    accounts.write_text("crew:x:1000:1000::/home/crew:/bin/bash\n", encoding="utf-8")
    _write_exe(
        tmp_path / "sys-gen-2/bin/deactivate",
        f"#!/bin/sh\nrm -f {unit}\necho 'crew:x:1000:1000::/home/crew:/usr/sbin/nologin' > {accounts}\n"
        f"echo 'deactivate:sys' >> {log_file}\n",
    )
    # The home activation writes files that are no links, such as ~/.cargo/config.toml, and a switch makes /etc/crewship.
    switch_writes = f"mkdir -p {tmp_path}/home/.cargo {tmp_path}/etc/crewship; echo 'target-dir' > {tmp_path}/home/.cargo/config.toml"
    stub_bin = tmp_path / "bin"
    _write_exe(
        stub_bin / "nix-env",
        f'#!/bin/sh\ncase $1 in -e) echo "erase:$2" >> {log_file} ;; -i) echo "install:$(basename "$2")" >> {log_file} ;; esac\n',
    )
    _write_exe(stub_bin / "systemd-run", f'#!/bin/sh\necho "systemd-run:$*" >> {log_file}\n')
    nix_stub = (stub_bin / "nix").read_text(encoding="utf-8")
    (stub_bin / "nix").write_text(nix_stub.replace("    echo 'switch:system'", f"    {switch_writes}\n    echo 'switch:system'"), encoding="utf-8")
    home_dir = tmp_path / "home"
    (home_dir / "notes.txt").write_text("the account's own file\n", encoding="utf-8")
    (tmp_path / "home-gen-2/home-files").mkdir()
    (tmp_path / "home-gen-2/home-files/.bashrc").write_text("nix bashrc\n", encoding="utf-8")
    (home_dir / ".bashrc").symlink_to("/nix/store/0aw7n1c-home-manager-files/.bashrc")
    (home_dir / ".bashrc.crewship-bak").write_text("own bashrc\n", encoding="utf-8")
    state = tmp_path / "crewship/first-switch"
    run_env.update(
        CREWSHIP_BOOTSTRAP_ETC=str(tmp_path / "etc"),
        CREWSHIP_FIRST_SWITCH_STATE=str(state),
    )

    res = subprocess.run(
        ["sh", str(BOOTSTRAP_BIN), "--flake", "path:/tmp/fake#test-host", "--user", "crew"],
        env=run_env,
        capture_output=True,
        text=True,
        check=False,
    )
    events = log_file.read_text(encoding="utf-8").splitlines()
    timer = [e for e in events if e.startswith("systemd-run:")]
    assert len(timer) == 1 and timer[0].endswith("first-switch-undo.sh --user crew")
    assert events.index(timer[0]) < events.index("switch:system")
    assert not state.exists()
    if fail is None:
        assert res.returncode == 0, res.stdout + res.stderr
        assert "deactivate:sys" not in events
        assert sys_profile.resolve().name == "sys-gen-2"
        return
    assert res.returncode == 1
    assert "first-switch-undo: done" in res.stdout
    assert events.index("erase:home-manager-path") < events.index("deactivate:sys")
    _assert_firewall_released(tmp_path, events, "deactivate:sys")
    assert not sys_profile.exists() and not sys_profile.is_symlink()
    assert not home_profile.exists() and not home_profile.is_symlink()
    assert (home_dir / ".bashrc").read_text(encoding="utf-8") == "own bashrc\n"
    assert accounts.read_text(encoding="utf-8") == "crew:x:1000:1000::/home/crew:/bin/bash\n"
    assert not (home_dir / ".cargo").exists()
    assert not (tmp_path / "etc/crewship").exists()
    assert (home_dir / "notes.txt").read_text(encoding="utf-8") == "the account's own file\n"
    assert not (tmp_path / "crewship").exists()


def test_bootstrap_first_switch_creates_the_account(tmp_path: Path) -> None:
    """Review finding: on a root install (dock picks coder) or install.sh --user NAME, the system switch creates the
    account, so first-switch-undo.sh --save ran find on an empty home and stopped bootstrap.sh before the switch.
    Live finding on a fresh 24.04 VM: logind had not read the linger file that the switch wrote, so the new account had
    no user manager and verify found no user bus; bootstrap.sh now runs loginctl enable-linger before the home switch."""
    run_env, sys_profile, home_profile, log_file = _setup_bootstrap_env(tmp_path, verify_rc=0, new_firewall=True)
    sys_profile.unlink()
    home_profile.unlink()
    stub_bin = tmp_path / "bin"
    created = tmp_path / "account-created"
    _write_exe(
        stub_bin / "getent",
        f"#!/bin/sh\n[ -e {_q(created)} ] || exit 2\necho {_q(f'crew:x:1001:1001::{tmp_path / 'home'}:/bin/bash')}\n",
    )
    _write_exe(stub_bin / "systemd-run", f'#!/bin/sh\necho "systemd-run:$*" >> {log_file}\n')
    nix_stub = (stub_bin / "nix").read_text(encoding="utf-8")
    (stub_bin / "nix").write_text(
        nix_stub.replace(
            "    echo 'switch:system'",
            f"    touch {_q(created)}; mkdir -p {_q(tmp_path / 'linger')}; touch {_q(tmp_path / 'linger/crew')}\n"
            "    echo 'switch:system'",
        ),
        encoding="utf-8",
    )
    _write_exe(stub_bin / "loginctl", f'#!/bin/sh\necho "loginctl:$*" >> {log_file}\n')
    state = tmp_path / "crewship/first-switch"
    run_env.update(CREWSHIP_BOOTSTRAP_ETC=str(tmp_path / "etc"), CREWSHIP_FIRST_SWITCH_STATE=str(state))

    res = subprocess.run(
        ["sh", str(BOOTSTRAP_BIN), "--flake", "path:/tmp/fake#test-host", "--user", "crew"],
        env=run_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    events = log_file.read_text(encoding="utf-8").splitlines()
    assert events.index("switch:system") < events.index("loginctl:enable-linger crew") < events.index("switch:home")
    assert sys_profile.resolve().name == "sys-gen-2"
    assert not state.exists()
