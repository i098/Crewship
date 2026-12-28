Refs #1878: updates `nix/system/tmp-hardening.nix` to reapply `usrquota_block_hardlimit` after systemd >= 258 `user-runtime-dir`, escape `size=50%%`, set `X-StopOnRemoval=false` on `tmp.mount`, and manage `tmp.mount` and `var-tmp.mount` independently; live host switches and boot remain separate.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: full suite runs in CI; targeted `tests/test_crewship_verify.py` and Nix checks run locally.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
