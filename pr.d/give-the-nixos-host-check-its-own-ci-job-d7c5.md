Refs #2015: keep the heavy NixOS host check isolated from other Nix checks.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`).
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
- [x] The repaired workflow keeps the host check in its own job.