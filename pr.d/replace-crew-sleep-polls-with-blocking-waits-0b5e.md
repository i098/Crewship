Refs #1760: replaces sleep-poll slot waits in build-gate and fm-job with blocking flock waits and documents bounded blocking waits in tooling-conventions.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: full suite runs in CI; focused tests (`tests/test_worker_caps.py` and `tests/test_runner_up.py -k "build_gate or fm_job"`) passed (20 passed) and the three new tests passed 10/10 runs.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
