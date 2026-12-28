Refs #1901: moves the hand-installed agents key sweep into the agents Nix system module

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`). `tests/test_key_sweep.py` passed in ten runs locally; the full suite runs in CI.
- [x] Lint clean (`uv run ruff check`). `uv run ruff check .` passed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label. Added `changelog.d/key-sweep.added.md`.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run. Left for a maintainer to run.
