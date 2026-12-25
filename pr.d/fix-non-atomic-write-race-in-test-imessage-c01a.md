Refs #1928: the iMessage desk tests in that batch failed when a test read the stand-in task-message file before its write finished.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; `tests/test_imessage_session.py` passed 32 of 32 in 10 runs in a row.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label. Test-only change, nothing for the changelog.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
