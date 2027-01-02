Refs #1780: removes the lint suppression that fails the quality gate on the pin retry change

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; `uv run --locked --group dev pytest tests/test_bump_nix_pins.py` ran for this change.
- [x] Lint clean (`uv run ruff check`).
- [ ] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label. Not applicable: removes a code comment, so no behavior changes.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
