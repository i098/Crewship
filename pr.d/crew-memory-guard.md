Refs #1758: extends the memory caps to cover plain SSH sessions and tmpfs, protects SSH, Tailscale and Infinitary, stops the largest run early and alerts on low memory; live proof on the agent host waits until the host is stable after merge.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`). `tests/test_memory_guard.py`, `tests/test_readme.py`, `tests/test_configuration.py` and `tests/test_changelog.py` passed locally; the full suite runs in CI.
- [x] Lint clean (`uv run ruff check`). `uv run ruff check .` passed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label. Added `changelog.d/crew-memory-guard.fixed.md`.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run. Left for a maintainer to run.
