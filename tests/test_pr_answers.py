import itertools
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import pytest
import yaml
from test_pr_body import TEMPLATE, VALID_BODY, checker

ROOT = Path(__file__).resolve().parents[1]

# Pull request #1825 as the app described it: a batch of two changes, written by the app, with no
# filled template of its own.
BATCH = (ROOT / "tests/batch_description.md").read_text()
# Pull request #1838 as the app described it: one change, so its template, then its story.
ALONE = (ROOT / "tests/batch_of_one_description.md").read_text()
FIRST = "test(install): stub the package tools in every installer case"
SECOND = "fix(firstmate): refit the patch layer to upstream main 901ede9d"
# The answers each change of #1825 gave in its story, as each commit now carries them.
CHECKLIST = """- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`).
{lint}
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
"""
FIRST_ANSWERS = "Closes #1817\n\n" + CHECKLIST.format(
    lint="- [x] Lint clean (`uv run ruff check`)."
)
SECOND_ANSWERS = (
    "Refs #1525: installed Firstmate homes still need this patch layer deployed and tested live "
    "after the merge.\n\n"
    + CHECKLIST.format(
        lint="- [ ] Lint clean (`uv run ruff check`). "
        "Not applicable: only Firstmate patches and a version pin changed.",
    )
)
# The same renderer's text for one changed view, as a story shows it.
VIEW = """### Front page

<table><tr><th>Before</th><th>After</th></tr><tr><td width="50%">

<a href="https://github.com/user-attachments/assets/347457ab-5159-470e-913b-b2023f215541"><img src="https://github.com/user-attachments/assets/347457ab-5159-470e-913b-b2023f215541" alt="old" width="320"></a>

</td><td width="50%">

<a href="https://github.com/user-attachments/assets/347457ab-5159-470e-913b-b2023f215542"><img src="https://github.com/user-attachments/assets/347457ab-5159-470e-913b-b2023f215542" alt="new" width="320"></a>

</td></tr></table>

"""


def check_step():
    workflow = yaml.safe_load((ROOT / ".github/workflows/pr-body.yml").read_text())
    return next(
        step for step in workflow["jobs"]["pr-body"]["steps"] if "PR_BODY" in step.get("env", {})
    )


def branch(tmp_path, *changes):
    """A repository whose base..HEAD holds one commit per change: (subject, {path: text})."""
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
            check=True, capture_output=True,
        )

    git("init", "-b", "main")
    rule = repo / "scripts/check_pr_body.py"
    rule.parent.mkdir()
    rule.write_text((ROOT / "scripts/check_pr_body.py").read_text())
    git("add", "scripts")
    git("commit", "-m", "Base")
    git("tag", "base")
    for subject, files in changes:
        for path, text in files.items():
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text(text)
            git("add", path)
        git("commit", "--allow-empty", "-m", subject)
    return repo


def run_check(repo, body, *, batch=True, api="http://127.0.0.1:9"):
    """Run the workflow's own check step on base..HEAD of repo, as on an Infinitary batch branch."""
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", check_step()["run"]],
        cwd=ROOT,
        env={
            **os.environ,
            "GIT_DIR": str(repo / ".git"),
            "GIT_WORK_TREE": str(repo),
            "GITHUB_API_URL": api,
            "PR_BODY": body,
            "PR_TITLE": "merge 2 approved changes",
            "PR_BASE": "base",
            "PR_HEAD": "HEAD",
            "EACH_COMMIT": "--each-commit" if batch else "",
        },
        text=True, capture_output=True, timeout=10,
    )


def test_the_check_step_marks_only_an_infinitary_batch_branch():
    # CONTRIBUTING.md, "Changes that merge in a batch": only a batch's description is the app's.
    step = check_step()
    assert step["env"]["EACH_COMMIT"] == (
        "${{ startsWith(github.event.pull_request.head.ref, 'infinitary-batch/') "
        "&& '--each-commit' || '' }}"
    )
    assert step["run"].endswith(" $EACH_COMMIT")


