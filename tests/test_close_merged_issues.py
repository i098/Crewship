import json
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/close_merged_issues.py"
WORKFLOW = ROOT / ".github/workflows/close-merged-issues.yml"
PR_1950_FILES = [
    "pr.d/runner-up-removal-race.md",
    "pr.d/fix-the-crewship-dev-server-reaper-log-label-fc99.md",
    "pr.d/fix-the-stall-nudge-crash-on-a-bad-queue-line-08f1.md",
]


def run_script(repo, args, env=None):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=repo,
        env={**os.environ, **(env or {})},
        capture_output=True,
        text=True,
        timeout=30,
    )


def make_repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        return subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "-b", "main")
    (repo / "README.md").write_text("base\n")
    git("add", "README.md")
    git("commit", "-m", "base")
    return repo, git


def add_pr_1950_files(tmp_path):
    repo, git = make_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    commits = {}
    for path in PR_1950_FILES:
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / path).read_bytes())
        git("add", path)
        git("commit", "-m", f"Add {path}")
        commits[path] = git("rev-parse", "HEAD")
    return repo, base, git("rev-parse", "HEAD"), commits


def add_files(tmp_path, files):
    repo, git = make_repo(tmp_path)
    base = git("rev-parse", "HEAD")
    for path, text in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    git("add", "pr.d")
    git("commit", "-m", "Add answers files")
    return repo, base, git("rev-parse", "HEAD")


class FakeGitHub:
    def __init__(self, issues):
        self.issues = issues
        self.requests = []
        api = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def respond(self, status, payload):
                body = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def handle_request(self):
                length = int(self.headers.get("Content-Length", 0))
                payload = json.loads(self.rfile.read(length)) if length else None
                parts = self.path.split("/")
                number = int(parts[5])
                action = parts[6] if len(parts) > 6 else ""
                api.requests.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "body": payload,
                        "authorization": self.headers.get("Authorization"),
                    }
                )
                if number not in api.issues:
                    self.respond(404, {"message": "Not Found"})
                elif action == "comments":
                    self.respond(201, {"id": len(api.requests)})
                elif self.command == "GET":
                    self.respond(200, {"number": number, **api.issues[number]})
                else:
                    api.issues[number].update(payload)
                    self.respond(200, {"number": number, **api.issues[number]})

            def do_GET(self):
                self.handle_request()

            def do_POST(self):
                self.handle_request()

            def do_PATCH(self):
                self.handle_request()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}"


def test_real_pr_1950_files_dry_run_selects_only_closing_issues(tmp_path):
    repo, base, head, commits = add_pr_1950_files(tmp_path)

    result = run_script(repo, ["--base", base, "--head", head, "--dry-run"])

    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    reaper = commits["pr.d/fix-the-crewship-dev-server-reaper-log-label-fc99.md"]
    stall = commits["pr.d/fix-the-stall-nudge-crash-on-a-bad-queue-line-08f1.md"]
    assert any("#1946" in line and reaper[:8] in line for line in lines)
    assert any("#1947" in line and stall[:8] in line for line in lines)
    assert "#1945" not in result.stdout
    assert len(lines) == 2


def test_it_comments_and_closes_open_issues_once_when_single_pr_already_closed_one(tmp_path):
    repo, base, head, commits = add_pr_1950_files(tmp_path)
    issues = {1946: {"state": "open"}, 1947: {"state": "closed"}, 1945: {"state": "open"}}
    reaper = commits["pr.d/fix-the-crewship-dev-server-reaper-log-label-fc99.md"]

    with FakeGitHub(issues) as github:
        env = {
            "GITHUB_REPOSITORY": "test/repo",
            "GITHUB_API_URL": github.url,
            "GITHUB_TOKEN": "test-token",
            "GITHUB_SERVER_URL": "https://github.com",
        }
        result = run_script(repo, ["--base", base, "--head", head], env)

        assert result.returncode == 0, result.stderr
        assert issues[1946]["state"] == "closed"
        comment = next(r for r in github.requests if r["method"] == "POST")
        assert comment["path"] == "/repos/test/repo/issues/1946/comments"
        assert comment["body"] == {
            "body": f"Fixed by commit [{reaper[:8]}](https://github.com/test/repo/commit/{reaper})."
        }
        close = next(r for r in github.requests if r["method"] == "PATCH")
        assert close["path"] == "/repos/test/repo/issues/1946"
        assert close["body"] == {"state": "closed", "state_reason": "completed"}
        assert not any(r["path"].endswith("/1947/comments") for r in github.requests)
        assert not any(r["path"].endswith("/1945") for r in github.requests)
        assert all(r["authorization"] == "Bearer test-token" for r in github.requests)

        github.requests.clear()
        again = run_script(repo, ["--base", base, "--head", head], env)
        assert again.returncode == 0, again.stderr
        assert [r["method"] for r in github.requests] == ["GET", "GET"]


