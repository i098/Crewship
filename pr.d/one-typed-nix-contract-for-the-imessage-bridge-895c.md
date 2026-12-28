Refs #1901: moves the iMessage bridge credential name, credential file path, loopback port, and optional alert relay command into one typed Nix contract, removes the dead `FM_IMESSAGE_SEND` flag, and enforces a fail-closed state directory check across bridge, deploy, and self-heal.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: full suite runs in CI; `tests/test_readme.py`, `tests/test_imessage_deploy.py`, and `tests/test_imessage.py` passed (252 tests), `bun test` passed on 5 touched iMessage test files (40 tests) with 10 consecutive repeats of the 3 added/edited files (24 tests each) and 7 break checks, and 7 Nix flake checks passed including `imessage-contract`.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