def test_the_body_job_writes_nothing_to_the_pull_request():
    # docs/agents/architecture.md: with no fill step, the job's token is read-only.
    workflow = yaml.safe_load((ROOT / ".github/workflows/pr-body.yml").read_text())
    job = workflow["jobs"]["pr-body"]
    assert workflow["permissions"] == {"contents": "read"}
    assert "permissions" not in job
    assert not any("GH_TOKEN" in step.get("env", {}) for step in job["steps"])


def test_a_batch_passes_on_the_answers_its_commits_carry(tmp_path):
    # Issue #1827: batch #1825 failed the body check on its description alone.
    assert checker.check_body(BATCH, TEMPLATE)
    repo = branch(
        tmp_path,
        (FIRST, {"pr.d/stub-installer-package-tools.md": FIRST_ANSWERS}),
        (SECOND, {"pr.d/refit-firstmate-patches.md": SECOND_ANSWERS}),
    )
    result = run_check(repo, BATCH)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("second", "error"),
    [
        ({"tests/test_x.py": "x\n"}, f"{SECOND}: this commit adds no pr.d/**/*.md answers file."),
        (
            {"pr.d/refit-firstmate-patches.md": SECOND_ANSWERS.replace(
                " Not applicable: only Firstmate patches and a version pin changed.", ""
            )},
            "pr.d/refit-firstmate-patches.md: Check the completed item or add Not applicable: "
            "<reason>: Lint clean (`uv run ruff check`).",
        ),
        (
            {"pr.d/refit-firstmate-patches.md": SECOND_ANSWERS.partition("\n\n")[2]},
            "pr.d/refit-firstmate-patches.md: Start the body with Closes #N",
        ),
        (
            {"pr.d/refit-firstmate-patches.md": SECOND_ANSWERS.replace(
                "- [x] Tests pass (`uv run pytest`).\n", ""
            )},
            "pr.d/refit-firstmate-patches.md: Keep exactly one checklist item: Tests pass",
        ),
    ],
    ids=["no answers file", "no reason", "no issue reference", "item missing"],
)
def test_a_change_without_complete_answers_fails_by_name(second, error, tmp_path):
    # CONTRIBUTING.md: the body check runs for every pull request, with no exemption.
    repo = branch(
        tmp_path,
        (FIRST, {"pr.d/stub-installer-package-tools.md": FIRST_ANSWERS}),
        (SECOND, second),
    )
    result = run_check(repo, BATCH)
    assert result.returncode == 1
    assert error in result.stderr.splitlines()[0]
    assert len(result.stderr.splitlines()) == 1, result.stderr


def test_answers_files_do_not_replace_a_hand_written_body(tmp_path):
    # Only a batch's description is the app's; a person's pull request keeps its filled template.
    repo = branch(tmp_path, (FIRST, {"pr.d/stub-installer-package-tools.md": FIRST_ANSWERS}))
    result = run_check(repo, BATCH, batch=False)
    assert result.returncode == 1
    assert "Start the body with Closes #N" in result.stderr


def test_a_batch_of_one_with_its_own_template_is_checked_as_written(tmp_path):
    # Batch #1838 carried its change's filled template, so it needs no answers file.
    repo = branch(tmp_path, ("chore(secrets)!: remove the fleet-secrets Worker", {"x.py": "x\n"}))
    result = run_check(repo, ALONE)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(("views", "passes"), [(VIEW, True), ("", False)], ids=["views", "none"])
def test_a_batch_reads_its_screenshots_from_the_story_views(views, passes, tmp_path):
    # Issue #1842 and docs/review-evidence.md: a site change needs Before and After pictures, which
    # Infinitary uploads only into the stories' views when it opens the batch.
    repo = branch(
        tmp_path,
        (FIRST, {"pr.d/stub-installer-package-tools.md": FIRST_ANSWERS}),
        (SECOND, {
            "pr.d/refit-firstmate-patches.md": SECOND_ANSWERS,
            "site/public/harbor.css": "body { color: red; }\n",
        }),
    )
    body = BATCH.replace("## Checked\n", views + "## Checked\n", 1)
    result = run_check(repo, body)
    assert result.returncode == (0 if passes else 1), result.stderr
    if not passes:
        assert "Include exactly one ## Review evidence section." in result.stderr


