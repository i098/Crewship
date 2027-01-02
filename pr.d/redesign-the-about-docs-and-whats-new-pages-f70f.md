Refs #761: brings the new look to the content pages; the start menu and places are separate changes.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full run did not finish on this host in 40 minutes. The site build, site hook, isolation, changelog, README and answers-file tests passed locally; CI runs the full set.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run. Left for a maintainer to run.
