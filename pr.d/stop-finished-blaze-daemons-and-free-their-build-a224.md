Refs #1495: stops idle private Blaze serve daemons whose BLAZE_HOME is under /tmp or /dev/shm and removes their build folders, while keeping shared, busy and other-tool processes untouched; live deploy on agents waits for the fleet switch.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; the new `tests/test_blaze_output_guard.py::test_crew_329_*` tests passed 10 runs in a row and `uv run ruff check` passed.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
