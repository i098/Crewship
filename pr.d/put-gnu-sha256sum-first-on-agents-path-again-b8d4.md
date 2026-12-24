Refs #1901: installs GNU coreutils sha256sum ahead of bazelisk on Nix-managed hosts

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; the verify and golden tests this change touches passed (37 passed) and the new test passed 10 consecutive runs.
- [x] Lint clean (`uv run ruff check`).
- [ ] Ansible syntax clean (`--syntax-check`). Not applicable: no Ansible files changed.
- [ ] Idempotent: `launch` → `launch` = `changed=0` on the second run. Not applicable: no provisioning task changed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
