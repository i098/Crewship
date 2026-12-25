Refs #1901: closes after the release containing this rollback fix is deployed and tested on a host

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: `uv run pytest tests/test_crewship_verify.py`, the 10x repeat run, and the `crewship-pull` and `pull-model` Nix checks ran here; CI runs the full suite.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
