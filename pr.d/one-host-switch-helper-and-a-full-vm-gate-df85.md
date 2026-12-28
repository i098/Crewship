Refs #1901: unifies Ubuntu and NixOS switch rollback helpers, adds Nix module rules, widens nix.yml triggers, and runs the NixOS VM gate with agents and firstmate profiles through crewship-pull

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: full suite runs in CI; touched tests (`tests/test_crewship_verify.py` and `tests/test_nix_firewall.py`) passed (75 passed), the new bootstrap test passed 10/10 runs, and the Nix checks and full-profile NixOS VM gate passed.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
