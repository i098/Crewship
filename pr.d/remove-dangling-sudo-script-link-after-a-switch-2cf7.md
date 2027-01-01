Refs #1867: removes the dangling sudo shim link after a failed switch rolls back; hosts receive the patched engine with their next switch.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: no Python changed; the patched engine unit tests and the new Nix VM check run in CI, and the touched Nix checks ran locally as the story records.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label. Added `changelog.d/crew-610.fixed.md`.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
