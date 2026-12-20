#!/usr/bin/env python3
"""Fill the pull request template for an Infinitary batch.

scripts/batch_pr_body.py < DESCRIPTION        print the batch description with the template filled
scripts/batch_pr_body.py --section BODY_FILE  print the lines one change's story gives for that
"""

import argparse
import json
import os
import re
import sys
from html import unescape
from itertools import dropwhile, takewhile
from pathlib import Path

from check_pr_body import (
    CHECKBOX,
    TEMPLATE,
    check_body,
    check_issue_reference,
    has_content,
    sections,
    view_evidence,
)

BATCH_OPENING = "This pull request carries "
SECTION = "Pull request checklist"
# Each is true of one change at a time, never of a batch.
PER_CHANGE = ("One concern in this PR.", "The title uses the commit format")
ESCAPED = re.compile(r"\\([\\`*_{}\[\]()#+.!|~/-])")


def plain(text):
    # Infinitary escapes HTML first and Markdown second, so this undoes them in reverse.
    return unescape(ESCAPED.sub(r"\1", text))


def stated_lines(story):
    lines = []
    for line in story.partition(f"**{SECTION}**\n\n")[2].split("\n\n"):
        if line.startswith(("**", "</details>")):
            break
        if line.strip():
            lines.append(plain(line.strip()))
    return lines


def checklist(lines):
    return [item for line in lines if (item := CHECKBOX.fullmatch(line))]


def merged_item(label, stated):
    ticked, notes = False, []
    for title, lines in stated:
        item = next(i for i in checklist(lines) if i[2] == label or i[2].startswith(label + " "))
        ticked = ticked or item[1] != " "
        if note := item[2][len(label):].strip().rstrip("."):
            notes.append(f"{note} ({title})")
    if label.startswith(PER_CHANGE):
        ticked = False
        notes.insert(0, "Not applicable: this is a batch, and each change answers this for itself")
    return f"- [{'x' if ticked else ' '}] {label}" + (f" {'; '.join(notes)}." if notes else "")


def review_evidence(stories):
    lines = view_evidence(stories)
    return ["## Review evidence", "\n".join(lines)] if lines else []


def template_body(references, summary, changes, items, pictures=()):
    what, evidence = [], []
    for title, story in changes:
        nested = re.sub(r"^(#+ )", r"##\1", story.strip(), flags=re.M)
        changed, _, checked = nested.partition("#### Checked\n")
        heading = [f"### {title}"] if title else []
        what += [*heading, changed.strip()]
        evidence += [*heading, checked.strip()]
    return "\n\n".join([
        *references,
        "## Summary", summary,
        "## What changed and why", *what,
        "## Test evidence", *evidence,
        *pictures,
        "## Checklist", "\n".join(items),
    ]) + "\n"


def story_summary(story):
    """The opening prose of a change's story, or its first reason, for ## Summary."""
    heading = re.search(r"^## ", story, flags=re.M)
    preamble = story[: heading.start()].strip() if heading else story.strip()
    rest = story[heading.start() :] if heading else ""
    if has_content([(line, "") for line in preamble.splitlines()]):
        return preamble, rest
    for paragraph in re.split(r"\n[ \t]*\n", story):
        text = paragraph.strip()
        if (
            text
            and not text.startswith("#")
            and has_content([(line, "") for line in text.splitlines()])
        ):
            return text, story
    return "", story


def pull_number():
    return os.environ.get("PULL", "").rsplit("/", 1)[-1]


def fallback_reference(title, pull):
    words = plain(title).split(": ", 1)[-1].strip().split()
    reason = (
        " ".join(words)
        if len(words) >= 3
        else "single change batch without a stated issue reference"
    )
    number = pull or "1"
    return f"Refs #{number}: {reason}"


