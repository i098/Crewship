Refs #1780: adds blaze, blaze-offline, and blaze.patched to the nix.yml cache job on pushes to main so hosts can fetch patched Blaze from the shared R2 cache without local compilation.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: full suite runs in CI; workflow and PR-check tests (`tests/test_workflow_secrets.py`, `tests/test_check_pr.py`) plus `nix flake check --no-build` and a `nix build --dry-run` of the cache targets ran locally.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
