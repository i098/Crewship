# Firstmate patches

Fixes for upstream [Firstmate](https://github.com/kunchenguid/firstmate) that upstream does not have yet. Each apply puts the Firstmate checkout on the revision pinned in `nix/pkgs/pins.json` plus one local commit per file here, in file-name order (`scripts/firstmate-patch-layer.sh`). `nix/pkgs/firstmate.nix` runs it to build the Firstmate package, and the `crewship-firstmate-checkout` unit (`nix/home/agents.nix`) puts the home on that package.

To add a patch, commit the fix on top of the pinned revision in a Firstmate clone, run `git format-patch -1`, and save the file here as `<next number>-<short name>.patch`. Keep the `From:` line generic: the commit on each host takes its author, date, and message from the file.

[Firstmate patch layer](../../../docs/dependencies.md#firstmate-patch-layer) tells what each patch does, how apply handles upstream changes, which test files a patch may change, and how to drop a patch once upstream has it.

The pin bump moves the pin and refits these files to the new revision in one pull request; do not refit them by hand for an upstream push.

To test the board, Herdr, and decision-queue patches against an upstream checkout, set `FIRSTMATE_TEST_SOURCE` to that checkout and run:

```bash
FIRSTMATE_TEST_SOURCE=/path/to/firstmate uv run pytest tests/test_firstmate_patches.py -k 'crewboard or herdr or decision_queue'
```

The tests clone the supplied checkout into temporary directories and leave the original checkout unchanged.
The board tests check brief generation, the supervisor output, and the shell suite `tests/fm-board-bridge.test.sh`.
They compare board-off output byte for byte and use a Unix socket for board-on output.
The decision-queue tests apply 0006 alone and exercise the queue, supervisor wake, and reply through the bridge with a capture transport.
An overlay that replaces the queue scripts must carry the handoff and reply behavior without changing its dispatch policy.
Check this before deploying an overlay.
Without `FIRSTMATE_TEST_SOURCE`, these integration tests skip rather than fetch upstream code during the test suite.
The Herdr tests check that the complete patch layer stays unchanged on repeat apply.
They also check that a missing pane under a running server is not relaunched, while a stopped server remains recoverable.

## Fork homes

A fork home is a Firstmate checkout that keeps commits of its own: a detached HEAD, or a branch ahead of `origin/main`.
The default apply refuses it, because it moves `main` to `origin/main` plus the layer and would drop those commits.
`--local` builds the layer on the checkout's own HEAD, so no commit under it moves.
It keeps the safety of the default apply:

- It stops at the first patch that does not apply, and leaves the checkout as it was.
- It prints one `applied:` line per patch, and each layer commit carries a `Crewship-Patch` trailer.
- A re-run rebuilds the layer under the same trailers: an unchanged home prints `unchanged`, an edited patch replaces its commit.
- `undo` moves the checkout back under the layer commits at its tip. It drops nothing else.

Run `check` in place of `apply` to see the result first, and `undo <home>` to take the layer off again.
A patch is never forced.
A fork often has its own copy of a feature that a patch adds, such as the decision queue.
Then the patch conflicts, and the run stops with the patch name and a pointer to this section.
The patch must be ported onto the fork first.

Upstream Firstmate is under the [MIT License](https://github.com/kunchenguid/firstmate/blob/main/LICENSE). These patches change Firstmate code and stay under that license, not the license of this repository.
