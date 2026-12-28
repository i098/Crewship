Refs #1495: deploys patched Blaze 0.20261105.4 with its 29-patch set and `libblaze-ficlone-copy.so` as the first `NEEDED` library on agents; live verification runs on agents as infworker.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; the new `nix/tests/golden.nix` `blaze-patched` check and the Blaze verification commands run on agents are recorded in the evidence.
- [ ] Lint clean (`uv run ruff check`). Not applicable: no Python files changed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label. Added `changelog.d/1495.changed.md`.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
