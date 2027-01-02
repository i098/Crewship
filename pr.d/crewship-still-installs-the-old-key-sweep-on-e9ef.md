Refs #1901: a host that keeps its own hand-installed sweep still has to switch to this one

- [x] One concern in this PR. It is the agents key sweep.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`). `tests/test_key_sweep.py` and the five affected Nix checks passed in `scripts/check_pr.py --pre-queue`; the full suite runs in CI.
- [x] Lint clean (`uv run ruff check`). `uv run ruff check .` passed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label. Updated `changelog.d/key-sweep.added.md`.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run. Left for a maintainer to run.
