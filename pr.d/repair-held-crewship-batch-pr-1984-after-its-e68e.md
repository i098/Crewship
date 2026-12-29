Refs #1780: builds blaze, blaze-offline, and the three VM checks in separate nix build steps before nix flake check so runner memory stays below the 16 GiB limit on ubuntu-24.04

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: full suite runs in CI; `uv run --locked pytest tests/test_workflow_secrets.py tests/test_check_pr.py` and `scripts/check_pr.py --pre-queue` ran for this change.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
