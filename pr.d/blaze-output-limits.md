Refs #1495: replaces the hourly Blaze cache prune with a minutely output guard and a per-user /tmp block hard limit so Blaze outputs outside the cache stay capped; live proof on agents waits until agents returns and the change is deployed.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; `tests/test_blaze_output_guard.py` passed 10 times in a row, `tests/test_blaze_xfs.py` and `tests/test_blaze_ram_xfs.py` passed (23 tests), the mount-namespace proof failed before and passed after, and the Nix golden checks run in CI.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
