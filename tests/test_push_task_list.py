import os
import sqlite3
import subprocess
from pathlib import Path

from host_path import host_path

SCRIPT = Path(__file__).resolve().parent.parent / "blueprint/maintenance/push-task-list"


def _push(tmp_path: Path, rows: list[tuple], ssh_tail: str = 'exec sh -c "$1"') -> tuple[subprocess.CompletedProcess[str], Path]:
    db = tmp_path / "firstmate.db"
    with sqlite3.connect(db) as connection:
        connection.execute("create table v_tasks_v1 (key, task_id, status, closed_at)")
        connection.executemany("insert into v_tasks_v1 values (?, ?, ?, ?)", rows)
    remote_home = tmp_path / "remote"
    work = remote_home / ".config/infinitary/work"
    work.mkdir(parents=True)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ssh = bin_dir / "ssh"
    ssh.write_text(f'#!/bin/sh\nshift 5\nexport HOME="{remote_home}"\n{ssh_tail}\n', encoding="utf-8")
    ssh.chmod(0o755)
    (bin_dir / "python3").symlink_to(os.path.realpath(subprocess.check_output(["which", "python3"], text=True).strip()))
    result = subprocess.run(
        [str(SCRIPT), "worker-host"],
        env={"PATH": host_path(bin_dir), "HOME": str(tmp_path), "INFINITARY_DB": str(db)},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    return result, work / "task-list.tsv"


def test_list_holds_close_times_in_seconds_and_zero_for_open_tasks(tmp_path: Path) -> None:
    rows = [
        ("BOA-221", "aaaaaaa1", "done", 1798000000999),
        ("BOA-222", "aaaaaaa2", "dropped", 1798000001000),
        ("BOA-223", "aaaaaaa3", "active", None),
        ("BOA-224", "aaaaaaa4", "open", 1797000000000),
        (None, "aaaaaaa5", "done", 1798000000000),
    ]
    result, task_list = _push(tmp_path, rows)
    assert result.returncode == 0, result.stderr
    assert task_list.read_text(encoding="utf-8").splitlines() == [
        "BOA-221\taaaaaaa1\t1798000000",
        "BOA-222\taaaaaaa2\t1798000001",
        "BOA-223\taaaaaaa3\t0",
        "BOA-224\taaaaaaa4\t0",
    ]


def test_cut_transfer_keeps_the_previous_list(tmp_path: Path) -> None:
    rows = [("BOA-221", "aaaaaaa1", "done", 1798000000999)]
    previous = 'echo previous >"$HOME/.config/infinitary/work/task-list.tsv"\n'
    result, task_list = _push(tmp_path, rows, previous + 'head -c 20 | sh -c "$1"')
    assert result.returncode != 0
    assert task_list.read_text(encoding="utf-8") == "previous\n"


def test_empty_record_sends_nothing(tmp_path: Path) -> None:
    result, task_list = _push(tmp_path, [])
    assert result.returncode != 0
    assert not task_list.exists()
    assert "the task record is empty" in result.stderr
