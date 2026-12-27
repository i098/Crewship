Refs #1901: alerts once per outage when a home switch skips or fails the iMessage deploy, adds `fm-imessage-check.timer` to detect a missing slot or disconnected transport via `GET /health?transport=1`, and adds the optional `FM_IMESSAGE_ALERT_RELAY_CMD` out-of-band relay hook.

Review plan: run `bun test apps/imessage/selfheal.test.ts` and `nix build --no-link .#checks.x86_64-linux.home-rollback .#checks.x86_64-linux.native-units-check`.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI; targeted checks run in `apps/imessage/selfheal.test.ts` and `nix build --no-link .#checks.x86_64-linux.home-rollback .#checks.x86_64-linux.native-units-check`.
- [ ] Lint clean (`uv run ruff check`). Not applicable: no Python files changed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run.
