Refs #1982: fixes the flaky exit-137 timeout escalation in `tests/fm-pr-approval.test.sh` by stopping Firstmate foreground checkpoints with `TERM` instead of `INT` on Bash 5.2.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: ran the affected `tests/test_firstmate_patches.py` tests, `tests/fm-watch-checkpoint.test.sh` (Bash 5.2 and 5.3), the history-less archive apply check, and a 100-run contended Bash 5.2 check; CI runs the full suite.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
