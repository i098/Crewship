"""blueprint/maintenance/crewship-journald-ratelimit: restart journald for a new fleet rate-limit drop-in, never at a boot
where journald already read it (a restart there lost a boot unit's log lines in the Nix proof VM)."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "blueprint/maintenance/crewship-journald-ratelimit"
DROPIN = "/nix/store/0c4mz3l1v8kq9x2w7r5b6n3d1f8g2h4j-50-fleet-ratelimit.conf"
OLDER_DROPIN = "/nix/store/7p2s9d4f6g8h1j3k5l0z2x4c6v8b1n3m-50-fleet-ratelimit.conf"


def _run(
    tmp_path: Path, system_state: str, stamp_text: str | None
) -> tuple[subprocess.CompletedProcess[str], list[str], Path]:
    calls = tmp_path / "systemctl.calls"
    systemctl = tmp_path / "systemctl"
    systemctl.write_text(
        f"""#!/bin/sh
echo "$*" >> {calls}
if [ "$1" = "is-system-running" ]; then echo {system_state}; fi
"""
    )
    systemctl.chmod(0o755)
    stamp = tmp_path / "state/journald-ratelimit.applied"
    if stamp_text is not None:
        stamp.parent.mkdir(parents=True)
        stamp.write_text(stamp_text)
    env = {
        **os.environ,
        "CREWSHIP_SYSTEMCTL_BIN": str(systemctl),
        "CREWSHIP_JOURNALD_STAMP": str(stamp),
    }
    proc = subprocess.run([str(SCRIPT), DROPIN], env=env, capture_output=True, text=True)
    return proc, calls.read_text().splitlines(), stamp


def test_boot_with_the_drop_in_journald_already_read_does_not_restart_journald(
    tmp_path: Path,
) -> None:
    proc, calls, stamp = _run(tmp_path, "starting", DROPIN + "\n")
    assert proc.returncode == 0, proc.stderr
    assert "restart systemd-journald.service" not in calls
    assert stamp.read_text() == DROPIN + "\n"


def test_first_install_restarts_journald_and_records_the_drop_in(tmp_path: Path) -> None:
    proc, calls, stamp = _run(tmp_path, "starting", None)
    assert proc.returncode == 0, proc.stderr
    assert "restart systemd-journald.service" in calls
    assert stamp.read_text() == DROPIN + "\n"


def test_switch_that_changes_the_drop_in_restarts_journald(tmp_path: Path) -> None:
    proc, calls, stamp = _run(tmp_path, "running", OLDER_DROPIN + "\n")
    assert proc.returncode == 0, proc.stderr
    assert "restart systemd-journald.service" in calls
    assert stamp.read_text() == DROPIN + "\n"
