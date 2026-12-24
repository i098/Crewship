Refs #1495: hardens the Blaze RAM cache helper from that work against account symlinks; it reaches hosts once the fleet switches after merge.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; the new tests/test_blaze_ram_xfs.py passed (16 passed, ten runs in a row) and the Blaze Nix checks built on the agent host.
- [x] Lint clean (`uv run ruff check`).
- [ ] Ansible syntax clean (`--syntax-check`). Not applicable: no Ansible files changed.
- [x] Idempotent: `launch` → `launch` = `changed=0` on the second run.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
