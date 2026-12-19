import json
import os
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/firstmate-patch-drift.yml"
TITLE = "Firstmate patch layer no longer fits upstream main"
RUN_URL = "https://github.com/i098/Crewship/actions/runs/50291516885"

GH_STUB = """\
#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
log = Path(os.environ["GH_LOG"])
record = {"args": args}
if "body=@" in " ".join(args):
    for arg in args:
        if arg.startswith("body=@"):
            record["body"] = Path(arg[len("body=@"):]).read_text()
if "state=closed" in args:
    record["closed"] = True
with log.open("a") as f:
    f.write(json.dumps(record) + "\\n")
if "api" in args and any(arg.startswith("repos/i098/Crewship/issues?state=open") for arg in args):
    for number in os.environ.get("GH_OPEN_ISSUES", "").split():
        print(number)
"""


def step(workflow, name):
    return next(s for s in workflow["jobs"]["check"]["steps"] if s.get("name") == name)


def run_step(tmp_path, script, open_issues):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(GH_STUB)
    gh.chmod(0o755)
    log = tmp_path / "gh.log"
    log.unlink(missing_ok=True)
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
        env={
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "GH_LOG": str(log),
            "GH_OPEN_ISSUES": " ".join(str(n) for n in open_issues),
            "RUNNER_TEMP": str(tmp_path / "runner-temp"),
            "GITHUB_SERVER_URL": "https://github.com",
            "GITHUB_REPOSITORY": "i098/Crewship",
            "GITHUB_RUN_ID": "50291516885",
        },
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return calls


def test_passing_drift_run_closes_the_open_issue_with_a_link_to_the_run(tmp_path):
    workflow = yaml.safe_load(WORKFLOW.read_text())
    close = step(workflow, "Close the drift issue when the layer fits")
    assert close["if"] == "steps.check.outcome == 'success'"
    (tmp_path / "runner-temp").mkdir()
    calls = run_step(tmp_path, close["run"], [1525])
    comments = [c for c in calls if c["args"][:3] == ["api", "-X", "POST"]]
    closes = [c for c in calls if c["args"][:3] == ["api", "-X", "PATCH"]]
    assert len(comments) == 1
    assert comments[0]["args"][3] == "repos/i098/Crewship/issues/1525/comments"
    assert RUN_URL in comments[0]["body"]
    assert len(closes) == 1
    assert closes[0]["args"][3] == "repos/i098/Crewship/issues/1525"
    assert closes[0]["closed"] is True


def test_passing_drift_run_leaves_no_comment_when_no_issue_is_open(tmp_path):
    workflow = yaml.safe_load(WORKFLOW.read_text())
    close = step(workflow, "Close the drift issue when the layer fits")
    (tmp_path / "runner-temp").mkdir()
    calls = run_step(tmp_path, close["run"], [])
    writes = [c for c in calls if "-X" in c["args"]]
    assert writes == []
