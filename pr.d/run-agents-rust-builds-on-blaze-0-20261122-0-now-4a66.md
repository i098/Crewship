Refs #1495: installs Blaze 0.20261105.4 with a 16 GiB RAM-backed XFS cache, offline boot toolchain link, and hourly prune timer in Nix modules; follow-up fleet config update adds host settings after merge.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; targeted Nix golden, pin, and Blaze tests passed (38 passed) and Nix builds and live system-manager activation checks passed on the agent host.
- [ ] Lint clean (`uv run ruff check`). Not applicable: no Python files changed.
- [ ] Ansible syntax clean (`--syntax-check`). Not applicable: no Ansible files changed.
- [ ] Idempotent: `launch` → `launch` = `changed=0` on the second run. Not applicable: no provisioning task changed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
