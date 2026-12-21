"""Memory caps task: drop-ins sized from fake RAM and swap facts, written to a throwaway root.

`systemctl` is a stub that records its calls and reports the memory use the test sets,
so no real unit is read or changed.
"""

import getpass
import grp
import json
import os
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
UID = os.getuid()


def apply(tmp_path, facts, *flags, rex_bytes=0, user_bytes=0):
    home = tmp_path / "home"
    (home / ".config/systemd/user").mkdir(parents=True, exist_ok=True)
    # The user-manager tasks run with crewship_user_systemd_env, whose PATH starts at
    # ~/.local/bin, so the stub must live there or the real systemctl would answer.
    stub = home / ".local/bin/systemctl"
    stub.parent.mkdir(parents=True, exist_ok=True)
    stub.write_text(
        "#!/bin/sh\n"
        f'echo "$*" >> {tmp_path}/calls\n'
        f'case "$*" in *"show -p MemoryCurrent --value rex.service") echo {rex_bytes} ;;'
        f' *"show -p MemoryCurrent --value user@{UID}.service") echo {user_bytes} ;;'
        ' *"show -p MemoryCurrent"*) echo "[not set]" ;; esac\n'
    )
    stub.chmod(0o755)
    playbook = tmp_path / "caps.yml"
    playbook.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars_files": [str(f) for f in sorted((ROOT / "blueprint/ansible/group_vars/all").glob("*.yml"))],
                    "tasks": [{"ansible.builtin.import_tasks": str(ROOT / "blueprint/ansible/tasks/memory_caps.yml")}],
                    "handlers": [
                        {"name": "user", "ansible.builtin.debug": {"msg": "x"}, "listen": "reload user systemd"},
                        {"name": "system", "ansible.builtin.debug": {"msg": "x"}, "listen": "reload system systemd"},
                    ],
                }
            ]
        )
    )
    variables = {
        "ansible_become": False,
        "crewship_repo": str(ROOT),
        "crewship_blueprint": str(ROOT / "blueprint"),
        "crewship_become_target": False,
        "crewship_group": grp.getgrgid(os.getgid()).gr_name,
        "crewship_user_uid": str(UID),
        "crewship_systemd_system_dir": str(tmp_path / "etc"),
        "ansible_facts": facts,
        # Never the real user bus, even if a stub were missed.
        "crewship_user_runtime_dir": str(tmp_path / "run"),
        "crewship": {"user": getpass.getuser(), "home": str(home), "start_services": True,
                     "fleet": {"memory_caps": {"enabled": True}}},
    }
    env = {**os.environ, "PATH": f"{stub.parent}:{os.environ['PATH']}"}
    result = subprocess.run(
        [Path(sys.executable).parent / "ansible-playbook", "-i", "localhost,", str(playbook),
         "--extra-vars", json.dumps(variables), *flags],
        capture_output=True, text=True, env=env, cwd=tmp_path,
    )
    return result, home


def changed(result):
    assert result.returncode == 0, result.stdout + result.stderr
    return int(result.stdout.rsplit("changed=", 1)[1].split()[0])


def setting(path, key):
    return next(line.split("=", 1)[1] for line in path.read_text().splitlines() if line.startswith(key + "="))


def calls(tmp_path):
    path = tmp_path / "calls"
    return [c for c in path.read_text().splitlines() if "set-property" in c] if path.exists() else []


def test_caps_come_from_ram_and_swap_and_a_second_apply_changes_nothing(tmp_path):
    facts = {"memtotal_mb": 23459, "swaptotal_mb": 12287}
    result, home = apply(tmp_path, facts)
    assert changed(result) > 0
    etc = tmp_path / "etc"
    assert setting(etc / f"user@{UID}.service.d/60-crewship-memory.conf", "MemoryMax") == "21583M"
    assert setting(etc / "system.slice.d/60-crewship-memory.conf", "MemoryLow") == "512M"
    rex = home / ".config/systemd/user/rex.service.d"
    assert setting(rex / "61-crewship-memory.conf", "MemoryMax") == "19424M"
    assert setting(rex / "61-crewship-memory.conf", "MemorySwapMax") == "11058M"
    assert setting(rex / "60-crewship-limits.conf", "OOMPolicy") == "continue"
    assert setting(rex / "60-crewship-limits.conf", "StartLimitIntervalSec") == "900"
    assert setting(rex / "60-crewship-limits.conf", "StartLimitBurst") == "5"
    assert calls(tmp_path) == [
        f"set-property --runtime user@{UID}.service MemoryMax=21583M",
        "set-property --runtime system.slice MemoryLow=512M",
        "--user set-property --runtime rex.service TasksMax=8192",
        "--user set-property --runtime rex.service MemoryMax=19424M MemorySwapMax=11058M",
    ]
    assert len(calls(tmp_path)) == 4
    assert not [c for c in (tmp_path / "calls").read_text().splitlines() if "restart" in c]
    (tmp_path / "calls").unlink()
    result, _ = apply(tmp_path, facts)
    assert changed(result) == 0
    assert calls(tmp_path) == []


def test_a_small_host_keeps_at_least_one_gib_and_no_swap_means_no_swap(tmp_path):
    result, home = apply(tmp_path, {"memtotal_mb": 3900, "swaptotal_mb": 0})
    assert changed(result) > 0
    assert setting(tmp_path / f"etc/user@{UID}.service.d/60-crewship-memory.conf", "MemoryMax") == "2876M"
    rex = home / ".config/systemd/user/rex.service.d/61-crewship-memory.conf"
    assert setting(rex, "MemoryMax") == "2588M"
    assert setting(rex, "MemorySwapMax") == "0M"


def test_a_memory_cap_below_current_use_is_not_written_but_the_restart_limit_is(tmp_path):
    result, home = apply(
        tmp_path, {"memtotal_mb": 23459, "swaptotal_mb": 12287},
        rex_bytes=20 << 30, user_bytes=30 << 30,
    )
    assert changed(result) > 0
    rex = home / ".config/systemd/user/rex.service.d"
    assert not (rex / "61-crewship-memory.conf").exists()
    assert setting(rex / "60-crewship-limits.conf", "StartLimitBurst") == "5"
    assert not (tmp_path / f"etc/user@{UID}.service.d/60-crewship-memory.conf").exists()
    assert "rex.service uses 20480 MiB, at or above its 19424 MiB cap" in result.stdout
    assert f"user@{UID}.service uses 30720 MiB, at or above its 21583 MiB cap" in result.stdout
    assert [c for c in calls(tmp_path) if "rex" in c] == ["--user set-property --runtime rex.service TasksMax=8192"]
    assert calls(tmp_path) == [
        "set-property --runtime system.slice MemoryLow=512M",
        "--user set-property --runtime rex.service TasksMax=8192",
    ]


def test_check_mode_writes_nothing(tmp_path):
    result, home = apply(tmp_path, {"memtotal_mb": 23459, "swaptotal_mb": 12287}, "--check")
    assert changed(result) > 0
    assert not (tmp_path / "etc").exists()
    assert calls(tmp_path) == []


def test_a_host_too_small_for_a_reserve_is_refused(tmp_path):
    result, _ = apply(tmp_path, {"memtotal_mb": 1800, "swaptotal_mb": 0})
    assert result.returncode != 0
    assert "memory_caps needs more than 1024 MiB" in result.stdout
