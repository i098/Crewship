Refs #1901: fix the agents /tmp inode cleanup race before the health check uses the service state

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`).
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: queue-pr changes leave this run for the maintainer.

Review plan: Reproduce a candidate disappearing after enumeration, run the targeted test on agents, run shellcheck on the guard, and inspect the diff for the smallest race fix.
