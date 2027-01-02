Refs #1780: retries transient pin source outages with limits, warns and preserves the prior pin while other sites finish, and keeps integrity and unrelated failures blocking.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; `uv run pytest tests/test_bump_nix_pins.py tests/test_provisions.py -q` passed (218 passed).
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
