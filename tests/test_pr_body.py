import importlib.util
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/check_pr_body.py"
SPEC = importlib.util.spec_from_file_location("check_pr_body", SCRIPT)
checker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(checker)
TEMPLATE = (ROOT / ".github/PULL_REQUEST_TEMPLATE.md").read_text()
VALID_BODY = """Closes #695

## Summary

Check every pull request body against the repository template.

## What changed and why

- Add a small body checker so incomplete descriptions cannot pass the required check.

## Test evidence

```text
python3 -m unittest discover -s tests -p test_pr_body.py
All body-check tests passed.
```

## Checklist

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`).
- [x] Lint clean (`uv run ruff check`).
- [ ] Ansible syntax clean (`--syntax-check`). Not applicable: no playbook changed.
- [ ] Idempotent: `launch` → `launch` = `changed=0` on the second run. Not applicable: no provisioning path changed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.

<details>
<summary>Validation evidence</summary>

## Risk Assessment

Low: a read-only format check.

## Testing

The checker accepted this body and rejected incomplete bodies.

</details>
"""


class PRBodyTests(unittest.TestCase):
    def check(self, body):
        return checker.check_body(body, TEMPLATE)

    def body_with_section(self, heading, content):
        before, marker, after = VALID_BODY.partition(f"## {heading}\n")
        _, next_heading, rest = after.partition("\n## ")
        return before + marker + "\n" + content + "\n\n" + next_heading + rest

    def test_pipeline_style_body_with_collapsed_evidence_passes(self):
        self.assertEqual(self.check(VALID_BODY), [])

    def test_blank_template_does_not_pass(self):
        self.assertTrue(self.check(TEMPLATE))

    def test_real_opening_issue_reference_is_required(self):
        for first in ("Refs #", "Refs #0", "Summary\nRefs #695", "<!-- Refs #695 -->"):
            with self.subTest(first=first):
                self.assertTrue(self.check(VALID_BODY.replace("Closes #695", first, 1)))

    def test_closes_is_the_default_opening(self):
        self.assertEqual(self.check(VALID_BODY), [])
        for first in ("Fixes #7", "Resolves #7", "Closes org/repo#7"):
            with self.subTest(first=first):
                self.assertEqual(self.check(VALID_BODY.replace("Closes #695", first, 1)), [])

    def test_refs_needs_a_stated_reason(self):
        errors = self.check(VALID_BODY.replace("Closes #695", "Refs #695", 1))
        self.assertTrue(any("Refs #N" in e and "reason" in e for e in errors))

    def test_refs_with_a_reason_passes(self):
        body = VALID_BODY.replace("Closes #695", "Refs #695: work of another person stays open", 1)
        self.assertEqual(self.check(body), [])

    def test_refs_reason_needs_three_words(self):
        body = VALID_BODY.replace("Closes #695", "Refs #695: stays open", 1)
        self.assertTrue(self.check(body))

    def test_no_issue_reference_fails(self):
        body = VALID_BODY.replace("Closes #695\n", "", 1)
        self.assertTrue(self.check(body))

    def test_cli_rejects_a_closing_keyword_in_the_title(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--title", "fix: retry the request (closes #7)"],
            input=VALID_BODY, text=True, capture_output=True, timeout=10,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("a merge never closes an issue", result.stderr)

    def test_closing_keyword_in_a_commit_body_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            def git(*args):
                subprocess.run(
                    ["git", "-C", directory, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                    check=True, capture_output=True,
                )

            git("init", "-b", "main")
            git("commit", "--allow-empty", "-m", "Base")
            git("commit", "--allow-empty", "-m", "feat: y", "-m", "Closes #7")
            with mock.patch.dict(os.environ, {"GIT_DIR": str(Path(directory) / ".git")}):
                errors = checker.closing_keyword_errors(checker.commit_messages("HEAD~1"))
        self.assertTrue(any("a merge never closes an issue" in error for error in errors), errors)
        self.assertTrue(any("Commit: feat: y" in error for error in errors), errors)

    def test_indented_code_cannot_supply_the_opening_reference(self):
        for prefix in ("    ", "\t", " \t", "\n    ", "\n\t"):
            with self.subTest(prefix=prefix):
                errors = self.check(prefix + VALID_BODY)
                self.assertIn(
                    "Start the body with Closes #N, Fixes #N or Resolves #N, one positive issue number.", errors
                )

    def test_opening_reference_allows_blank_lines_and_prose_indentation(self):
        for prefix in ("", " ", "  ", "   ", "\n \t\n   "):
            with self.subTest(prefix=prefix):
                self.assertEqual(self.check(prefix + VALID_BODY), [])

    def test_each_required_heading_must_appear_once(self):
        for heading in ("Summary", "What changed and why", "Test evidence", "Checklist"):
            with self.subTest(heading=heading):
                self.assertTrue(self.check(VALID_BODY.replace(f"## {heading}\n", "", 1)))
                self.assertTrue(self.check(VALID_BODY + f"\n## {heading}\nDuplicate.\n"))

    def test_required_sections_cannot_be_empty_or_comment_only(self):
        for heading in ("Summary", "What changed and why", "Test evidence"):
            for content in (
                "", "-", "<!-- Fill this in. -->", "```text\n```", "<br>", "<div></div>",
                "<div>&nbsp;</div>", "&#160;", "&#xA0;", "&Tab;&NewLine;", "&ensp;",
                "<pre>&nbsp;</pre>", "<pre>\n&nbsp;\n</pre>",
                "<pre>\n<!-- tests not run -->\n</pre>",
                "<pre>\n`<!-- tests not run -->`\n</pre>",
                "[ref]: https://example.com",
                "   [ref]: <https://example.com> 'A title'",
                '[ref]: https://example.com\n  "A title"',
                "[ref]:\n    https://example.com\n    (A title)",
                "[one]: https://example.com\n[two]: https://example.org",
            ):
                with self.subTest(heading=heading, content=content):
                    errors = self.check(self.body_with_section(heading, content))
                    self.assertIn(f"Fill the ## {heading} section.", errors)

    def test_visible_section_content_survives_markup_filtering(self):
        for heading in ("Summary", "What changed and why", "Test evidence"):
            for content in (
                "`<br>`", "`&nbsp;`", "`[ref]: https://example.com`",
                "```html\n<div>&nbsp;</div>\n```",
                "~~~markdown\n[ref]: https://example.com\n~~~",
                "    <div>&nbsp;</div>", "\t[ref]: https://example.com",
                "&lt;br&gt;", "<div>A change.</div>",
                "<pre>All tests passed.\n</pre>",
                "<pre>\nAll tests passed.</pre>",
                "<pre>\n</pre>All tests passed.",
                "<div>`pytest`</div>",
                "[ref]: https://example.com\n\nRead [ref].",
                '[ref]: https://example.com\n  "A title"\n\nVisible text.',
            ):
                with self.subTest(heading=heading, content=content):
                    self.assertEqual(self.check(self.body_with_section(heading, content)), [])

    def test_comment_and_fenced_headings_do_not_supply_required_sections(self):
        for wrapped in (f"<!--\n{VALID_BODY}\n-->", f"```markdown\n{VALID_BODY}\n```"):
            with self.subTest(wrapped=wrapped[:20]):
                self.assertTrue(self.check("Refs #695\n" + wrapped))

    def test_headings_inside_code_do_not_create_duplicate_sections(self):
        body = VALID_BODY.replace("All body-check tests passed.", "## Summary\nexample output")
        self.assertEqual(self.check(body), [])

    def test_comment_markers_inside_code_are_literal(self):
        body = VALID_BODY.replace("All body-check tests passed.", "print('<!--')")
        self.assertEqual(self.check(body), [])

    def test_comment_markers_inside_inline_code_are_literal(self):
        for prefix in ("", "<https://example.com> ", "<reviewer@example.com> ", "<kbd>Enter</kbd> "):
            with self.subTest(prefix=prefix):
                body = VALID_BODY.replace(
                    "Check every pull request body against the repository template.",
                    prefix + "Handle `<!--` in PR descriptions.",
                )
                self.assertEqual(self.check(body), [])

    def test_markup_inside_inline_code_is_visible_content(self):
        body = VALID_BODY.replace(
            "Check every pull request body against the repository template.", "`<br>`"
        )
        self.assertEqual(self.check(body), [])

    def test_longer_fence_is_not_closed_by_shorter_fence(self):
        body = VALID_BODY.replace(
            "```text\npython3 -m unittest discover -s tests -p test_pr_body.py\n"
            "All body-check tests passed.\n```",
            "````text\n```\n## Summary\nexample output\n````",
        )
        self.assertEqual(self.check(body), [])

    def test_every_template_checklist_item_is_required(self):
        for line in VALID_BODY.splitlines():
            if line.startswith("- ["):
                with self.subTest(item=line):
                    self.assertTrue(self.check(VALID_BODY.replace(line, "", 1)))

    def test_checklist_items_inside_code_do_not_count(self):
        item = "- [x] One concern in this PR."
        body = VALID_BODY.replace(item, f"```markdown\n{item}\n```", 1)
        self.assertTrue(self.check(body))

    def test_indented_code_cannot_replace_the_checklist(self):
        body = "\n".join(
            "    " + line if line.startswith("- [") else line for line in VALID_BODY.splitlines()
        )
        self.assertTrue(self.check(body))

    def test_unchecked_items_require_an_inapplicable_reason(self):
        item = "- [x] One concern in this PR."
        for suffix in ("", " Not applicable:", " Not applicable: ---"):
            with self.subTest(suffix=suffix):
                self.assertTrue(self.check(VALID_BODY.replace(item, item.replace("[x]", "[ ]") + suffix)))

    def test_unchecked_item_with_reason_passes(self):
        item = "- [x] Lint clean (`uv run ruff check`)."
        body = VALID_BODY.replace(item, item.replace("[x]", "[ ]") + " Not applicable: no Python changes.")
        self.assertEqual(self.check(body), [])

    def test_each_unchecked_item_rejects_invisible_reasons(self):
        items = [line for line in VALID_BODY.splitlines() if line.startswith("- [")]
        for item in items:
            label = item[6:].partition(" Not applicable:")[0]
            for reason in (
                "<reason>", "<div></div>", "<br>", "<div>&nbsp;</div>",
                "&nbsp;", "&#160;", "&#xA0;", "&Tab;&NewLine;",
                "    <reason>", "\t<div>&nbsp;</div>", "<!-- no changes -->",
            ):
                with self.subTest(label=label, reason=reason):
                    replacement = f"- [ ] {label} Not applicable: {reason}"
                    errors = self.check(VALID_BODY.replace(item, replacement, 1))
                    self.assertIn(
                        f"Check the completed item or add Not applicable: <reason>: {label}",
                        errors,
                    )

    def test_each_unchecked_item_accepts_visible_reasons(self):
        items = [line for line in VALID_BODY.splitlines() if line.startswith("- [")]
        for item in items:
            label = item[6:].partition(" Not applicable:")[0]
            for reason in (
                "No relevant files changed.", "`docs-only`", "`<reason>`", "`&nbsp;`",
                "<span>No Python changes.</span>", "&#78;o changes.",
            ):
                with self.subTest(label=label, reason=reason):
                    replacement = f"- [ ] {label} not applicable: {reason}"
                    self.assertEqual(self.check(VALID_BODY.replace(item, replacement, 1)), [])

    def test_cli_rejects_placeholder_reason(self):
        body = VALID_BODY.replace(
            "- [x] One concern in this PR.",
            "- [ ] One concern in this PR. Not applicable: <reason>",
        )
        result = subprocess.run(
            [sys.executable, str(SCRIPT)], input=body, text=True, capture_output=True, timeout=10
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn(
            "Check the completed item or add Not applicable: <reason>: One concern in this PR.",
            result.stderr,
        )

    def test_cli_reads_stdin_and_reports_failure_for_an_incomplete_file(self):
        result = subprocess.run(
            [sys.executable, str(SCRIPT)], input=VALID_BODY, text=True, capture_output=True, timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        with tempfile.TemporaryDirectory() as directory:
            body = Path(directory) / "body.md"
            body.write_text("Refs #695\n")
            result = subprocess.run(
                [sys.executable, str(SCRIPT), str(body)],
                text=True, capture_output=True, timeout=10,
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("## Summary", result.stderr)

    def test_cli_rejects_indented_reference_and_rendered_empty_section(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            path = Path(directory) / "body.md"
            path.write_text(self.body_with_section("Summary", "<div>&nbsp;</div>"))
            for args, stdin, error in (
                ([], "    " + VALID_BODY, "Start the body with Closes #N"),
                ([str(path)], None, "Fill the ## Summary section."),
            ):
                with self.subTest(args=args):
                    result = subprocess.run(
                        [sys.executable, str(SCRIPT), *args],
                        input=stdin, text=True, capture_output=True, timeout=10,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(error, result.stderr)


if __name__ == "__main__":
    unittest.main()
