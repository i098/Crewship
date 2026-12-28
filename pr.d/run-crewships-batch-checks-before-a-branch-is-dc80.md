Refs #1827: extends `scripts/check_pr.py` with `--pre-queue` so queued branches run batch checks locally before entering a batch pull request.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: `uv run pytest tests/test_check_pr.py tests/test_pr_body.py tests/test_pr_answers.py tests/test_pr_body_workflow.py` and the 10x repeat run pass here; CI runs the full suite.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
