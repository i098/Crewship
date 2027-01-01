Refs #761: prepares a new look for the start menu and settings added there; later changes turn it on.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`). CI ran `uv run pytest -n auto --dist worksteal tests` on the batch that holds this change: all 4 shards passed (5056 passed, 334 skipped). The site, changelog, README and change-routing tests also passed locally.
- [x] Lint clean (`uv run ruff check`).
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run. Left for a maintainer to run.
