import subprocess
import sys
from pathlib import Path

from host_path import host_path

LAUNCHER = Path(__file__).parents[1] / "blueprint/maintenance/fallow.py"
HOLD = "00000000-0000-4000-8000-000000000001"


def launch(folder, *args, listing=None):
    recorder = folder / "fallow"
    recorder.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
    recorder.chmod(0o755)
    load = folder / "infinitary-load-axi"
    load.write_text(
        '#!/bin/sh\nif [ "$#" = 0 ]; then echo "$LISTING"; else printf "%s\\n" "$@"; fi\n'
    )
    load.chmod(0o755)
    env = {"PATH": host_path(folder)}
    if listing is not None:
        env.update(INFINITARY_LOAD_HOLD=HOLD, LISTING=listing)
    return subprocess.check_output(
        [sys.executable, LAUNCHER, recorder, *args], env=env, text=True
    ).splitlines()


def test_fallow_gate_obeys_processor_and_caller_limits(tmp_path):
    for processors in range(1, 6):
        listing = (
            "  00000000-0000-4000-8000-000000000002,00000001,2,58720256,running,0,1622,1618\n"
            f"  {HOLD},00000001,{processors},62914560,running,0,1444,1438"
        )
        for request in range(6):
            args = ["--threads", str(request)] if request else []
            actual = launch(tmp_path, "audit", *args, "--base", "origin/main", listing=listing)
            expected = min(4, processors, request or 4)
            assert actual == ["--threads", str(expected), "audit", "--base", "origin/main"]
    expanded = f"  - id: {HOLD}\n    taskId: 00000001\n    demand:\n      cpu: 2\n      memoryBytes: 62914560"
    assert launch(tmp_path, "audit", "--threads=0", listing=expanded) == ["--threads", "2", "audit"]


def test_direct_audit_reserves_only_the_workers_it_uses(tmp_path):
    for option, expected in [([], "4"), (["--threads=1"], "1"), (["--threads=96"], "4")]:
        actual = launch(tmp_path, *option, "audit", "--base", "HEAD")
        assert actual[:4] == ["run", "--processors", expected, "--memory-mib"]
        assert int(actual[4]) > 0
        assert actual[5:7] == ["--", str(tmp_path / "fallow")]
        assert actual[7:] == ["--threads", expected, "audit", "--base", "HEAD"]


def test_missing_reading_and_non_audits_do_not_request_another_hold(tmp_path):
    assert launch(tmp_path, "audit", listing="") == ["--threads", "4", "audit"]
    assert launch(tmp_path, "health", "--", "audit") == ["--threads", "4", "health", "--", "audit"]
