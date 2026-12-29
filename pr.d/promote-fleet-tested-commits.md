Refs #1901: expands `lib.hostContract`, adds `checks.x86_64-linux.fleet-compat`, and promotes verified `main` commits to `refs/heads/fleet-tested`; downstream fleet acknowledgement of newly exported options and `.local/bin` entries and optional dispatch token setup stay separate after merge.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: `uv run pytest tests/test_promote_fleet_tested.py tests/test_workflow_secrets.py tests/test_host_path.py tests/test_check_pr.py`, the 10x repeat run, and the touched Nix checks ran here; CI runs the full suite.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
