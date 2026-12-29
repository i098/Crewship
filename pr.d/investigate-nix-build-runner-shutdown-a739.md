Refs #1780: builds blaze, blaze-offline, and the three VM checks in separate nix build processes before nix flake check so runner memory stays below the 16 GiB limit on ubuntu-24.04

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: full suite runs in CI; workflow and PR-check tests (`tests/test_workflow_secrets.py`, `tests/test_check_pr.py`), local pre-queue checks, and Nix dry-run RSS measurements ran for this change.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
