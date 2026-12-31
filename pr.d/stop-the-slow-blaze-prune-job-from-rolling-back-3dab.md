Refs #1495: keeps the minutely Blaze output prune working on a slow disk and stops a slow run from rolling a release back; the live check on agents waits for the fleet switch.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; the touched tests in `tests/test_crewship_verify.py` and `tests/test_blaze_output_guard.py` and the new `blaze-prune-slow-disk` Nix check passed.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
