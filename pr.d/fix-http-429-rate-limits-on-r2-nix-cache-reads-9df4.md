Refs #1718: enables crewship-nix-cache on the nix build job at priority 50 with http-connections 2 and fallback true so narinfo lookups avoid HTTP 429 bursts on r2.dev

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: full suite runs in CI; workflow and PR-check tests (`tests/test_workflow_secrets.py`, `tests/test_check_pr.py`), real Nix dry-run checks against `r2.dev`, and `nix flake check` ran for this change.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
