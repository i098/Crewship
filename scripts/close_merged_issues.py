#!/usr/bin/env python3
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

ANSWERS = ":(top,glob)pr.d/**/*.md"
OPENING = re.compile(r" {0,3}(?:Closes|Fixes|Resolves)[ \t]+#([1-9][0-9]*)[ \t]*", re.I)


def git(*args):
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True
    ).stdout


def added_files(base, head):
    names = git(
        "diff", "--name-only", "-z", "--no-renames", "--diff-filter=A",
        base, head, "--", ANSWERS,
    )
    return [name for name in names.split("\0") if name]


def fixing_commit(base, head, path):
    commits = git(
        "log", "--no-merges", "--diff-filter=A", "--format=%H",
        f"{base}..{head}", "--", path,
    ).split()
    return commits[0] if commits else head


def issue_for(text):
    first = next((line for line in text.splitlines() if line.strip()), "")
    match = OPENING.fullmatch(first)
    return int(match.group(1)) if match else None


def merged_issues(base, head):
    found = {}
    for path in added_files(base, head):
        number = issue_for(git("show", f"{head}:{path}"))
        if number is not None and number not in found:
            found[number] = (fixing_commit(base, head, path), path)
    return found


class GitHub:
    def __init__(self, api_url, repo, token):
        self.api_url = api_url.rstrip("/")
        self.repo = repo
        self.token = token

    def request(self, method, path, payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        headers = {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {self.token}",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            f"{self.api_url}/repos/{self.repo}{path}",
            data=data,
            headers=headers,
            method=method,
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read()
        return json.loads(body) if body else {}


def close_issue(github, number, commit, short, server_url):
    issue = github.request("GET", f"/issues/{number}")
    if "pull_request" in issue:
        print(f"skip #{number}: is a pull request")
        return
    if issue.get("state") != "open":
        print(f"skip #{number}: already {issue.get('state')}")
        return
    comment = f"Fixed by commit [{short}]({server_url}/{github.repo}/commit/{commit})."
    github.request("POST", f"/issues/{number}/comments", {"body": comment})
    github.request(
        "PATCH", f"/issues/{number}", {"state": "closed", "state_reason": "completed"}
    )
    print(f"closed #{number} with commit {short}")


def main():
    parser = argparse.ArgumentParser(
        description="Close issues named by pr.d files added by a merge to main."
    )
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    issues = merged_issues(args.base, args.head)
    if args.dry_run:
        for number, (commit, path) in issues.items():
            print(f"would close #{number} with commit {commit[:8]} ({path})")
        return 0
    if not issues:
        return 0
    github = GitHub(
        os.environ.get("GITHUB_API_URL", "https://api.github.com"),
        os.environ["GITHUB_REPOSITORY"],
        os.environ["GITHUB_TOKEN"],
    )
    server_url = os.environ.get("GITHUB_SERVER_URL", "https://github.com").rstrip("/")
    failures = 0
    for number, (commit, _path) in issues.items():
        try:
            close_issue(github, number, commit, commit[:8], server_url)
        except (urllib.error.URLError, OSError) as error:
            failures += 1
            print(f"failed #{number}: {error}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
