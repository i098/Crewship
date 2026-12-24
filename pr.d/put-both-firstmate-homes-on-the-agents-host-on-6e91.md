Refs #1583: the Nix-managed Firstmate home on the agent host is created at its first switch, and the issue closes after the deploy proof there.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; tests/test_firstmate_patches.py and the relaunch tests passed on the agent host against the pinned Firstmate revision.
- [x] Lint clean (`uv run ruff check`).
- [ ] Ansible syntax clean (`--syntax-check`). Not applicable: no Ansible files changed.
- [ ] Idempotent: `launch` → `launch` = `changed=0` on the second run. Not applicable: no provisioning task changed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
