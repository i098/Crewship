Refs #1780: moves bump-nix-pins matrix lane filtering from job-level if (where matrix is out of scope) into a gate step that feeds ONLY and gates subsequent steps.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; `tests/test_bump_nix_pins.py` and `tests/test_workflow_secrets.py` passed (46 passed), the break check failed as expected, and `test_bump_nix_pins_workflow_gates_lanes_without_job_level_matrix_if` passed 10 consecutive runs.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
