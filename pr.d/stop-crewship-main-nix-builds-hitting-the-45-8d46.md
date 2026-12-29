Refs #1780: raises the nix.yml build job timeout from 45 to 75 minutes without adding the r2.dev substituter so slow runners finish without rate-limit bursts while real hangs still stop

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: full suite runs in CI; workflow and PR-check tests (`tests/test_workflow_secrets.py`, `tests/test_check_pr.py`) plus `nix flake check` and package smoke checks ran for this change.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
