Refs #1495: removes the missing crate::temp::TempDir::for_test test hunk from watch-walk-off-loop.patch so blaze-core unit tests compile cleanly

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: no Python files changed; the full Python suite runs in CI, while `cargo test -p blaze-core --lib --no-run` and `watch::tests` passed locally with the fixed patch.
- [ ] Lint clean (`uv run ruff check`). Not applicable: no Python files changed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
