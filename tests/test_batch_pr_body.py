import importlib
import itertools
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from test_pr_body import TEMPLATE, VALID_BODY, checker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
batch_pr_body = importlib.import_module("batch_pr_body")

# Pull request #1825 as the app described it, with the section each change now
# carries placed where the app's own renderer puts it.
BATCH = (ROOT / "tests/batch_description.md").read_text()
# Pull request #1838 as the app described it: one change, so its template, then its story.
ALONE = (ROOT / "tests/batch_of_one_description.md").read_text()
# A batch of one whose change story has no projectText: Infinitary writes only the story.
STORY_ONLY = "## Why" + ALONE.partition("\n\n\n## Why")[2]
FIRST = "test(install): stub the package tools in every installer case"
SECOND = "fix(firstmate): refit the patch layer to upstream main 901ede9d"
NO_SECTION = re.compile(r"\*\*Pull request checklist\*\*\n\n.*?(?=</details>)", re.S)
IDEMPOTENT = r"\- \[ \] Idempotent: \`launch\` → \`launch\` = \`changed=0\` on the second run\."
# The same renderer's text for one changed view and one new view.
VIEWS = """### Front page

<table><tr><th>Before</th><th>After</th></tr><tr><td width="50%">

<a href="https://github.com/user-attachments/assets/347457ab-5159-470e-913b-b2023f215541"><img src="https://github.com/user-attachments/assets/347457ab-5159-470e-913b-b2023f215541" alt="old" width="320"></a>

</td><td width="50%">

<a href="https://github.com/user-attachments/assets/347457ab-5159-470e-913b-b2023f215542"><img src="https://github.com/user-attachments/assets/347457ab-5159-470e-913b-b2023f215542" alt="new" width="320"></a>

</td></tr></table>

### New: Docs page

**After**

![docs](https://github.com/user-attachments/assets/347457ab-5159-470e-913b-b2023f215543)

"""
# The text infinitary-apps#1463 adds to a batch, as its own code writes it: each change's
# template in turn, without the lines an earlier change already gave.
OWN_TEMPLATES = """Closes #1817

## Summary

First summary.

## What changed and why

- First change.

## Test evidence

```bash
# the tests this change touches
uv run pytest
```

## Checklist

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`).
- [x] Lint clean (`uv run ruff check`).
- [x] Ansible syntax clean (`--syntax-check`).
- [x] Idempotent: `launch` → `launch` = `changed=0` on the second run.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.

Refs #1525: installed Firstmate homes still need this patch layer deployed and tested live after the merge.

Second summary.

- Second change.

`uv run pytest`: Second passed.

- [ ] Ansible syntax clean (`--syntax-check`). Not applicable: no Ansible files changed.

"""


def with_own_templates(description):
    return description.replace("\n# ", f"\n{OWN_TEMPLATES}# ", 1)


def run_fill_step(description, tmp_path, title=""):
    """Run the workflow's own step, with a stand-in gh that keeps the description it is sent."""
    workflow = yaml.safe_load((ROOT / ".github/workflows/pr-body.yml").read_text())
    step = next(s for s in workflow["jobs"]["pr-body"]["steps"] if s.get("id") == "batch")
    gh = tmp_path / "bin/gh"
    gh.parent.mkdir()
    gh.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$@" > "$RUNNER_TEMP/call"\ncp "${7#body=@}" "$RUNNER_TEMP/sent"\n'
    )
    gh.chmod(0o755)
    return subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        cwd=ROOT,
        env={
            **os.environ,
            "PATH": f"{gh.parent}:{os.environ['PATH']}",
            "RUNNER_TEMP": str(tmp_path),
            "GITHUB_OUTPUT": str(tmp_path / "output"),
            "DESCRIPTION": description,
            "PR_TITLE": title,
            "PULL": "repos/i098/Crewship/pulls/1825",
        },
        text=True,
        capture_output=True,
        timeout=10,
    )


