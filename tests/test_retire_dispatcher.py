import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "blueprint/maintenance/retire-dispatcher.sh"


def test_dispatcher_stop_gets_user_runtime_when_home_activation_inherits_none(tmp_path):
    unit = tmp_path / ".config/systemd/user/cf-runner-dispatch.service"
    unit.parent.mkdir(parents=True)
    unit.touch()
    systemctl = tmp_path / "systemctl"
    systemctl.write_text('#!/bin/sh\necho "$XDG_RUNTIME_DIR $*" > "$HOME/stop"\n')
    systemctl.chmod(0o755)
    subprocess.run([SCRIPT, "live", systemctl], env={"HOME": tmp_path, "PATH": os.environ["PATH"]}, check=True)
    assert (tmp_path / "stop").read_text() == f"/run/user/{os.getuid()} --user stop {unit.name}\n"
    assert not unit.exists()
