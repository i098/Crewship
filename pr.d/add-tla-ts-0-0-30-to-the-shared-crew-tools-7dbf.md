Refs #1780: pins tla-ts 0.0.30 beside fallow and sentrux with both tla and tla-ts commands, its npm lockfile, and daily 72-hour-delayed pin-bump tracking.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: full suite runs in CI; targeted tests in `tests/test_bump_nix_pins.py`, `tests/test_workflow_secrets.py`, and `tests/test_check_pr.py` passed (61 passed), break check failed without `EXTRA_NPM_TOOLS` lock refresh and passed 10/10 restored, and `nix build` passed for `tla-ts`, `fleet-compat`, and `host-contract` with both `tla` and `tla-ts` passing a real `Counter.tla` check (`tools-on-path` evaluated cleanly; local build stopped at unrelated `blaze-0.20261105.4-patched.drv` rebuild).
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
