Refs #1901: the iMessage bridge reads the Photon project secret from an encrypted systemd credential and stops start with a clear error when it is missing or empty; the host deploy follows after merge.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; `TMPDIR=<worktree>/temp/pytest-tmp uv run pytest -q tests/test_imessage.py -k usable_photon_credential` passed 10 runs in a row, `tests/test_imessage_deploy.py` passed 26 tests and the remaining test passed alone with a temp folder outside the worktree, `bun test apps/imessage` passed 396 tests with 2 skipped, and `apps/imessage/photon-secret.test.ts` passed 10 runs in a row.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
