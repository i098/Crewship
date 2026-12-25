Refs #1901: moves runner-up-guard.service repo list Environment values to systemd environment quoting; live host switch waits on a downstream flake pin update.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: no Python files changed; `nix build .#checks.x86_64-linux.ci-invariants`, break check, 10x `ci-invariants.drvPath` evaluations, and `systemd-analyze verify` on a rendered 12-repo unit all passed.
- [ ] Lint clean (`uv run ruff check`). Not applicable: no Python files changed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
