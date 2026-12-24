Refs #1901: new installs now give omp-as-pi the pinned Nix omp; close the issue after the agent host move

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; the tests this change touches passed (789 passed).
- [x] Lint clean (`uv run ruff check`).
- [ ] Ansible syntax clean (`--syntax-check`). Not applicable: no Ansible task files changed; new installs no longer run Ansible.
- [ ] Idempotent: `launch` → `launch` = `changed=0` on the second run. Not applicable: `launch` is replaced; a second `./ship.sh switch` on a fresh host changed no generation.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
