Refs #652: replaces prose verdict and auth scraping in ponytail-review with a JSON schema verdict validator and unified omp/claude backend adapter while keeping exit codes 0, 1, and 2

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: `uv run pytest tests/test_ponytail_review.py` and the 10x repeat run ran here; CI runs the full suite.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