def missing_checklist(template, title):
    template_items = dict(sections(template))["Checklist"]
    labels = [item[2] for item in checklist(line for line, _ in template_items)]
    title_ok = bool(re.match(
        r"^(?:build|chore|ci|docs|feat|fix|perf|refactor|revert|style|test)(?:\([^)]+\))?!?: \S",
        plain(title).strip(),
    ))
    items = []
    for label in labels:
        if label.startswith("One concern"):
            items.append(f"- [x] {label}")
        elif label.startswith("The title uses") and title_ok:
            items.append(f"- [x] {label}")
        elif label.startswith("The title uses"):
            items.append(
                f"- [ ] {label} Not applicable: the pull request title is not in commit format."
            )
        else:
            items.append(
                f'- [ ] {label} Not applicable: the change story has no "{SECTION}" section.'
            )
    return items


def fill_single(story, template, title="", pull=""):
    label = plain(title).strip() or "This change"
    lines = stated_lines(story)
    summary, body = story_summary(story)
    if lines:
        references, items = lines[:1], lines[1:]
    else:
        references = [fallback_reference(title, pull or pull_number())]
        items = missing_checklist(template, title)
    alone = template_body(references, summary, [(title, body)], items)
    errors = [f"{label}: {error}" for error in check_body(alone, template)]
    if errors:
        return "", errors
    return template_body(
        references, summary, [(title, body)], items, review_evidence([story])
    ), []


def fill_batch(description, template):
    intro, *parts = re.split(r"^# (.+)\n", description, flags=re.M)
    # infinitary-apps#1463 puts the changes' own templates, issue reference first, between the list
    # and the stories. A shell comment in one looks like a title.
    intro = "\n".join(takewhile(check_issue_reference, intro.split("\n")))
    listed = re.findall(r"^- (.+)$", intro, flags=re.M)
    stories = zip(parts[::2], parts[1::2], strict=True)
    changes = list(dropwhile(lambda change: plain(change[0]) not in listed, stories))
    given = [plain(title) for title, _ in changes]
    errors = [
        f"{title}: this description does not hold its story."
        for title in listed
        if title not in given
    ]
    if not changes and not errors:
        errors.append("This description lists no changes.")
    stated = [(title, stated_lines(story)) for title, story in changes]
    for change, (title, lines) in zip(changes, stated, strict=True):
        if not lines:
            errors.append(
                f'{plain(title)}: its story has no "{SECTION}" section. '
                "See CONTRIBUTING.md#changes-that-merge-in-a-batch."
            )
            continue
        alone = template_body(lines[:1], title, [change], lines[1:])
        errors += [f"{plain(title)}: {error}" for error in check_body(alone, template)]
    if errors:
        return "", errors
    labels = [item[2] for item in checklist(line for line, _ in dict(sections(template))["Checklist"])]
    return template_body(
        dict.fromkeys(lines[0] for _, lines in stated),
        intro.strip(),
        changes,
        [merged_item(label, stated) for label in labels],
        review_evidence(story for _, story in changes),
    ), []


def fill(description, template, title="", pull=""):
    if description.startswith(BATCH_OPENING):
        return fill_batch(description, template)
    if not check_body(description, template):
        # GitHub stores a pull request body without a final newline; the workflow's output block
        # needs one to end the body value.
        return description if description.endswith("\n") else description + "\n", []
    return fill_single(description, template, title, pull)


def story_section(body, template):
    errors = check_body(body, template)
    if errors:
        return "", errors
    reference = next(line for line in body.splitlines() if line.strip())
    items = checklist(line for line, _ in dict(sections(body))["Checklist"])
    lines = [line.strip() for line in (reference, *(item[0] for item in items))]
    return json.dumps(lines, ensure_ascii=False, indent=2) + "\n", []


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--section", metavar="BODY_FILE",
        help="check one change's filled template and print its story section lines as JSON",
    )
    parser.add_argument(
        "--title", default="",
        help="pull request title, used when filling a single-change story",
    )
    parser.add_argument(
        "--pull", default="",
        help="pull request number, used when a single-change story has no issue reference",
    )
    args = parser.parse_args()
    template = TEMPLATE.read_text()
    if args.section:
        output, errors = story_section(Path(args.section).read_text(), template)
    else:
        output, errors = fill(sys.stdin.read(), template, args.title, args.pull)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