@pytest.mark.parametrize(
    "description", [BATCH, with_own_templates(BATCH)], ids=["stories", "own templates and stories"]
)
def test_a_batch_of_several_changes_gets_a_filled_template(description, tmp_path):
    # Issue #1827: batch #1825 failed the body check on its description alone.
    assert checker.check_body(description, TEMPLATE)
    result = run_fill_step(description, tmp_path)
    assert result.returncode == 0, result.stderr
    call = (tmp_path / "call").read_text().splitlines()
    assert call[:5] == ["api", "--silent", "--method", "PATCH", "repos/i098/Crewship/pulls/1825"]
    sent = (tmp_path / "sent").read_text()
    first, *rest, last = (tmp_path / "output").read_text().splitlines(keepends=True)
    assert first == f"body<<{last}"
    assert "".join(rest) == sent

    assert checker.check_body(sent, TEMPLATE) == []
    assert sent.startswith(
        "Closes #1817\n\nRefs #1525: installed Firstmate homes still need this patch layer "
        "deployed and tested live after the merge.\n"
    )
    for title in (FIRST, SECOND):
        assert f"- {title}\n" in sent
    assert sent.count("13 of the 14 installer cases failed before the first download") == 1
    batch_only = "Not applicable: this is a batch, and each change answers this for itself."
    first_title = FIRST.replace("(", r"\(").replace(")", r"\)")
    second_title = SECOND.replace("(", r"\(").replace(")", r"\)")
    assert sent.split("## Checklist\n\n")[1].splitlines() == [
        f"- [ ] One concern in this PR. {batch_only}",
        "- [ ] The title uses the commit format, for example "
        f"`fix(provisions): check the digest before install`. {batch_only}",
        "- [x] Tests pass (`uv run pytest`).",
        "- [x] Lint clean (`uv run ruff check`).",
        "- [x] Ansible syntax clean (`--syntax-check`). "
        f"Not applicable: no Ansible files changed ({second_title}).",
        "- [ ] Idempotent: `launch` → `launch` = `changed=0` on the second run. "
        f"Not applicable: only a test changed ({first_title}); Not applicable: no provisioning "
        f"task changed, only Firstmate patches and a version pin ({second_title}).",
        "- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), "
        "or the `no changelog` label.",
        "- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.",
    ]


def test_a_single_change_story_without_its_template_gets_a_filled_template(tmp_path):
    # Issue #1885: Infinitary writes a batch of one whose story has no projectText as the story alone.
    assert checker.check_body(STORY_ONLY, TEMPLATE)
    title = "chore(secrets)!: remove the fleet-secrets Worker and its scripts"
    result = run_fill_step(STORY_ONLY, tmp_path, title)
    assert result.returncode == 0, result.stderr
    sent = (tmp_path / "sent").read_text()
    assert checker.check_body(sent, TEMPLATE) == []
    assert checker.check_body(sent, TEMPLATE, ui=True) == []
    assert sent.startswith(
        "Refs #594: the retired service no longer supports single-key reads or writes, "
        "and the public About page still needs a separate correction.\n"
    )
    assert f"### {title}\n" in sent
    assert "#### Why\n" in sent
    test_evidence = sent.split("## Test evidence\n", 1)[1]
    assert "Repository search: All four names appear only in changelog history" in test_evidence
    for item in (line for line in ALONE.splitlines() if line.startswith("- [")):
        assert item in sent


def test_a_batch_of_one_with_its_own_template_is_checked_as_written(tmp_path):
    assert batch_pr_body.fill(ALONE, TEMPLATE) == (ALONE, [])
    result = run_fill_step(ALONE, tmp_path, "chore(secrets)!: remove the fleet-secrets Worker")
    assert result.returncode == 0, result.stderr
    sent = (tmp_path / "sent").read_text()
    assert sent == ALONE
    assert checker.check_body(sent, TEMPLATE, ui=True) == []


