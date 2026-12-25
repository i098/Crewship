Refs #1901: fixes a forward home switch on an agent host failing with "unmanaged command exists" on the Nix-managed cargo build-gate shim; after merge, crewship-fleet needs a Crewship pin bump and release so one healthy home switch on agents can be confirmed.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; `uv run pytest -q tests/test_provisions.py` passed.
- [x] Lint clean (`uv run ruff check`). `uv run ruff check scripts/provisions.py tests/test_provisions.py` passed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
