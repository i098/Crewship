# Firstmate patches

Fixes for upstream [Firstmate](https://github.com/kunchenguid/firstmate) that upstream does not have yet. Each apply puts the Firstmate checkout on `origin/main` (or on the verified revision in `verified-revision` when the layer stops fitting `origin/main`) plus one local commit per file here, in file-name order (`scripts/firstmate-patch-layer.sh`, called from `blueprint/ansible/tasks/firstmate.yml`).

To add a patch, commit the fix on top of upstream `main` in a Firstmate clone, run `git format-patch -1`, and save the file here as `<next number>-<short name>.patch`. Keep the `From:` line generic: the commit on each host takes its author, date, and message from the file.

[Firstmate patch layer](../../../docs/dependencies.md#firstmate-patch-layer) tells what each patch does, how apply handles upstream changes, which test files a patch may change, and how to drop a patch once upstream has it.

`verified-revision` holds the full sha of the upstream Firstmate revision the
layer was verified against for this release. An apply falls back to it only
when the layer stops fitting live `origin/main`.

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

### Main home (branch `main`, 94 local commits)

The home has an older decision queue of its own, so `0006` and `0009` do not apply as shipped.
The ported copies of both are in `blueprint/patches/firstmate-main-home/`.
Apply them on the home's own HEAD:

```bash
bash scripts/firstmate-patch-layer.sh --local apply "$FM_MAIN_HOME" HEAD blueprint/patches/firstmate-main-home
```

`0010` is not ported.
It needs two upstream changes the home lacks: `fm-pr-merge.sh --expected-head` and `FM_CHECK_CUT` in `fm-watch.sh`.
Update the home from upstream first, then use the shipped `0010`.
One test, `test_ask_await_close_round_trip` in `tests/fm-decision-queue.test.sh`, fails after `0009` here and on the unported layer.

### Second mate home (detached HEAD)

The home sits 261 commits behind `origin/main` and has no decision queue at all, so `0006` does not apply.
Merge `origin/main` into the home first (the home owner resolves the conflicts), then layer the three patches:

```bash
git -C "$FM_SECONDMATE_HOME" merge origin/main
d=$(mktemp -d) && cp blueprint/patches/firstmate/00{06,09,10}-*.patch "$d"
bash scripts/firstmate-patch-layer.sh --local apply "$FM_SECONDMATE_HOME" HEAD "$d"
```

The other patches (`0001` to `0005`, `0007`, `0008`) do not all apply to that home after the merge either: `0003` stops the run.
Do not pass the whole directory there.

Upstream Firstmate is under the [MIT License](https://github.com/kunchenguid/firstmate/blob/main/LICENSE). These patches change Firstmate code and stay under that license, not the license of this repository.
