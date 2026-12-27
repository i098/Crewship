Refs #1945: makes runner-up-maintain image ignore already-in-progress dead container removals; live host verification follows merge.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; `uv run pytest tests/test_runner_up.py -k image_case` passed (8 passed), `shellcheck blueprint/maintenance/runner-up-maintain` passed, and 10 consecutive runs of `test_the_image_case_ignores_only_an_already_in_progress_removal` passed.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
