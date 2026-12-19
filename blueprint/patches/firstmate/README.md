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

The complete layer for this home is `blueprint/patches/firstmate-main-home/`.
Apply it on the home's own HEAD:

```bash
bash scripts/firstmate-patch-layer.sh --local check "$FM_MAIN_HOME" HEAD blueprint/patches/firstmate-main-home
bash scripts/firstmate-patch-layer.sh --local apply "$FM_MAIN_HOME" HEAD blueprint/patches/firstmate-main-home
bash scripts/firstmate-patch-layer.sh --local verify "$FM_MAIN_HOME" HEAD blueprint/patches/firstmate-main-home
```

Order rule: a `--local` re-run rebuilds the layer in the glob order of ONE directory, on what lies under the layer commits at the tip.
So the five patches already on the home come first, under the same names and byte for byte, and every later patch of the directory has a name that sorts after `0014-`.
Their commits keep their shas on a re-run, and the new commits stack on top.
`tests/test_firstmate_patches.py` checks the names.
A run with another directory drops the commits of the first, so always pass this one.

| File here | Shipped patch | State |
| --- | --- | --- |
| `0006-decision-queue.patch` | `0006` | ported to the home's older queue; on the home |
| `0008-spawn-quota-check.patch` | `0008` | shipped file; on the home |
| `0009-decision-queue-board-close.patch` | `0009` | ported; on the home |
| `0011-watch-wake-as-steer.patch` | `0011` | shipped file; on the home |
| `0014-mate-model-check.patch` | `0014` | shipped file; on the home |
| `0015-watch-webhook-events.patch` | `0007` | ported (`fm-pr-poll.sh` differs); renumbered |
| `0016-approval-merge-follow-through.patch` | `0010` | ported; renumbered; also adds `fm-pr-merge.sh --expected-head`, which the home lacks |
| `0017-watch-signal-new-lines.patch` | `0012` | ported (`fm-wake-lib.sh`, and the test uses the home's own `tests/wake-helpers.sh`); renumbered |
| `0018-failed-relaunch-relaunchable.patch` | `0018` | shipped file; same number |
| `0019-watch-crewboard-event-source.patch` | `0004` | ported (the home's `surface_queued_checks` and `.seen-board-*` markers); renumbered |
| `0020-secondmate-restart-allowlist.patch` | `0013` | shipped file, applies clean; renumbered |
| `0021-inbox-doorbell-composer.patch` | `0016` | ported (the home has no `fm_task_inbox_ring_busy`, so the ring uses `fm_backend_busy_state`; `inbox_steer_check` differs; it still adds `fm_task_inbox_composer_action`, which `0016` no longer needs because it uses upstream's `fm_task_inbox_composer_holds`); renumbered |

Not carried, because the home already has the feature under its own history; each stops the run as shipped:

| Shipped patch | Evidence on the home |
| --- | --- |
| `0001`, `0002` | `fm-watch.sh` already has `surface_queued_checks`, `queued_inbox_pending` and `queue_wait_sleep`: the queued inbox note wakes the watcher and ends its idle wait. |
| `0003` | `fm-brief.sh` already has the opt-in crew board section. `0019` adjusts its `fm` topic line. |
| `0005` | `fm-control.sh`, `fm-spawn.sh`, `fm-teardown.sh` and `fm-secondmate-liveness-lib.sh` already write and read `state/<id>.keep-pane` and `state/.secondmate-closed-<id>`: a pane closed on purpose is not relaunched. |

No helper patch for the decision queue tests: `tests/lib.sh` of the home already defines `assert_equals`, `assert_contains` and `assert_absent`.
Run `tests/fm-decision-queue.test.sh` and `tests/fm-decision-queue-parent.test.sh` with the `FM_*` variables of a running home unset (`env -u FM_HOME -u FM_STATE_OVERRIDE ...`).
With them set, the first test fails at its tenth case (9 ok, 1 not ok); with them unset, 15 of 15 and 3 of 3 pass.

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
