Refs #1780: locks the blaze-offline bump lane to the vendored Blaze fork, unifies blaze.nix and blaze-offline.nix, moves the loopback XFS cache mount to a root-owned path, and scopes private Blaze daemons in systemd user scopes; live host rollout waits for the fleet switch.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; targeted Blaze and bump tests passed 10 consecutive runs without retries (`tests/test_bump_nix_pins.py`, `tests/test_blaze_output_guard.py`, `tests/test_blaze_ram_xfs.py`, `tests/test_blaze_private_scope.py`) alongside `tests/test_blaze_xfs.py`, `tests/test_host_path.py`, `tests/test_workflow_secrets.py`, and `tests/test_ci_shards.py`.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
