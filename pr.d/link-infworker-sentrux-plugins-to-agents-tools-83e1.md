Refs #1883: links a separate worker account's `~/.sentrux/plugins` to the active `agents-tools` sentrux bundle in `nix/system/agents-system.nix` on switch, boot, and profile change.

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [x] Tests pass (`uv run pytest`). `uv run pytest tests/test_sentrux_plugins_sync.py tests/test_host_path.py` passed (49 passed); `nix build --no-link .#checks.x86_64-linux.sentrux-plugins-sync` and neighboring golden checks passed.
- [x] Lint clean (`uv run ruff check`). `uv run ruff check tests/test_sentrux_plugins_sync.py` passed.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label. Added `changelog.d/sentrux-plugins-sync.added.md`.
- [ ] `/no-mistakes` run on the branch, or left for a maintainer to run. Not applicable: left for a maintainer to run.
