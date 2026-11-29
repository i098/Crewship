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

Upstream Firstmate is under the [MIT License](https://github.com/kunchenguid/firstmate/blob/main/LICENSE). These patches change Firstmate code and stay under that license, not the license of this repository.
