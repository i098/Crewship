#!/usr/bin/env python3
import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request
from html import unescape
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / ".github/PULL_REQUEST_TEMPLATE.md"
ANSWERS = "pr.d/**/*.md"
OUTSIDE_TRAILER = "Infinitary-Outside-Pull-Request"
CLOSING_KEYWORD = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b:?[ \t]+(?:[\w.-]+/[\w.-]+)?#[0-9]+", re.I
)
CLOSING_ERROR = (
    "Remove the closing keyword: a merge never closes an issue. "
    "Use Refs #N; close the issue only after the change is deployed and tested."
)
COMMIT_REMEDY = (
    "Reword the commit with amend or rebase on the PR branch. "
    "Write the closing keyword without an issue number when you quote it."
)
HEADING = re.compile(r"^##[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
CHECKBOX = re.compile(r"^ {0,3}[-*] \[([ xX])\] (.+)$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
LITERAL_HTML = re.compile(r"^ {0,3}<(pre|script|style|textarea)(?=[ \t>]|$)", re.I)
RAW_HTML = re.compile(r"^ {0,3}<(?:[!?/]|[A-Za-z][A-Za-z0-9-]*(?=[ \t]|/?>|$))")
CODE_SPAN = r"(?<!`)(`+)(?!`)(.*?)\1(?!`)"
COMMENT_TOKEN = re.compile(CODE_SPAN + r"|<!--")
HTML_COMMENT = re.compile(r"<!--")
MARKUP = re.compile(CODE_SPAN + r"|</?[A-Za-z][\w-]*(?:\s+[^<>]*)?\s*/?>")
LINK_DEFINITION = re.compile(
    r"^ {0,3}\[(?:\\.|[^\[\]\\\n])+\]:[ \t]*(?:\n[ \t]*)?"
    r"(?:<[^<>\n]*>|[^\s<>]+)"
    r"""(?:[ \t]*(?:\n[ \t]*)?(?:"[^"]*"|'[^']*'|\([^)]*\)))?[ \t]*(?=\n|$)""",
    re.M,
)
UI_GLOBS = (
    "site/public/**/*.html",
    "site/public/**/*.css",
    "site/public/**/*.js",
    "site/build.py",
    "tools/*-tui/**/*.ts",
    "tools/fleet-health/**/*.ts",
    "tools/tui-theme/**/*.ts",
)
UI_EXCLUDES = ("site/public/google2a77445d3f9ccb0e.html", "tools/**/*.test.ts")
SCREENSHOT = re.compile(
    r" {0,3}!\[(Before|After)\]\(https://github\.com/user-attachments/assets/"
    r"([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})\)[ \t]*"
)
NEW_VIEW = re.compile(r" {0,3}Before: none, new view[ \t]*")
# An Infinitary story shows each view under a ### heading, its Before pictures first.
VIEW_AFTER = re.compile(r'</td><td width="50%">|\*\*After\*\*')
PICTURE = re.compile(
    r'(?:src="|\]\()(https://github\.com/user-attachments/assets/[0-9a-fA-F-]{36})[")]'
)


def strip_comments(line, comment, *, token_pattern=COMMENT_TOKEN):
    output = []
    while line:
        if comment:
            _, closed, line = line.partition("-->")
            if not closed:
                break
            comment = False
            continue
        token = token_pattern.search(line)
        if not token:
            output.append(line)
            break
        output.append(line[:token.start()])
        if token[0] != "<!--":
            output.append(token[0])
        else:
            comment = True
        line = line[token.end():]
    return "".join(output), comment


def literal_html_lines(tag, line, lines):
    end = re.compile(rf"</{tag}>", re.I)
    comment = False
    strip_pre_comments = tag.lower() == "pre"
    while line is not None:
        if strip_pre_comments:
            line, comment = strip_comments(line, comment, token_pattern=HTML_COMMENT)
        yield line, "html"
        if end.search(line):
            return comment
        line = next(lines, None)
    return comment


def fenced_lines(fence, lines):
    end = re.compile(rf"^ {{0,3}}{fence[0]}{{{len(fence)},}}\s*$")
    for line in lines:
        if end.fullmatch(line):
            break
        yield line, "code"


def body_lines(markdown):
    lines = iter(markdown.splitlines())
    comment = False
    for raw in lines:
        if not comment and (opening := LITERAL_HTML.match(raw)):
            comment = yield from literal_html_lines(opening[1], raw, lines)
            continue
        raw_html = comment or RAW_HTML.match(raw)
        line, comment = strip_comments(raw, comment)
        if raw_html:
            yield line, "html"
        elif marker := FENCE.match(line):
            yield from fenced_lines(marker[1], lines)
        else:
            yield line, ""


def sections(markdown):
    result = [("", [])]
    for line, in_code in body_lines(markdown):
        heading = HEADING.fullmatch(line) if not in_code else None
        if heading:
            result.append((heading[1], []))
        else:
            result[-1][1].append((line, in_code))
    return result


def has_content(lines):
    if any(kind == "code" and re.search(r"\w", line) for line, kind in lines):
        return True
    text = LINK_DEFINITION.sub(
        "", "\n".join(line if kind != "code" else "" for line, kind in lines)
    )
    if any(
        line.startswith(("    ", "\t")) and re.search(r"\w", line) for line in text.splitlines()
    ):
        return True
    if any(match[1] and re.search(r"\w", match[2]) for match in MARKUP.finditer(text)):
        return True
    return bool(re.search(r"\w", unescape(MARKUP.sub("", text))))


def view_evidence(stories):
    """The Review evidence lines for the pictures in the views of Infinitary stories."""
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
    return shown + [f"![After]({url})" for url in after]


def shows_screenshots(lines):
    images = {"Before": set(), "After": set()}
    new_view = False
    for line in lines:
        if image := SCREENSHOT.fullmatch(line):
            images[image[1]].add(image[2].lower())
        elif NEW_VIEW.fullmatch(line):
            new_view = True
    before, after = images["Before"], images["After"]
    return bool(after) and (new_view != bool(before)) and before.isdisjoint(after)


def check_screenshots(actual):
    matches = [lines for name, lines in actual if name == "Review evidence"]
    if len(matches) > 1:
        return ["Include exactly one ## Review evidence section."]
    evidence = [line for line, kind in matches[0] if not kind] if matches else []
    # Infinitary uploads a batch's pictures only when it opens the batch, so only each change's
    # story views hold them, often in HTML. A batch of several holds one such section per change.
    story = "\n".join(
        line
        for name, lines in actual
        if name == "Before and after"
        for line, kind in lines
        if kind != "code"
    )
    if shows_screenshots(evidence) or shows_screenshots(view_evidence([story])):
        return []
    if not matches:
        return ["Include exactly one ## Review evidence section."]
    return [
        "Embed distinct GitHub Before and After screenshots in ## Review evidence. "
        "For a new view, replace the Before screenshot with: Before: none, new view"
    ]


def git(*args):
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True
    ).stdout


def changes_ui(base, *, head="HEAD"):
    paths = git(
        "diff",
        "--name-only",
        "--no-renames",
        "--no-relative",
        f"{base}...{head}",
        "--",
        *(f":(top,icase,glob){pattern}" for pattern in UI_GLOBS),
        *(f":(top,exclude,icase,glob){pattern}" for pattern in UI_EXCLUDES),
    )
    return bool(paths)


def commit_messages(base, head="HEAD"):
    records = git("log", "--no-merges", "--format=%B%x00", f"{base}..{head}").split("\0")
    return [record.strip("\n") for record in records[:-1]]


def closing_keyword_errors(messages, where="Commit", remedy=""):
    errors = []
    for message in messages:
        if CLOSING_KEYWORD.search(message):
            subject = message.split("\n", 1)[0]
            detail = f"{CLOSING_ERROR} {where}: {subject}"
            errors.append(f"{detail}. {remedy}" if remedy else detail)
    return errors


def check_issue_reference(body):
    errors = []
    first = next((line for line in body.splitlines() if line.strip()), "")
    if re.fullmatch(
        r" {0,3}(?:Closes|Fixes|Resolves)\s+(?:[\w.-]+/[\w.-]+)?#[1-9][0-9]*[ \t]*",
        first, flags=re.I,
    ):
        return errors
    if re.fullmatch(
        r" {0,3}Refs\s+#[1-9][0-9]*:[ \t]+\S+(?:[ \t]+\S+){2,}[ \t]*",
        first, flags=re.I,
    ):
        return errors
    if re.search(r"\bRefs\b\s+#[1-9][0-9]*", first):
        errors.append(
            "Closes #N is the default when the PR closes its issue. "
            "Refs #N needs a stated reason on the same line: Refs #N: <reason>, at least three words."
        )
    else:
        errors.append(
            "Start the body with Closes #N, Fixes #N or Resolves #N, one positive issue number."
        )
    return errors


def checklist_errors(lines, template_lines):
    items = [CHECKBOX.fullmatch(line) for line, code in lines if not code]
    items = [item for item in items if item]
    errors = []
    for line, code in template_lines:
        required = CHECKBOX.fullmatch(line) if not code else None
        if not required:
            continue
        label = required[2]
        found = [item for item in items if item[2] == label or item[2].startswith(label + " ")]
        if len(found) != 1:
            errors.append(f"Keep exactly one checklist item: {label}")
        elif found[0][1] == " ":
            reason = re.fullmatch(
                r"Not applicable:(.*)", found[0][2][len(label):].strip(), flags=re.I
            )
            if not reason or not has_content([(reason[1].strip(), False)]):
                errors.append(f"Check the completed item or add Not applicable: <reason>: {label}")
    return errors


def answers_file_errors(text, template):
    """An answers file holds the opening issue reference and the template's checklist."""
    checklist = dict(sections(template))["Checklist"]
    return check_issue_reference(text) + checklist_errors(body_lines(text), checklist)


def outside_merges(base, head):
    log = git(
        "log", "--first-parent", "--merges",
        f"--format=%H %(trailers:key={OUTSIDE_TRAILER},valueonly,separator=%x20)",
        f"{base}..{head}",
    )
    return dict(re.findall(r"^(\w+) \S+#([1-9][0-9]*)$", log, re.M))


def changes_own_ui(base, head, outside):
    commits = git("rev-list", "--first-parent", f"{base}..{head}").split()
    return any(changes_ui(f"{commit}^", head=commit) for commit in commits if commit not in outside)


def read_pull_request(number):
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    repo = os.environ.get("GITHUB_REPOSITORY", "i098/Crewship")
    token = os.environ.get("GITHUB_TOKEN")
    request = urllib.request.Request(
        f"{api}/repos/{repo}/pulls/{number}",
        headers={"Authorization": f"Bearer {token}"} if token else {},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def outside_errors(merge, number, template):
    try:
        pull = read_pull_request(number)
    except OSError as error:
        return [f"#{number}: cannot read the pull request: {error}"]
    if pull["head"]["sha"] != git("rev-parse", f"{merge}^2").strip():
        return [f"#{number}: the batch does not merge this pull request's current head."]
    ui = changes_ui(f"{merge}^1", head=f"{merge}^2")
    return [f"#{number}: {error}" for error in check_body(pull["body"] or "", template, ui=ui)]


def answers_errors(base, head, template, *, each_commit=False):
    """Check the answers files that base..head adds or changes; with each_commit, require one in
    every commit, except that an outside pull request answers in its own body."""
    spec = f":(top,glob){ANSWERS}"
    paths = git(
        "diff", "--name-only", "--no-renames", "--no-relative", "--diff-filter=AM",
        f"{base}...{head}", "--", spec,
    ).split()
    errors = []
    for path in paths:
        text = git("show", f"{head}:{path}")
        errors += [f"{path}: {error}" for error in answers_file_errors(text, template)]
    if each_commit:
        # A batch merges one commit for each change, so each commit must answer for its change.
        answered = set(git(
            "log", "--no-merges", "--diff-filter=AM", "--format=%H", f"{base}..{head}", "--", spec
        ).split())
        # Changes queued before the rule merged carry no answers file. The batch builder rewrites
        # author dates, so a date cannot tell them apart; the rule binds only once it is on base.
        try:
            in_force = f'ANSWERS = "{ANSWERS}"' in git("show", f"{base}:scripts/check_pr_body.py")
        except subprocess.CalledProcessError:
            in_force = False
        if not in_force:
            return errors
        for merge, number in outside_merges(base, head).items():
            answered.update(git("rev-list", f"{merge}^1..{merge}^2").split())
            errors += outside_errors(merge, number, template)
        log = git("log", "--no-merges", "--format=%H %s", f"{base}..{head}")
        for line in log.splitlines():
            commit, subject = line.split(" ", 1)
            if commit not in answered:
                errors.append(f"{subject}: this commit adds no {ANSWERS} answers file.")
    return errors


def check_body(body, template, *, ui=False, answered=False):
    """Check the body; with answered, an answers file holds the reference and checklist."""
    actual = sections(body)
    if answered:
        return check_screenshots(actual) if ui else []
    errors = check_issue_reference(body)
    for heading, template_lines in sections(template):
        if not heading or heading == "Review evidence":
            continue
        matches = [lines for name, lines in actual if name == heading]
        if len(matches) != 1:
            errors.append(f"Include exactly one ## {heading} section.")
            continue
        lines = matches[0]
        if not has_content(lines):
            errors.append(f"Fill the ## {heading} section.")
        errors += checklist_errors(lines, template_lines)
    if ui:
        errors.extend(check_screenshots(actual))
    return errors


def main():
    parser = argparse.ArgumentParser(description="Check a PR body against the repository template.")
    parser.add_argument("body_file", nargs="?", default="-", help="body file, or - for stdin")
    parser.add_argument("--base", help="detect UI changes against this Git revision")
    parser.add_argument("--head", default="HEAD", help="Git revision to check for UI changes")
    parser.add_argument("--title", default="", help="pull request title to check")
    parser.add_argument(
        "--each-commit", action="store_true",
        help=f"with --base, a batch: every commit adds a {ANSWERS} answers file, which the body "
        "then need not repeat; an outside pull request answers in its own body",
    )
    args = parser.parse_args()
    body = sys.stdin.read() if args.body_file == "-" else Path(args.body_file).read_text()
    template = TEMPLATE.read_text()
    try:
        ui = bool(args.base) and changes_ui(args.base, head=args.head)
        commit_errors = (
            closing_keyword_errors(
                commit_messages(args.base, args.head), remedy=COMMIT_REMEDY
            )
            if args.base
            else []
        )
        errors = check_body(body, template, ui=ui)
        # A batch body that holds a filled template answers for itself; otherwise each commit's
        # answers file does.
        batch = args.each_commit and bool(args.base) and bool(errors)
        if batch:
            outside = outside_merges(args.base, args.head)
            ui = ui and changes_own_ui(args.base, args.head, outside)
            errors = check_body(body, template, ui=ui, answered=True)
        if args.base:
            errors += answers_errors(args.base, args.head, template, each_commit=batch)
    except subprocess.CalledProcessError as error:
        print(error.stderr.strip() or f"git failed for base {args.base}", file=sys.stderr)
        return 2
    errors += commit_errors
    errors += closing_keyword_errors([args.title], "Title")
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("PR body matches the repository template.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