def test_a_batch_of_one_with_its_own_template_gets_a_final_newline(tmp_path):
    # Batch #1886: GitHub stores a pull request body without a final newline, which broke the
    # workflow's output block when the body was checked as written.
    assert batch_pr_body.fill(ALONE.rstrip("\n"), TEMPLATE) == (ALONE, [])
    result = run_fill_step(ALONE.rstrip("\n"), tmp_path, "chore(secrets)!: remove the Worker")
    assert result.returncode == 0, result.stderr
    sent = (tmp_path / "sent").read_text()
    first, *rest, last = (tmp_path / "output").read_text().splitlines(keepends=True)
    assert first == f"body<<{last}"
    assert "".join(rest) == sent == ALONE
    assert checker.check_body(sent, TEMPLATE, ui=True) == []


def test_a_single_change_story_without_its_checklist_gets_filled_with_reasons(tmp_path):
    # Issue #1885: an older story can have no checklist section and no issue reference line.
    missing = NO_SECTION.sub("", STORY_ONLY)
    assert "**Pull request checklist**" not in missing
    title = "fix(ci): fill a single-change batch body"
    body, errors = batch_pr_body.fill(missing, TEMPLATE, title, "1885")
    assert errors == []
    assert body.startswith("Refs #1885: fill a single-change batch body\n")
    assert checker.check_body(body, TEMPLATE) == []
    assert 'Not applicable: the change story has no "Pull request checklist" section.' in body
    result = run_fill_step(missing, tmp_path, title)
    assert result.returncode == 0, result.stderr
    sent = (tmp_path / "sent").read_text()
    assert sent.startswith("Refs #1825: fill a single-change batch body\n")
    assert checker.check_body(sent, TEMPLATE) == []


def test_the_fill_step_runs_for_an_infinitary_batch_branch():
    job = yaml.safe_load((ROOT / ".github/workflows/pr-body.yml").read_text())["jobs"]["pr-body"]
    step = next(s for s in job["steps"] if s.get("id") == "batch")
    assert "startsWith(github.event.pull_request.body, 'This pull request carries ')" in step["if"]
    assert "startsWith(github.event.pull_request.head.ref, 'infinitary-batch/')" in step["if"]
    assert '--title="$PR_TITLE"' in step["run"]


@pytest.mark.parametrize(
    ("description", "error"),
    [
        # The text #1825 really had: neither story held the template.
        (NO_SECTION.sub("", BATCH), f'{FIRST}: its story has no "Pull request checklist" section.'),
        (NO_SECTION.sub("", BATCH), f'{SECOND}: its story has no "Pull request checklist" section.'),
        (
            BATCH.replace(IDEMPOTENT + r" Not applicable: only a test changed\.", IDEMPOTENT),
            f"{FIRST}: Check the completed item or add Not applicable: <reason>: Idempotent",
        ),
        # The app moves a story past GitHub's size limit to a comment.
        (BATCH.partition("\n# fix")[0], f"{SECOND}: this description does not hold its story."),
        # A person's own words must never be replaced.
        ("This pull request carries a docs fix.\n", "This description lists no changes."),
    ],
    ids=["first: no section", "second: no section", "no reason", "no story", "not a batch"],
)
def test_a_change_without_its_template_still_fails_by_name(description, error, tmp_path):
    # CONTRIBUTING.md: the body check runs for every pull request, with no exemption.
    result = run_fill_step(description, tmp_path)
    assert result.returncode == 1
    assert error in result.stderr
    assert not (tmp_path / "sent").exists()
    assert not (tmp_path / "output").exists()


def test_pictures_in_a_batch_meet_the_screenshot_check():
    # docs/review-evidence.md: a visible change needs Before and After screenshots.
    new_view = VIEWS[VIEWS.index("### New") :]
    missing = ["Include exactly one ## Review evidence section."]
    for views, expected in ((VIEWS, []), (new_view, []), ("", missing)):
        text = BATCH.replace("## Checked\n", views + "## Checked\n", 1)
        body, errors = batch_pr_body.fill(text, TEMPLATE)
        assert errors == []
        assert checker.check_body(body, TEMPLATE, ui=True) == expected


