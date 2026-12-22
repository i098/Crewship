"""A workflow step that sees a secret never runs a package install, npx or a @latest tool.

Package code that runs beside a secret can read it, so the step holding a deploy or publish
secret runs only a tool that an earlier, secret-free job installed from a lockfile.
The harbor deploy that ran `npx --yes vercel@latest` three times with VERCEL_TOKEN is the
case this guards against.
"""

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = sorted((ROOT / ".github/workflows").glob("*.y*ml"))
# The harbor deploy job before its build and publish split, as it ran up to this change.
SHARED_DEPLOY = """
jobs:
  deploy:
    environment:
      name: crewship.si
    steps:
      - name: Build the page from README.md and CHANGELOG.md
        run: python3 site/build.py
      - name: Deploy
        working-directory: site
        env:
          VERCEL_TOKEN: ${{ secrets.VERCEL_TOKEN }}
          VERCEL_ORG_ID: ${{ vars.VERCEL_ORG_ID }}
          VERCEL_PROJECT_ID: ${{ vars.VERCEL_PROJECT_ID }}
        run: |
          npx --yes vercel@latest pull --yes --environment=production
          npx --yes vercel@latest build --prod
          npx --yes vercel@latest deploy --prebuilt --prod
"""

SECRET = re.compile(r"\$\{\{[^}]*\b(?:secrets\b|github\.token\b)")
FETCHES = {
    "npx": re.compile(r"\b(?:npx|bunx|uvx|pipx\s+run)\b|\b(?:pnpm|yarn)\s+dlx\b"),
    "install": re.compile(
        r"\b(?:npm|pnpm|bun|yarn)\s+(?:install|i|ci|add)\b"
        r"|\b(?:uv\s+)?pip3?\s+install\b|\buv\s+(?:tool\s+install|sync|add)\b"
        r"|\b(?:apt-get|apt|brew|cargo|go|gem)\s+install\b"
    ),
    "@latest": re.compile(r"@latest\b"),
}


def _sees_secret(*scopes):
    return any(SECRET.search(str(value)) for scope in scopes for value in (scope or {}).values())


def findings(workflow):
    """Each (job, step, fault) where a step that sees a secret fetches or installs code."""
    found = []
    for job_id, job in (workflow.get("jobs") or {}).items():
        if job.get("secrets") == "inherit":
            found.append((job_id, "", "inherits every secret"))
        for index, step in enumerate(job.get("steps") or []):
            if not _sees_secret(workflow.get("env"), job.get("env"), step.get("env"), step.get("with")):
                continue
            name = step.get("name") or step.get("uses") or f"step {index + 1}"
            run = step.get("run", "")
            found += [(job_id, name, fault) for fault, pattern in FETCHES.items() if pattern.search(run)]
            if "latest" in {str(value).strip() for value in (step.get("with") or {}).values()}:
                found.append((job_id, name, "@latest"))
    return found


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_secret_steps_run_no_package_install(path):
    assert findings(yaml.safe_load(path.read_text())) == []


def test_the_shared_build_and_deploy_step_fails_the_lint():
    assert findings(yaml.safe_load(SHARED_DEPLOY)) == [
        ("deploy", "Deploy", "npx"),
        ("deploy", "Deploy", "@latest"),
    ]


def test_harbor_publish_holds_the_token_and_builds_nothing():
    workflow = yaml.safe_load((ROOT / ".github/workflows/harbor.yml").read_text())
    build, publish = workflow["jobs"]["build"], workflow["jobs"]["publish"]
    assert "environment" not in build
    assert not _sees_secret(build.get("env"), *(s.get("env") for s in build["steps"]))
    assert publish["needs"] == "build"
    assert publish["environment"]["name"] == "crewship.si"
    assert not any("actions/checkout" in s.get("uses", "") for s in publish["steps"])
    assert [s["name"] for s in publish["steps"] if _sees_secret(s.get("env"), s.get("with"))] == [
        "Deploy the prebuilt output"
    ]
