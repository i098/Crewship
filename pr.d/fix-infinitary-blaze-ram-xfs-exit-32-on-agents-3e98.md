Refs #1495: fixes exit 32 when util-linux 2.42+ mounts the Blaze RAM XFS cache; it reaches hosts once the fleet switches after merge.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; `tests/test_blaze_ram_xfs.py`'s 16 cases passed 10 runs in a row against pinned Nix `util-linux` 2.42.4, and a 16 GiB sparse XFS reflink volume mounted, stayed idempotent, and unmounted cleanly.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
