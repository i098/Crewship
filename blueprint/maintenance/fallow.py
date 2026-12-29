import argparse
import os
import re
import shutil
import subprocess
import sys
from itertools import takewhile

MAX_WORKERS = 4


def reserved_processors(load, hold):
    try:
        reading = subprocess.run(
            [load],
            env={**os.environ, "INFINITARY_LOAD_LISTING": "1", "INFINITARY_SHELL_CAP_MS": "0"},
            capture_output=True,
            text=True,
            timeout=15,
        )
    except subprocess.TimeoutExpired:
        return MAX_WORKERS
    key = re.escape(hold)
    row = re.search(
        rf"(?m)^ +(?:{key},[^,\n]+,|- id: {key}\n +taskId: .+\n +demand:\n +cpu: )(\d+)",
        reading.stdout,
    )
    return max(1, int(row[1])) if row and not reading.returncode else MAX_WORKERS


binary, *args = sys.argv[1:]
parser = argparse.ArgumentParser(prog="fallow", add_help=False, allow_abbrev=False)
parser.add_argument("--threads", type=int, action="append", default=[MAX_WORKERS])
options, args = parser.parse_known_args(args)
if min(options.threads) < 0:
    parser.error("--threads cannot be negative")
load = shutil.which("infinitary-load-axi")
hold = os.environ.get("INFINITARY_LOAD_HOLD")
if load and hold:
    options.threads.append(reserved_processors(load, hold))
threads = str(min(n for n in options.threads if n))
command = [binary, "--threads", threads, *args]
if load and not hold and "audit" in takewhile(lambda arg: arg != "--", args):
    command = [load, "run", "--processors", threads, "--memory-mib", "192", "--", *command]
os.execv(command[0], command)
