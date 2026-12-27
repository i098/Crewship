Refs #1758: extends the crew memory guard to baremetal-wqvj and other systemd hosts that Crewship does not manage.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`). `tests/test_memory_guard.py`, `tests/test_memory_guard_install.py` and `tests/test_host_path.py` passed locally; the full suite runs in CI.
- [x] Lint clean (`uv run ruff check`). `uv run ruff check .` passed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label. Added `changelog.d/crew-306.added.md`.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run. Left for a maintainer to run.