def picture(number):
    return f"https://github.com/user-attachments/assets/347457ab-5159-470e-913b-{number:012x}"


def paired(url):
    return f'<a href="{url}"><img src="{url}" alt="a page" width="320"></a>'


def cells(*urls):
    row = "".join(f'<td width="50%">\n\n{paired(url)}\n\n</td>' for url in urls)
    return f"<table><tr>{row}</tr></table>"


def side_by_side(before, after):
    return cells(before, after).replace("<tr>", "<tr><th>Before</th><th>After</th></tr><tr>", 1)


# Each kind of view the app's renderer writes, as (text, Before pictures, After pictures) for the
# pictures numbered from n. A recording and a map view show no Before or After screenshot.
VIEW_KINDS = {
    "changed": lambda n: (
        f"### Page {n}\n\n{side_by_side(picture(n), picture(n + 1))}", {n}, {n + 1}
    ),
    "unchanged picture": lambda n: (
        f"### Page {n}\n\n{side_by_side(picture(n), picture(n))}", {n}, {n}
    ),
    "changed beside a recording": lambda n: (
        f"### Page {n}\n\n**Before**\n\n![old page]({picture(n)})\n\n"
        f"**After**\n\n{picture(n + 1)}\n\nthe page in use",
        {n}, set(),
    ),
    "new, side by side": lambda n: (
        f"### New: Page {n}\n\n**After**\n\n{cells(picture(n), picture(n + 1))}", set(), {n, n + 1}
    ),
    "new": lambda n: (f"### New: Page {n}\n\n**After**\n\n![page]({picture(n)})", set(), {n}),
    "new recording": lambda n: (
        f"### New: Page {n}\n\n**After**\n\n{picture(n)}\n\nthe page in use", set(), set()
    ),
    "map": lambda n: (f"### Parts of the site\n\n![map]({picture(n)})", set(), set()),
}


def test_a_batch_passes_on_the_pictures_its_story_shows():
    """Issue #1842: a batch of one shows its pictures only in its story's views, as the app
    uploads them only when it opens the batch.

    Every sequence of up to three views of each kind the app writes, in a batch of one and in the
    first story of a batch of several. Each passes the screenshot check exactly when its views
    show an After picture and no picture is both a Before and an After picture
    (docs/review-evidence.md).
    """
    assert checker.check_body(ALONE, TEMPLATE, ui=True) == []
    head, _, rest = ALONE.partition("\n### ")
    checked = rest[rest.index("\n## Checked\n") :]
    no_screenshots = [
        "Embed distinct GitHub Before and After screenshots in ## Review evidence. "
        "For a new view, replace the Before screenshot with: Before: none, new view"
    ]
    for count in range(4):
        for kinds in itertools.product(VIEW_KINDS, repeat=count):
            texts, before, after = [], set(), set()
            for place, kind in enumerate(kinds):
                text, shown_before, shown_after = VIEW_KINDS[kind](10 * place)
                texts.append(text + "\n")
                before |= shown_before
                after |= shown_after
            views = "\n".join(texts)
            expected = [] if after and before.isdisjoint(after) else no_screenshots
            alone = head + "\n" + views + checked
            assert checker.check_body(alone, TEMPLATE, ui=True) == expected, kinds
            several, errors = batch_pr_body.fill(
                BATCH.replace("## Checked\n", views + "\n## Checked\n", 1), TEMPLATE
            )
            assert errors == []
            missing = ["Include exactly one ## Review evidence section."]
            assert checker.check_body(several, TEMPLATE, ui=True) == (
                expected if after else missing
            ), kinds


