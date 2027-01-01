Refs #784: repairs another failure mode of the WebKit iPhone page check.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`). The full suite runs in CI. `uv run pytest -q tests/test_changelog.py tests/test_workflow_secrets.py` passed (17 passed), `node --check site/webkit-check.mjs` passed, and the WebKit check passed 20 of 20 validation runs.
- [ ] Lint clean (`uv run ruff check`). Not applicable: no Python files changed; `node --check site/webkit-check.mjs` passed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run. Left for a maintainer to run.