def test_opening_closing_lines_of_all_keywords_close_and_refs_and_later_lines_do_not(tmp_path):
    repo, base, head = add_files(
        tmp_path,
        {
            "pr.d/a.md": "Fixes #11\n",
            "pr.d/b.md": "Resolves #12\n",
            "pr.d/c.md": "closes #13\n",
            "pr.d/d.md": "Refs #14: a reason with many words\n",
            "pr.d/e.md": "Closes #15\n\nCloses #16\n",
            "pr.d/f.md": "Closes #17 and #18\n",
            "pr.d/g.md": "Closes #15\n",
        },
    )

    result = run_script(repo, ["--base", base, "--head", head, "--dry-run"])

    assert result.returncode == 0, result.stderr
    lines = result.stdout.splitlines()
    found = [re.search(r"#(\d+)", line).group(1) for line in lines]
    assert sorted(found) == ["11", "12", "13", "15"]
    assert found.count("15") == 1


def test_pr_d_text_runs_no_commands(tmp_path):
    marker = tmp_path / "pwned"
    repo, base, head = add_files(
        tmp_path,
        {
            "pr.d/a.md": f"Closes #77\n\n$(touch {marker})\n",
            "pr.d/b.md": f"$(touch {marker})\n\nCloses #78\n",
            "pr.d/c.md": f"Closes #79; touch {marker}\n",
        },
    )

    result = run_script(repo, ["--base", base, "--head", head, "--dry-run"])

    assert result.returncode == 0, result.stderr
    assert not marker.exists()
    assert "#77" in result.stdout
    assert "#78" not in result.stdout
    assert "#79" not in result.stdout


def test_pull_request_entries_are_not_closed(tmp_path):
    repo, base, head = add_files(tmp_path, {"pr.d/a.md": "Closes #80\n"})
    issues = {80: {"state": "open", "pull_request": {"url": "https://example.test/80"}}}

    with FakeGitHub(issues) as github:
        result = run_script(
            repo,
            ["--base", base, "--head", head],
            {
                "GITHUB_REPOSITORY": "test/repo",
                "GITHUB_API_URL": github.url,
                "GITHUB_TOKEN": "test-token",
            },
        )

    assert result.returncode == 0, result.stderr
    assert [r["method"] for r in github.requests] == ["GET"]
    assert issues[80]["state"] == "open"


def test_workflow_only_runs_on_main_pushes_with_issue_write_permission():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    events = workflow.get("on", workflow.get(True))
    assert events == {"push": {"branches": ["main"]}}
    assert workflow["permissions"] == {"contents": "read", "issues": "write"}
    job = workflow["jobs"]["close"]
    assert job["if"] == (
        "github.repository == 'i098/Crewship'"
        " && github.event_name == 'push'"
        " && github.ref == 'refs/heads/main'"
    )
    checkout = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/"))
    assert re.fullmatch(r"actions/checkout@[0-9a-f]{40}", checkout["uses"])
    assert checkout["with"]["persist-credentials"] is False
    assert checkout["with"]["fetch-depth"] == 0
    step = next(step for step in job["steps"] if "scripts/close_merged_issues.py" in step.get("run", ""))
    assert step["env"]["GITHUB_TOKEN"] == "${{ github.token }}"
    assert step["env"]["BEFORE"] == "${{ github.event.before }}"
    assert step["env"]["AFTER"] == "${{ github.event.after }}"
