#!/usr/bin/env python3
"""Fill the pull request template for a batch of several changes.

scripts/batch_pr_body.py < DESCRIPTION         print the batch description with the template filled
scripts/batch_pr_body.py --section BODY_FILE   print the lines one change's story gives for that
"""

import argparse
import json
import re
import sys
from html import unescape
from itertools import dropwhile, takewhile
from pathlib import Path

from check_pr_body import CHECKBOX, TEMPLATE, check_body, check_issue_reference, sections

SECTION = "Pull request checklist"
# Each is true of one change at a time, never of a batch.
PER_CHANGE = ("One concern in this PR.", "The title uses the commit format")
ESCAPED = re.compile(r"\\([\\`*_{}\[\]()#+.!|~/-])")
VIEW_AFTER = re.compile(r'</td><td width="50%">|\*\*After\*\*')
PICTURE = re.compile(
    r'(?:src="|\]\()(https://github\.com/user-attachments/assets/[0-9a-fA-F-]{36})[")]'
)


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
    before, after = [], []
    for story in stories:
        for view in story.split("\n### "):
            halves = VIEW_AFTER.split(view, maxsplit=1)
            if len(halves) == 2:
                before += PICTURE.findall(halves[0])
                after += PICTURE.findall(halves[1])
    if not after:
        return []
    shown = [f"![Before]({url})" for url in before] or ["Before: none, new view"]
    return ["## Review evidence", "\n".join(shown + [f"![After]({url})" for url in after])]


def template_body(references, summary, changes, items, pictures=()):
    what, evidence = [], []
    for title, story in changes:
        nested = re.sub(r"^(#+ )", r"##\1", story.strip(), flags=re.M)
        changed, _, checked = nested.partition("#### Checked\n")
        what += [f"### {title}", changed.strip()]
        evidence += [f"### {title}", checked.strip()]
    return "\n\n".join([
        *references,
        "## Summary", summary,
        "## What changed and why", *what,
        "## Test evidence", *evidence,
        *pictures,
        "## Checklist", "\n".join(items),
    ]) + "\n"


def fill(description, template):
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
    args = parser.parse_args()
    template = TEMPLATE.read_text()
    if args.section:
        output, errors = story_section(Path(args.section).read_text(), template)
    else:
        output, errors = fill(sys.stdin.read(), template)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