def test_section_prints_the_lines_a_story_carries(tmp_path):
    # CONTRIBUTING.md, "Changes that merge in a batch".
    body = tmp_path / "body.md"

    def section(text):
        body.write_text(text)
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts/batch_pr_body.py"), "--section", str(body)],
            text=True, capture_output=True, timeout=10,
        )

    lines = json.loads(section(VALID_BODY).stdout)
    assert lines[0] == "Closes #695"
    assert lines[1:] == re.findall(r"^- \[.+$", VALID_BODY, flags=re.M)
    refused = section(VALID_BODY.replace("- [x] Tests pass", "- [ ] Tests pass"))
    assert refused.returncode == 1
    assert "Check the completed item" in refused.stderr


def test_only_the_fill_step_holds_the_write_token():
    # docs/agents/architecture.md: the CI token is read-only except for this step.
    job = yaml.safe_load((ROOT / ".github/workflows/pr-body.yml").read_text())["jobs"]["pr-body"]
    assert job["permissions"] == {"contents": "read", "pull-requests": "write"}
    assert [s.get("id") for s in job["steps"] if "token" in json.dumps(s)] == ["batch"]


def test_every_combination_of_answers_keeps_the_rule():
    """Every answer two changes can give to each item, and three changes to one shared item,
    each with and without an issue reference.

    A batch ticks an item only when at least one change ticked it and every other change said why
    it does not apply. It shows every reason. One missing answer gives no description at all.
    The changes' own templates before the stories alter none of this.
    """

    def stated(line):
        escaped = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        return re.sub(r"([\\`*_{}\[\]()#+.!|~/-])", r"\\\1", escaped) + "\n\n"

    story = BATCH.split("# test\\(install\\)")[1].partition("\n")[2].partition("\n# fix")[0]
    reference = "Closes \\#1817\n\n"
    assert story.count(reference) == 1
    labels = [item[2] for line in TEMPLATE.splitlines() if (item := checker.CHECKBOX.match(line))]
    assert len(labels) == 8
    answers = ("ticked", "explained", "unexplained", "missing", "twice")
    one_change = list(itertools.product(answers, (True, False)))
    for label in labels:
        given = next(line for line in story.splitlines(True) if stated(label).strip() in line) + "\n"
        per_change = label.startswith(("One concern", "The title"))
        for count in (2, 3) if label.startswith("Idempotent") else (2,):
            for batch in itertools.product(one_change, repeat=count):
                names = "ABC"[:count]
                text = "This pull request carries approved changes as one batch.\n\n"
                text += "".join(f"- fix: {name}\n" for name in names)
                for name, (answer, referenced) in zip(names, batch, strict=True):
                    line = {
                        "ticked": stated(f"- [x] {label}"),
                        "explained": stated(f"- [ ] {label} Not applicable: reason {name}."),
                        "unexplained": stated(f"- [ ] {label}"),
                        "missing": "",
                        "twice": stated(f"- [x] {label}") * 2,
                    }[answer]
                    part = story.replace(given, line)
                    text += f"\n# fix: {name}\n" + (
                        part if referenced else part.replace(reference, "")
                    )
                body, errors = batch_pr_body.fill(text, TEMPLATE)
                assert batch_pr_body.fill(with_own_templates(text), TEMPLATE) == (body, errors)
                incomplete = {
                    f"fix: {name}"
                    for name, (answer, referenced) in zip(names, batch, strict=True)
                    if answer not in ("ticked", "explained") or not referenced
                }
                assert {error[:6] for error in errors} == incomplete, (label, batch)
                assert bool(body) == (not incomplete), (label, batch)
                if incomplete:
                    continue
                assert checker.check_body(body, TEMPLATE) == [], (label, batch)
                [line] = [line for line in body.splitlines() if line[6:].startswith(label)]
                ticked = not per_change and any(answer == "ticked" for answer, _ in batch)
                assert line[:6] == ("- [x] " if ticked else "- [ ] "), (label, batch)
                for name, (answer, _) in zip(names, batch, strict=True):
                    assert (f"reason {name} (fix: {name})" in line) == (answer == "explained")
