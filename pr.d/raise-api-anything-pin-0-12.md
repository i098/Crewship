Refs #1855: raises tools.api-anything from 0.7.0 to 0.12.0 and refreshes its npm lockfile to match the version running on deployed hosts.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: full suite runs in CI; uv sync timed out creating a venv here, so pin manifest, npm lock parity, and bin checks ran via python3 and passed, nix build .#api-anything built the exact 0.12.0 store path, and CLI version and MCP handshake returned 0.12.0.
- [ ] Lint clean (`uv run ruff check`). Not applicable: no Python files changed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
