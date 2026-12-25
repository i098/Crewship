Refs #1901: removes inherited STATE_DIRECTORY on every crewship-pull runuser call and before imessage-deploy.ts in home activation; live host switch waits on a downstream flake pin update after merge.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; `tests/test_crewship_verify.py` (42 tests) and `checks.x86_64-linux.home-rollback` passed, all 5 break checks failed as expected, and both new tests passed 10 runs in a row.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
