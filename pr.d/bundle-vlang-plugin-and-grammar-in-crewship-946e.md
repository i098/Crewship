Refs #1883: bundles the pinned vlang grammar and manifest in nix/pkgs/sentrux.nix because upstream sentrux 0.5.7 omits them.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: no Python files changed and the full suite runs in CI; `nix build .#sentrux .#checks.x86_64-linux.sentrux-plugins .#checks.x86_64-linux.tools-on-path` passed and real `vlang/v-analyzer` checks resolved 189 of 490 imports and caught a boundary violation.
- [ ] Lint clean (`uv run ruff check`). Not applicable: no Python files changed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