def test_every_answer_to_every_item_keeps_the_rule():
    """Bounded check, CONTRIBUTING.md "Pull requests": an answers file passes exactly when it opens
    with an issue reference and holds each template item once, ticked or with a Not applicable
    reason. Every item, each of five answers, with and without the reference."""
    labels = [item[2] for line in TEMPLATE.splitlines() if (item := checker.CHECKBOX.match(line))]
    assert len(labels) == 6
    for label, answer, referenced in itertools.product(
        labels, ("ticked", "explained", "unexplained", "missing", "twice"), (True, False)
    ):
        given = next(line for line in FIRST_ANSWERS.splitlines(True) if label in line)
        line = {
            "ticked": f"- [x] {label}\n",
            "explained": f"- [ ] {label} Not applicable: no such part changed.\n",
            "unexplained": f"- [ ] {label}\n",
            "missing": "",
            "twice": f"- [x] {label}\n" * 2,
        }[answer]
        text = FIRST_ANSWERS.replace(given, line)
        if not referenced:
            text = text.partition("\n\n")[2]
        errors = checker.answers_file_errors(text, TEMPLATE)
        passes = referenced and answer in ("ticked", "explained")
        assert (errors == []) == passes, (label, answer, referenced, errors)


def test_every_mix_of_answered_commits_keeps_the_rule(tmp_path):
    """Bounded check: a batch of up to three changes passes exactly when every commit adds an
    answers file, and names each commit that does not."""
    for count in (1, 2, 3):
        for answered in itertools.product((True, False), repeat=count):
            subjects = [f"fix: change {n}" for n in range(count)]
            changes = [
                (subject, {f"pr.d/change-{n}.md": FIRST_ANSWERS} if has else {f"c{n}.py": "x\n"})
                for n, (subject, has) in enumerate(zip(subjects, answered, strict=True))
            ]
            case = tmp_path / f"{count}-{''.join('ab'[has] for has in answered)}"
            case.mkdir()
            repo = branch(case, *changes)
            with mock.patch.dict(os.environ, {"GIT_DIR": str(repo / ".git")}):
                errors = checker.answers_errors("base", "HEAD", TEMPLATE, each_commit=True)
            missing = {s for s, has in zip(subjects, answered, strict=True) if not has}
            assert {e.partition(": this commit")[0] for e in errors} == missing, (answered, errors)


def test_a_batch_whose_base_lacks_the_rule_passes_without_answers_files(tmp_path):
    # The batch that brings in the rule also carries changes queued before it; their commits have
    # no answers file and rewritten author dates, so only the base can say whether the rule binds.
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args):
        subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
            check=True, capture_output=True,
        )

    git("init", "-b", "main")
    git("commit", "--allow-empty", "-m", "Base")
    git("tag", "base")
    git("commit", "--allow-empty", "-m", FIRST)
    rule = repo / "scripts/check_pr_body.py"
    rule.parent.mkdir()
    rule.write_text((ROOT / "scripts/check_pr_body.py").read_text())
    git("add", "scripts")
    git("commit", "-m", "fix(ci): read answers files")
    git("commit", "--allow-empty", "-m", SECOND)
    with mock.patch.dict(os.environ, {"GIT_DIR": str(repo / ".git")}):
        assert checker.answers_errors("base", "HEAD", TEMPLATE, each_commit=True) == []
        git("tag", "-f", "base")
        git("commit", "--allow-empty", "-m", SECOND)
        errors = checker.answers_errors("base", "HEAD", TEMPLATE, each_commit=True)
    assert errors == [f"{SECOND}: this commit adds no pr.d/**/*.md answers file."]


OUTSIDE = "fix(omp): cap the memory view added after a compaction"
UNANSWERED = "this commit adds no pr.d/**/*.md answers file."
PICTURES = """
## Review evidence

![Before](https://github.com/user-attachments/assets/347457ab-5159-470e-913b-b2023f215541)
![After](https://github.com/user-attachments/assets/347457ab-5159-470e-913b-b2023f215542)
"""


