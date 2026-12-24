Refs #1901: adds golden unit-guard checks and a repeatable disposable ID-mapped mount verification script

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; focused Nix check `firstmate-idmap-guards` and `nix flake check --no-build` are run for this change (`tests/test_nix_golden.py` was removed in the Ansible removal commit on main).
- [ ] Lint clean (`uv run ruff check`). Not applicable: no Python files changed.
- [ ] Ansible syntax clean (`--syntax-check`). Not applicable: no Ansible files changed.
- [ ] Idempotent: `launch` → `launch` = `changed=0` on the second run. Not applicable: no provisioning task changed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
