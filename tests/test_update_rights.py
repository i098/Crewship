"""Tests for blueprint/maintenance/update-rights/check.sh, the app's install and update rights."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from host_path import host_path

ROOT = Path(__file__).resolve().parent.parent
CHECK = ROOT / "blueprint/maintenance/update-rights/check.sh"


def _write_exe(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    path.chmod(0o755)


def _run_check(
    tmp_path: Path,
    *,
    true_rc: int = 0,
    shell_rc: int = 0,
    version: str = "0.8.20~alpha.220",
) -> subprocess.CompletedProcess[str]:
    stub = tmp_path / "bin"
    _write_exe(
        stub / "sudo",
        f"""#!/bin/sh
[ "$1" = "-n" ] || {{ echo "unexpected sudo args: $*" >&2; exit 2; }}
if [ "$2" = "true" ]; then
  if [ "{true_rc}" = 0 ]; then exit 0; fi
  echo "sudo: The 'no new privileges' flag is set" >&2
  exit 1
fi
if [ "$2" = "--" ] && [ "$3" = "/bin/sh" ] && [ "$4" = "-c" ] && [ "$5" = "id -u" ]; then
  if [ "{shell_rc}" = 0 ]; then echo 0; exit 0; fi
  echo "sudo: refused" >&2
  exit 1
fi
echo "unexpected sudo args: $*" >&2
exit 2
""",
    )
    _write_exe(
        stub / "dpkg-query",
        f"""#!/bin/sh
if [ "$1" = "-W" ] && [ "$2" = "-f" ] && [ "$3" = '${{Version}}' ] && [ "$4" = "infinitary" ]; then
  echo "{version}"
  exit 0
fi
exit 1
""",
    )
    os_release = tmp_path / "os-release"
    os_release.write_text('ID=ubuntu\nVERSION_ID="24.04"\n', encoding="utf-8")
    return subprocess.run(
        ["sh", str(CHECK)],
        env={
            **os.environ,
            "PATH": host_path(stub),
            "UPDATE_RIGHTS_OS_RELEASE": str(os_release),
        },
        capture_output=True,
        text=True,
        check=False,
    )


def test_check_sh_prints_ok_when_package_sudo_rights_work(tmp_path: Path) -> None:
    res = _run_check(tmp_path)
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "ok package 0.8.20~alpha.220"


def test_check_sh_reports_a_lost_sudo_true_right(tmp_path: Path) -> None:
    res = _run_check(tmp_path, true_rc=1)
    assert res.returncode == 1
    assert "LOST: sudo -n true:" in res.stdout
    assert not res.stdout.startswith("ok ")


def test_check_sh_reports_a_lost_root_shell_right(tmp_path: Path) -> None:
    res = _run_check(tmp_path, shell_rc=1)
    assert res.returncode == 1
    assert "LOST: sudo -n -- /bin/sh -c:" in res.stdout
    assert not res.stdout.startswith("ok ")


def test_check_sh_reports_each_lost_right_once(tmp_path: Path) -> None:
    res = _run_check(tmp_path, true_rc=1, shell_rc=1)
    assert res.returncode == 1
    lines = res.stdout.splitlines()
    assert sum(line.startswith("LOST: sudo -n true:") for line in lines) == 1
    assert sum(line.startswith("LOST: sudo -n -- /bin/sh -c:") for line in lines) == 1
