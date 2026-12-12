"""Check Home Manager's timer selection without contacting the user's systemd manager."""

import subprocess
from pathlib import Path

import pytest

HELPER = Path(__file__).resolve().parents[1] / "nix/home/start-user-timers.sh"


@pytest.mark.parametrize("reload_fails", [False, True])
def test_start_only_managed_timer_pairs(tmp_path, reload_fails):
    units = tmp_path / ".config/systemd/user"
    wants = units / "timers.target.wants"
    wants.mkdir(parents=True)
    for name in (
        "valid",
        "disabled",
        "override",
        "shadow",
        "foreign-service",
        "retargeted",
        "instance@name",
    ):
        for suffix in ("timer", "service"):
            (units / f"{name}.{suffix}").touch()
        (wants / f"{name}.timer").symlink_to(units / f"{name}.timer")
    (units / "unrelated.timer").touch()
    (tmp_path / "outside").touch()
    stub = tmp_path / "systemctl"
    stub.write_text(
        """#!/bin/bash
set -eu
case "$2" in
  daemon-reload) exit "$FAIL" ;;
  is-enabled) [ "$5" != disabled.timer ] ;;
  show)
    if [ "$4" = --property=DropInPaths ]; then
      if [ "$6" = override.service ]; then echo "$MOCK_ROOT/outside"; fi
    elif [ "$4" = --property=Unit ]; then
      if [ "$6" = retargeted.timer ]; then echo outside.service; else echo "${6%.timer}.service"; fi
    elif [ "$6" = shadow.timer ] || [ "$6" = foreign-service.service ]; then
      echo "$MOCK_ROOT/outside"
    else
      echo "$MOCK_ROOT/.config/systemd/user/$6"
    fi ;;
  start) echo "$5" ;;
  *) exit 99 ;;
esac
"""
    )
    stub.chmod(0o700)
    result = subprocess.run(
        ["bash", HELPER, stub, tmp_path],
        env={"PATH": "/usr/bin:/bin", "MOCK_ROOT": str(tmp_path), "FAIL": str(int(reload_fails))},
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout.splitlines() == ([] if reload_fails else ["valid.timer"])
