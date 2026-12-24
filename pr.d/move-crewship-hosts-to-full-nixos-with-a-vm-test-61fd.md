Refs #1901: adds full NixOS hosts and a NixOS VM release gate; a real NixOS host switch is left for after the merge.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; the touched tests passed (`tests/test_crewship_verify.py`, `tests/test_nix_firewall.py`, `tests/test_nix_golden.py`).
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