@pytest.fixture
def pull_requests():
    pulls = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            pull = pulls.get(self.path)
            self.send_response(200 if pull else 404)
            self.end_headers()
            self.wfile.write(json.dumps(pull or {}).encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    pulls["url"] = f"http://127.0.0.1:{server.server_port}"
    yield pulls
    server.shutdown()
    server.server_close()


def merge_outside(repo, *, marked=True, files=None):
    def git(*args):
        return subprocess.run(
            ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    git("checkout", "-b", "outside", "base")
    for path, text in (files or {"omp.ts": "x\n"}).items():
        (repo / path).parent.mkdir(parents=True, exist_ok=True)
        (repo / path).write_text(text)
        git("add", path)
    git("commit", "-m", OUTSIDE)
    git("commit", "--allow-empty", "-m", "test(omp): cover the cap")
    head = git("rev-parse", "HEAD")
    git("checkout", "main")
    trailer = "\n\nInfinitary-Outside-Pull-Request: someone/Crewship#2006" if marked else ""
    git("merge", "--no-ff", "-m", OUTSIDE + trailer, "outside")
    return head


def serve(pull_requests, head, body):
    pull_requests["/repos/i098/Crewship/pulls/2006"] = {"head": {"sha": head}, "body": body}


@pytest.fixture(autouse=True)
def crewship_repository(monkeypatch):
    monkeypatch.setenv("GITHUB_REPOSITORY", "i098/Crewship")


@pytest.mark.parametrize("own_answered", [True, False], ids=["own answered", "own unanswered"])
@pytest.mark.parametrize(
    "outside", ["filled", "blank", "unticked", "moved", "unreadable", "unmarked"]
)
def test_an_outside_pull_request_answers_only_in_its_own_filled_body(
    outside, own_answered, pull_requests, tmp_path
):
    files = {"pr.d/own.md": FIRST_ANSWERS} if own_answered else {"own.py": "x\n"}
    repo = branch(tmp_path, (FIRST, files))
    head = merge_outside(repo, marked=outside != "unmarked")
    tests_item = "- [x] Tests pass (`uv run pytest`)."
    body = {"blank": None, "unticked": VALID_BODY.replace(tests_item, tests_item.replace("x", " ", 1))}
    if outside != "unreadable":
        serve(pull_requests, "0" * 40 if outside == "moved" else head, body.get(outside, VALID_BODY))
    result = run_check(repo, BATCH, api=pull_requests["url"])
    expected = {
        "filled": [],
        "blank": ["#2006: Start the body with Closes #N"],
        "unticked": ["#2006: Check the completed item or add Not applicable: <reason>: Tests pass"],
        "moved": ["#2006: the batch does not merge this pull request's current head."],
        "unreadable": ["#2006: cannot read the pull request: HTTP Error 404"],
        "unmarked": [f"{OUTSIDE}: {UNANSWERED}", f"test(omp): cover the cap: {UNANSWERED}"],
    }[outside] + ([] if own_answered else [f"{FIRST}: {UNANSWERED}"])
    assert result.returncode == (1 if expected else 0), result.stderr
    for error in expected:
        assert error in result.stderr
    assert (f"{FIRST}: {UNANSWERED}" in result.stderr) != own_answered
    assert (f"{OUTSIDE}: {UNANSWERED}" in result.stderr) == (outside == "unmarked")


@pytest.mark.parametrize("own_ui", [False, True], ids=["outside screen", "both screens"])
@pytest.mark.parametrize("pictured", [True, False], ids=["pictures", "no pictures"])
def test_an_outside_screen_change_shows_its_pictures_in_its_own_body(
    pictured, own_ui, pull_requests, tmp_path
):
    own = {"pr.d/own.md": FIRST_ANSWERS}
    if own_ui:
        own["site/public/own.css"] = "body { color: red; }\n"
    repo = branch(tmp_path, (FIRST, own))
    head = merge_outside(repo, files={"site/public/outside.css": "body { color: blue; }\n"})
    serve(pull_requests, head, VALID_BODY + (PICTURES if pictured else ""))
    result = run_check(repo, BATCH, api=pull_requests["url"])
    missing = "Include exactly one ## Review evidence section."
    errors = result.stderr.splitlines()
    assert (missing in errors) == own_ui, result.stderr
    assert (f"#2006: {missing}" in errors) != pictured, result.stderr
    assert result.returncode == (0 if pictured and not own_ui else 1)
