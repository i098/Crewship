Refs #1901: removes the `~/super.env` dependency from the iMessage slot, card tunnel and Signal units, and makes the home switch skip the iMessage deploy when Photon credentials are absent; after merge, crewship-fleet needs a Crewship pin bump and release so one healthy home switch on agents can be confirmed.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; `TMPDIR=<worktree>/temp/pytest-tmp uv run pytest -q tests/test_signal_bridge.py tests/test_configuration.py tests/test_nix_agent_area_rules.py` passed (171 passed), and `nix build --no-link .#checks.x86_64-linux.native-units-check .#checks.x86_64-linux.home-rollback .#checks.x86_64-linux.agent-area` passed.
- [x] Lint clean (`uv run ruff check`). `uv run ruff check apps/signal/signal_bridge.py` passed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
