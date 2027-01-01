# Blaze on x86-64 Linux

Blaze 0.20261202.1, with or without the patches in `blaze-seatbelt/`, cannot build or check a crate with a build script or a proc macro on x86-64 Linux.
It stops on each one, exits 1 and says that the check is incomplete:

```text
unsupported host platform x86_64-linux ... (only arm64 macOS and arm64 Linux are supported)
```

This folder gives a blaze that runs them there: blaze 0.20261105.4 for x86-64 Linux, built from its source with thirty-three patch files and two upstream commits, and with a small library (`ficlone-copy.c`) that lets it write its files on ext4 and tmpfs.
The patches fix a fault of blaze's store in a home that is used again, a fault of its store key for derived `Clone` code over a projected field, faults of blaze's proc macro host, its wasm code generator, its name resolution, its syntax ids and a lint, which stopped the check of real workspaces, a fault of its x86-64 argument ABI, a fault of its rustc stand-in's answers and a fault of its daemon when a job's front-end write runs on the loop's turn ("The patches").
Its `blaze` also picks a home that blaze accepts inside a sandbox that maps only the user ("In a sandbox that maps only the user").
`blaze.nix` builds it with Nix.
`check.sh` checks it against cargo, and `sandbox-check.sh` checks it in such sandboxes.
`ort-binaries.nix` gives the build script of `ort-sys` its ONNX Runtime without a download ("ONNX Runtime for ort-sys").

## Rust edit diagnostics beside the seatbelt build

`hooks/lsp-diagnostics.sh` uses `blaze check` first. If the x86-64 host cannot compile a native macro or build script and the edited file has no diagnostic, the hook can use `blaze-x86-check`.
This is the official 0.20261105.4 binary with the copy library, not the source build with the patches in this folder. It runs macros as WebAssembly. It does not replace `blaze`.
The hook uses `--frozen` and reads only primary errors for the edited file, not the compiler's summary or secondary spans. Dependencies must already be available.
The second check shares the original start time. Its default deadline is 27 seconds from that start. `LSP_DIAGNOSTICS_TIMEOUT` and `LSP_DIAGNOSTICS_TOTAL_TIMEOUT` still apply.

To install on the x86-64 worker, run from the project root with `~/.local/bin` on PATH:

```sh
mkdir -p ~/.local/share ~/.local/bin
nix build --impure --out-link ~/.local/share/blaze-x86-check --expr '
  let pkgs = (builtins.getFlake "nixpkgs").legacyPackages.x86_64-linux;
  in (import ./blaze-x86_64-linux/blaze.nix { inherit pkgs; }).diagnostics'
ln -s ../share/blaze-x86-check/bin/blaze-x86-check ~/.local/bin/blaze-x86-check
```

Initialize the standard library outside the hook. An empty store can take over 30 seconds, so the first edit would time out silently.
The wrapper defaults to 22 workers (`BLAZE_CORES`). Its separate store lives in `$XDG_RUNTIME_DIR/blaze-x86-check` on tmpfs.
In a sandbox that maps only the user, the hook sets `XDG_RUNTIME_DIR` to `/blaze-x86-runtime`, in the sandbox's own root, so blaze accepts its daemon's folder (see “In a sandbox that maps only the user”).
It stops its own daemon after each check. Leaving it running can stop the next native check from locking memory (see “What it costs”). A concurrent check skips a busy companion.
Save a copy of the initialized store before checking any user project. When the RAM store is empty after a restart, the wrapper restores that copy.

```sh
(
  work=$(mktemp -d) || exit 1
  trap 'rm -rf "$work"' EXIT
  cp -R blaze-seatbelt/fixture "$work/fixture" &&
    cd "$work/fixture" && blaze-x86-check check --offline
) && cp -a "$XDG_RUNTIME_DIR/blaze-x86-check" "${XDG_CACHE_HOME:-$HOME/.cache}/blaze-x86-check-0.20261105.4"
test/with-go.sh bun test --timeout 35000 test/lsp-diagnostics.test.mjs -t 'checks a crate that uses a macro'
```

To update, check the archive hash in `passthru.diagnostics` when changing the version. Repeat `nix build` and the test. For a new version start with an empty RAM store and make a new copy under that version.
To undo, remove the two `blaze-x86-check` links. The hook then uses only the original compiler. Once the last check ends, its RAM store and saved copy can also go.

## Why not 0.20261202.1 or a newer release

- Blaze 0.20261202.1 has only an arm64 code generator.
  It compiles each build script and proc macro to arm64 code and runs it in its own process, with no rustc fallback (`crates/blaze-cli/src/native_module_compile.rs`, `host_platform`).
  A small patch cannot change this.
- No release after 0.20261122.0 has an x86-64 Linux archive, up to 0.20261208.0.
  Blaze's main branch has an x86-64 back end, but no release has it yet.
  Upstream issues [#3407](https://github.com/indexable-inc/blaze/issues/3407) and [#3781](https://github.com/indexable-inc/blaze/issues/3781) ask for one.
- The x86-64 Linux archive of 0.20261122.0 has only the `blaze` program, without its toolchain, so `blaze check`, `test` and `run` fail out of the box.
- The arm64 Linux release does not run under `qemu-aarch64` (user mode): blaze needs io_uring, and qemu answers `ENOSYS`.

Blaze 0.20261105.4 is the newest x86-64 Linux release with a complete toolchain.
It has an x86-64 code generator, and it runs build scripts and proc macros.
It does not have the faults that `blaze-seatbelt/` patches in 0.20261202.1: `serde-fixture/` passes, and so do the edits to `fixture/` that `blaze-seatbelt/build.sh` makes, after which app's build script runs again.
There is no macOS seatbelt on Linux.

## The patches

`blaze.nix` applies thirty-three patch files and upstream's commits `a33cfd177` and `6e0fb7779` to its source.
Each patch file starts with what it fixes.
The table lists 28 patches, including the daemon's front-end cache limit, the watch walk off the loop, chunked writes above 2 GiB, the wasm macro session's kept heap and mutable globals, and the x86-64 AES keygenassist instruction. See also "What the patches change" and "Repeated read-only data, and a build id".
`wasm-values-share-locals.patch` changes `Cargo.lock`, so `blaze.nix` applies it as a cargo patch (`cargoPatches`), before the others.
`macro-reads-workspace-root.patch` changes lines that `looks-outside-macro-package.patch` changes, so it comes after it.
The others apply in any order. Commit `a33cfd177` and `wasm-macro-fuel.patch` change separate parts of `wasm/host.rs`.
`wasm-macro-heap-state.patch` changes lines that commit `a33cfd177` and `wasm-macro-fuel.patch` change, so it comes after them.
`keep-one-front-end.patch` and `front-end-writes-off-the-loop.patch` change separate parts of `serve/job.rs` and `serve/tests.rs`.

| Patch | Without it | Its failing check |
| --- | --- | --- |
| `host-features-for-wasm-macros.patch` | A proc macro that needs a dependency only on `wasm32-wasip1` stops the load. | `crates/wasi-under-macro`, and a test in blaze's `blaze-units` |
| `no-std-wasm-macro-glue.patch` | A `#![no_std]` proc-macro crate does not compile. | `crates/no-std-macro` |
| `ident-pattern-import-use.patch` | An import that only a pattern names is called unused. | a test in blaze's `blaze-diagnostics` |
| `woken-module-logs.patch` | A module that another crate's macro declares can make the daemon panic. | a test in blaze's `hir-def` |
| `looks-outside-macro-package.patch` | A proc macro that looks for a file outside its crate, where nothing is, or canonicalizes a path in its crate, stops. | `crates/xml-beside-macro`, and two tests in blaze's `blaze-macro-eval` |
| `long-fn-bodies-first.patch` | A file with many short fn bodies and then a long one can make the daemon panic. | a test in blaze's `span` |
| `wasm-macro-fuel.patch` | A proc macro that spends more than 2^34 units of fuel, as gpui's `derive_inspector_reflection` does, stops. | a test in blaze's `blaze-macro-eval` |
| `wasm-macro-heap-state.patch` | A macro whose static holds an address of its heap repeats all earlier calls of its session, so time grows with the square of the call count. | a test in blaze's `blaze-macro-eval` |
| `wasm-values-share-locals.patch` | A proc macro with a function of more than 50,000 values, as sha2's in `rust-embed`'s derive, does not compile. | `crates/embed-workspace-assets`, and three tests in blaze's `hir-ty-codegen` |
| `macro-reads-workspace-root.patch` | A proc macro of a workspace member that reads the workspace's files outside its crate, as `rust-embed`'s derive does, stops. | `crates/embed-workspace-assets`, and two tests in blaze's `blaze-macro-eval` |
| `harness-false-is-no-test.patch` | A `harness = false` test target gets `cfg(test)` and a harness, and stops. | `crates/app-test-targets`, and a test in blaze's `blaze-lower` |
| `fork-server-names-std-macros.patch` | A crate with its own `eprintln!` at its root has its library test stop in blaze's fork server. | `crates/app-test-targets` |
| `compile-env-has-cargo.patch` | `env!("CARGO")` does not compile when the shell has no `CARGO`. | `crates/app-test-targets` |
| `extend-32-bit-arguments.patch` | A 32-bit integer argument can reach a C function with the old bytes above its low 32 bits, so glibc's `mprotect` returns `EINVAL` for a corosensei stack. | `crates/corosensei-stack` |
| `stop-guard-counts-working.patch` | The stop guard ends a daemon as stalled at its bound while its workers are inside a long job, such as codegen or a wasm macro expansion. | a test in blaze's `blaze-cargo` |
| `watchdog-query-work.patch` | A daemon verifying restored memos or ending the items of a `run_all` loop completes no counted query, so its watchdog ends it as stalled while its workers run. | tests in blaze's `blaze-profile` and `blaze-query` |
| `watch-walk-off-loop.patch` | An inotify watch walks its whole tree on the ring's loop thread, so a large watch tree such as 80,801 directories stalls the daemon past its 600 second bound. | the scratch-daemon watch tree test |
| `write-image-in-chunks.patch` | A whole-file write above Linux `MAX_RW_COUNT` (2,147,479,552 bytes) is capped by the kernel without breaking `IOSQE_IO_LINK`, so the linked rename replaces the target with a truncated file and round 2 fails `OP_RENAMEAT` with `ENOENT`. | `a_linked_write_above_two_gib_writes_whole` in `crates/blaze-core/src/uring.rs` and `write_chunks_cap_sqes_and_reject_oversized_completions` in `crates/blaze-core/src/uring/files.rs` |
| `answer-target-features.patch` | A build script that asks `rustc --print target-features`, as cpufeatures 0.3.2's does, stops: blaze has no answer. | `crates/cpufeatures`, and a test in blaze's `blaze-units` |
| `front-end-writes-off-the-loop.patch` | A job's front-end write runs on the loop inside a maintainer's nested `run_all`, so the loop stops polling its driver and turning: other jobs park and never end, and build-script children stay unreaped. | a test in blaze's `blaze-cargo` and the codex-gpui check |
| `keep-one-front-end.patch` | The daemon keeps one idle compiler front end per checkout until a task waits for memory. | `serve::tests::only_the_last_checkout_keeps_a_front_end` in `blaze-cargo` |
| `git-checkout-fetched-once.patch` | A workspace that locks two packages from one git checkout, as codex-gpui does for zed, proptest and xim-rs, asks for that checkout twice in one load batch; the daemon stops the job as a loop. | `a_git_source_of_many_locked_packages_is_fetched_once` in blaze's `blaze-units` |
| `local-symlink-target-outside.patch` | A path dependency read where it is on the disk holds a symlink whose target is outside its directory, as `zed/crates/gpui_shared_string/LICENSE-APACHE` points to `../../LICENSE-APACHE`; lower stops with "under no mount of the build". | `a_local_directory_reads_a_symlink_whose_target_is_outside_it` in blaze's `blaze-cargo` |
| `proc-macro-cwd-workspace-root.patch` | The standard library's packages are members of its own workspace and sort before the build's, so a workspace member's proc macro runs in `/rustc/.../library` instead of the build's workspace root and `rust-embed`'s derive still stops at `../../assets`. | `the_builds_workspace_root_is_never_a_standard_library_package` in blaze's `blaze-lower` |
| `numeric-slice-relocation.patch` | A reference to a slice of numbers, as `rust-embed`'s asset table holds many megabytes of bytes, marks every element separately, and the codegen walk spends hours in `refuse_ids_left`'s range lookup. | a build of codex-gpui's `theme` and `parity` |
| `vtable-shim-declaration-table.patch` | A vtable shim names its trait method's declaration, which the build's items do not hold, and the link stops with "1 span tables named by the code are of no body or declaration of the build's 43673 items". | a build of codex-gpui's `parity` |
| `closed-projection-type-form.patch` | Two structs whose fields project different associated types, as `bitflags` 2.13.2's public types do over `u32` and `u8`, give their derived `Clone::clone` methods one store key, and the build stops with "put two values under one store key ... (rule 18)". | `crates/derived-clone-projection`, and a test in blaze's `blaze-items` |
| `aeskeygenassist.patch` | A crate that calls the x86-64 AES key schedule intrinsic fails at `x86.aesni.aeskeygenassist`, so `aes` and every crate that uses it fail to build. | the `aes-fips-551d` FIPS-197 AES-128 and AES-256 key and cipher tests |

Blaze 0.20261105.4 builds each proc macro and its dependencies for `wasm32-wasip1`, and runs them in its own wasm host.
These patches fix faults that stopped the check of real workspaces.
The last three of the wasm and test-target patches fix faults in the test targets of codex-gpui's crate `app`, which blaze compiles itself, with no wasm.

### One idle front end per daemon

After a successful store, Blaze keeps the front end and its checkout ID in one slot.
The next build of that checkout can take it. Storing a different checkout replaces it.
Returning to the first checkout then costs a fresh lowering, but the build can still read its saved results.
Memory pressure can clear the slot. The limit does not apply to active jobs or cap total daemon memory.

### A git checkout fetched once

A Cargo workspace can lock several packages from one git repository: codex-gpui locks eighteen from zed, two from proptest and three from xim-rs.
`blaze-units/src/load/resolve.rs` located every locked package and queued its own `Fetch` for each one that was not yet mounted, so one batch held several fetches with the same `at` (the repository's checkout directory).
The daemon refuses a second fetch at a path it already mounted, so it ended the job with "the load asked for ... again after it was fetched and mounted at" (upstream indexable-inc/blaze#2186).
The patch keeps the first fetch at each `at` and drops the others.
`a_git_source_of_many_locked_packages_is_fetched_once` in `crates/blaze-units/src/load/tests.rs` loads a workspace with two locked packages from one git URL and asserts one fetch, its commit and its checkout path.

### A symlink out of a local directory

A path dependency outside the checkout, read where it is on the disk, is mounted as a root of its own at its directory.
A crate in a repository subdirectory can hold a relative symlink to a file at the repository root: zed's `crates/gpui_shared_string/LICENSE-APACHE` points to `../../LICENSE-APACHE`.
A git checkout mounts the whole repository, so the target stays under its mount; a path dependency that names one crate directory mounts only that directory, so the link leads outside every mount and lower stops with "`...` is under no mount of the build".
The patch reads a symlink whose target leaves the directory as its target would be on the disk: a file's bytes at the link's path, or a directory's tree under it.
A symlink whose target stays inside the directory is kept a symlink.
When it copied any target from outside, the mount records no watch directory (`watched: None`) so the next job reads it again even if the target changed without touching the directory.
`a_local_directory_reads_a_symlink_whose_target_is_outside_it` in `crates/blaze-cargo/src/serve/fetch/tests.rs` reads a crate directory with one link out to a licence file and one inside it, and asserts the first is a regular file with the target's bytes, the second stays a symlink and the watch is `None`.

### A numeric slice in a constant

A reference to a slice of numbers in a constant walked each element separately, so `walk_allocation` added one number range for every byte of the slice to `MemoryMap::numbers`.
`refuse_ids_left` then looked a word up by scanning those ranges from the start, once per 64-bit word: codex-gpui's `theme` crate embeds 27 MB of assets across 942 files through `rust-embed`, and the quadratic scan turned codegen of one static into an hour-long walk.
The patch marks the whole numeric slice as one range, as the array branch already does, and skips the per-element walk for a raw numeric slice.
It was found from the profile of the stalled `blaze build -p parity` job, whose busy worker was in `hir_ty_codegen` relocating the static of `theme v0.1.5 (lib)`.

### A vtable shim's declaration

A vtable shim for a method that tracks its caller names the declaration table of the trait method, because the trait declaration does not pass the caller's place to the shim.
The build's items hold the implementing method and not the trait method, so the link inputs had no table for that anchor.
The link stopped with "1 span tables named by the code are of no body or declaration of the build's 43673 items, among them 562cad350520, named by a position in the function InstanceKey(02bf07950ebb) `{vtable}`".
The patch adds the trait method that each implementation method implements to the declarations whose tables the link inputs name.
`a_vtable_shims_declared_method_has_its_table` in `crates/hir-ty-codegen/v2/linked/tests.rs` names a trait method's declaration in a vtable function while the build's items hold only the implementing method, and asserts the link inputs include that table.

### A derived Clone over a projected field

`bitflags!` 2.13.2 declares its public type with a field whose type is the associated type `<T as PublicFlags>::Internal`.
Two such types whose impls set `Internal` to `u32` and `u8` have `Clone` impls that derive from fields of different types and layouts.
A type form spelled each field's projection as its trait item and arguments, and the argument named the struct itself; hashing the two small cycles gave one hash, so the structs' interfaces and their derived `Clone::clone` code hashes were the same even though the impls set `Internal` to `u32` and `u8`.
The methods then shared one template store key while their code and unwind data differed, and the build stopped with "put two values under one store key ... a Code value of content ... (rule 18)".
The patch makes a non-leak-free type form normalize a type whose aliases are all closed trait associated-type projections, with no inference variables, errors, bound variables or const aliases: it asks the next trait solver in the crate of the type's ADTs first and then the projection's crate, and spells the normalized type when every alias resolves.
`derived_clones_of_projected_fields_get_their_own_codes` in `crates/blaze-items/src/tests/hashes.rs` derives `Clone` for two structs with fields `<P as Flags>::Internal` and `<D as Flags>::Internal` whose impls resolve them to `u32` and `u8`, and asserts the two interfaces, layouts and derived `clone` codes differ.
`crates/derived-clone-projection` has three `bitflags!` types over `u32` and `u8` and their `Clone` derives; without the patch, blaze refuses its build with the same store-key collision.

### The x86-64 AES keygenassist instruction

`core::arch::x86_64::_mm_aeskeygenassist_si128` lowers to LLVM intrinsic `x86.aesni.aeskeygenassist`.
Blaze lowered no instruction for it, so a crate that calls it, such as `aes`, failed after the front end said the fault was blaze's.
The patch lowers `x86.aesni.aeskeygenassist` to `aeskeygenassist xmm0, xmm0, {imm}`: its first argument is the 16-byte vector in `xmm0`, the second is the immediate byte from the constant argument, the result is `xmm0`, and it clobbers no other register.
The FIPS-197 key tests run the AES-128 and AES-256 key schedules with `_mm_aeskeygenassist_si128` against the hardware instruction, check every round key and both ciphertexts (`69c4e0d86a7b0430d8cdb78070b4c55a` and `8ea2b7ca516745bfeafc49904b496089`).

### The stop guard and the stall watchdog

Two runs of `check.sh` ended their daemon with exit status 76 (`LOOP_STALLED`): the daemon's
stop guard (`crates/blaze-cargo/src/serve/stop.rs`) reported no progress for its bound.
The two runs were different faults.

In the v4 run the work was real: the guard ended the daemon 180 s into codegen of
`rust_embed_impl` and a wasm macro expansion, with every worker inside a job and no job or
query ending meanwhile.
Both watchdogs of the guard built `Progress` with `working: 0`, while the daemon's own
watchdog counts a look that found `blaze_graph::pool::Pool::working() > 0` or a live run of
user code as progress.
`stop-guard-counts-working.patch` makes both watchdogs keep that count, as `Daemon::watch`
does, so a turn that has not ended while the workers compile, expand a macro or run user
code is no stall.
With nothing inside any job the count stands still and the guard still ends a stopped daemon
at its bound.
Its test `serve::stop::tests::a_loop_stuck_in_a_turn_with_a_worker_inside_its_job_is_no_stall`
starts a worker inside a job that never returns while the loop's turns stop and checks that
the guard reaches no bound.

`watchdog-query-work.patch` is upstream commit `f7a58794e`, applied as a file: a memo that the
claim-free verification marked current and an item of a loop over the pool (`par_for_each`)
that ran to its end now count as query work ended (`blaze_query::db::completed`), so a
daemon that verifies restored memos or runs a loop's items is not ended as stalled.

#### The watch walk off the loop

An inotify watch walks every directory of its tree to add one watch per directory.
That walk ran on the ring's loop thread, and a directory made in a watched tree was walked there too on its next grow.
A watch of a large tree, such as the scratch test's 80,801 directories, held the loop inside that walk past the 600 second stall bound and the daemon stopped itself with `LOOP_STALLED`.
`watch-walk-off-loop.patch` runs those walks on a `Walker` thread off the ring, parks events for directories the walk has not yet merged, and answers a flush only after the grows are in place.

#### The v5 nested `run_all` deadlock

The v5 run (`--stall-bound 600`) is not a counting fault: the daemon really stood still.
The loop thread spent its whole last turn inside `maintainer reads` (the write of
"proc macros loaded and build scripts' runs applied"), inside `Db::run_all` of
`crates/base-db/src/maintain.rs` waiting on scope 107.
Its one live job, `nameres crate ash`, was parked on counter 20, the nested `run_all` of
`crates/hir-def/src/nameres/batch.rs`, while all 94 workers reported `worker idle`; the
history thread was stuck in profile flush for 1277 s, and 31 build-script children were
unreaped, some already exited.
Those children are reaped and their completions handed on only as the loop polls its driver
(`blaze_core::process`), which it cannot do while it is inside a turn.
The scheduler's stall check did not end the waits, because a wait on what a driver claimed (a
build script's run, a file read) is never called stuck (`Graph::stuck`), and the loop's
per-turn still detector (`serve/still.rs`) cannot run while the loop is inside the turn.

The fix for this class is the design of upstream commit `9433f99c0`: a front-end write no
longer runs on the loop but as a task of the job (`Does::Write`, `Writing::Away`,
`AfterWrite`), so the loop keeps polling its driver and turning while the write's scope runs,
reaping build-script children and handing on what completed. `front-end-writes-off-the-loop.patch`
backports that design onto this tag: a job's writer moves to a plane task holding it
(`Writing::Away`), what the loop is asked of the writer meanwhile is kept and handed back as
its task ends, and the loop applies no write itself. Tasks the loop holds while the writer is
away give back their thread and memory at the plane (`Plane::park`) until the write's result
returns, so held tasks cannot fill the pool the write task runs on; they are resumed and posted
then, or refused with the failure. The loop's stillness check no longer
counts a waiting write as movement: a write that waits past `WRITE_STILL_FOR` (10 s) for
readers that nothing moves is `Why::WriteWaits`, and fails the build naming the write's
readers and the tasks it holds instead of hanging. `ExpansionCounts`
(`blaze_macro_eval::expansion_counts`) reports the live expansion threads, those idle, queued
and asking on `macro.thread.replied`, so a stall in a macro expansion shows whether its threads
run or wait for their jobs.
The other candidates checked against this tag do not reach the fault:
`5d0f3b1a3` and `1b11bc8b2` fix cycles of rows that span tasks and leave a cycle through a
loop's scope giving way as before; `8160c3a98` wakes a driven worker's driving thread, not
a daemon pool worker; `2d12274ed` makes named lock waits visible; `0d139157f` runs small par
loops on the calling thread.
`stop-guard-counts-working.patch` lets the guard name the frozen turn at its bound instead of
ending a long real turn, but it does not break the deadlock.

#### How it was checked

`nix-build` of the patched package succeeds, and the tests these patches add pass, ten runs
each: `serve::stop::tests::a_loop_stuck_in_a_turn_with_a_worker_inside_its_job_is_no_stall`,
the two `blaze-profile` watchdog tests
`workers_ending_loop_items_or_proving_memos_are_progress_and_parked_ones_stall` and
`the_oracle_catches_a_count_of_queries_under_a_flight_alone`, and the front-end-write patch's
`serve::tests::the_loop_applies_no_front_end_write_over_many_seeds`,
`serve::still::tests::a_write_held_back_by_a_parked_reader_is_still_at_its_bound` and
`serve::still::tests::a_write_that_can_apply_moves`.
Each fails against the code it guards: the stop test fails on a guard that counts no working
job, the first watchdog test on a watchdog that ignores query counts, the second on a
watchdog that never reports a stall, the loop-applies test on a loop that applies the write
itself (3 of 3 applies ran on the loop), and the still-write test on a `WRITE_STILL_FOR` of
100 s (the write reports no `WriteWaits` still at 10 s).
`blaze check --workspace --all-targets` on codex-gpui at commit `68213fc`, whose daemon ended
with exit status 76 before these patches, ends with exit status 0 in 30 minutes 2 seconds with
the final patched binary: every crate of that workspace, `gpui`, `ui` and `app` among them,
is checked, with no stall or loop-stuck notice.

#### Writes above 2 GiB

On Linux, `IORING_OP_WRITE` caps one write request at `MAX_RW_COUNT` (2,147,479,552 bytes, `0x7ffff000`) and does not break `IOSQE_IO_LINK`.
When a daemon image exceeds that size, the linked `OP_FSYNC` and `OP_RENAMEAT` run before the remaining bytes are written, replacing `db/image` with a truncated file.
`write-image-in-chunks.patch` backports the `Kind::Write` change from upstream `indexable-inc/blaze` commit `45f6c9a1` (PR #4489): it sets `MAX_WRITE_CHUNK` to `1 << 30` (1 GiB), omits `SQE_IO_LINK` and the trailing `OP_FSYNC`, `OP_RENAMEAT`, and directory `OP_FSYNC` on non-final chunks, rejects completions above `MAX_WRITE_CHUNK` or the remaining buffer length as `-libc::EIO`, and loops `phase = OPENED` until all bytes are written.
Its checks are `a_linked_write_above_two_gib_writes_whole` (a real 2,147,545,088-byte `io_uring` write over an existing file) and `write_chunks_cap_sqes_and_reject_oversized_completions` (chunk SQE limits, oversized and zero completion guards, short writes, and a 64-case seeded loop over `path_sqes` and `wrote`).

### A dependency only on the macros' platform

Without this patch, blaze stops before it builds anything when a proc macro needs a dependency only on `wasm32-wasip1`.
`const-random` 0.1.18 does: its proc macro `const-random-macro` 0.1.16 uses `getrandom` 0.2, which needs `wasi` only where `target_os = "wasi"`.
`crates/wasi-under-macro` is such a crate, and so is each workspace that turns on the `compile-time-rng` feature of `ahash` 0.8, which uses `const-random`.

```text
error: the unit graph asks for the features of `wasi v0.11.1+wasi-snapshot-preview1` built for the host (as a build dependency or under a proc macro), which the feature resolve did not activate: no package the build selects reaches it that way
```

Blaze exits 101, so it does not pass falsely.

This is why:

1. Blaze's feature resolver has one place for the host, for build scripts and proc macros alike.
   It turns on a dependency there when its platform condition holds on the host, x86-64 Linux.
2. Blaze's unit graph then adds a third platform, `wasm32-wasip1`, for the proc macros and their dependencies.
   It turns on `wasi` there, because `target_os = "wasi"` holds on that platform.
3. Each unit asks the resolver for its features, and `wasi` has none in the host's place, so blaze stops.

The patch changes one function: `platform_activated` in `crates/blaze-units/src/load/units.rs`.
In the host's place, a dependency is now on when its condition holds on the host or on the proc macros' platform.
So the resolver gives `wasi` its features, and the unit graph finds them.

A package that a build script uses and that a proc macro also uses can now get features that only the proc macros' platform asks for.
Cargo's resolver 1 does the same for every platform, so cargo builds such a package too.

The patch adds a test to `crates/blaze-units/src/graph/tests.rs`.
It puts a dependency under 14 platform conditions that crates.io packages use, in three places: on a proc macro, on a proc macro's dependency and on a build script's dependency.
Blaze must plan each of the 42 cases without an error, and must build the dependency for `wasm32-wasip1` only under a proc macro where its condition holds there, and for the host only under a build script where its condition holds on the host.
Without the patch, the 12 cases where the condition holds only on `wasm32-wasip1` under a proc macro fail with the error above.

### A `#![no_std]` proc-macro crate

Blaze adds glue code to each proc-macro crate that it builds for `wasm32-wasip1`.
The glue names `std::`, `Vec` and `::std::option::Option`.
A `#![no_std]` crate has no `std` in its paths and only core's prelude, though every proc-macro crate links std.
Without the patch, such a crate does not compile:

```text
error: `multiversion_no_op v1.0.0 (lib)` reaches 3 functions blaze could not compile
```

`multiversion_no_op` 1.0 is such a crate, and `encoding_rs` uses it.
With the patch, the glue declares `extern crate std` in each of its modules and imports what it uses of std through `self::`, which works in every edition.

### An import that only a pattern names

Blaze's `unused_imports` lint looks at the paths of the crate.
An identifier pattern, such as `Success =>` under `use Token::*` or `Data(Continue) =>` under `use self::Data::Continue`, is not a path.
Without the patch, blaze calls such an import unused.
`tungstenite` 0.28 denies `unused_imports`, so its check fails:

```text
error: unused imports: `Binary`, `Close`, `Continue`, `Ping`, `Pong`, and `Text`
```

The patch backports blaze's later fix (commits 66d72698a and 6498ba66a), which marks the import that an identifier pattern resolves through as used.
It also makes the lint look at identifier patterns, without which that fix does not run.
It adds `tungstenite`'s shape to the fix's test in `crates/blaze-diagnostics/src/tests/lints/names/imports.rs`.

### A module that another crate's macro declares

Blaze keeps each crate's name resolution and runs again only the modules that a change reaches.
A module that calls another crate's macro gets the modules that the expansion declares as its children.
When the macro's crate got its macros after the calling crate was resolved, the calling module ran again with the children it had before.
Then a new module had a name but no data, and the daemon panicked:

```text
the daemon panicked at crates/hir-def/src/nameres.rs:1010:21 on thread blaze-work-0: ModuleId not found in ModulesMap
```

`wayland-client`'s `protocol` modules come from `wayland-scanner`'s macros.
The panic stops the write in progress, and each unit behind it is not checked.
The patch backports blaze's later commit ff48052bc, which reads such a module's expansion again.
It adds a test to `crates/hir-def/src/nameres/delta/tests.rs`, with a control that panics as the daemon did.

### A look outside the crate

A proc macro may read only the folder of the crate that calls it and its `OUT_DIR`.
Without the patch, blaze stops the expansion when the macro only asks whether a path outside them exists, also when nothing is there:

```text
error: blaze can't expand attribute macro `validate`: the proc macro `validate` of `zbus_lockstep_macros`, expanding `enum ObjectRef` in `atspi_common`, reads `…/atspi-common-0.13.0/../xml` (which is `…/xml`), outside the directories a proc macro may read: its crate's CARGO_MANIFEST_DIR (`…/atspi-common-0.13.0`) and OUT_DIR (`unset`)
```

`zbus-lockstep-macros` 0.5.2 asks whether `xml/`, `XML/`, `../xml` and `../XML` exist, and reads the one it found.
`atspi-common` 0.13 has its XML in `xml/`, so the look at `../xml` stopped the check of a workspace that uses it.
With the patch, a path outside the folders where nothing is answers as missing, as the kernel answers rustc's macro.
Blaze keeps the missing path as an input of the expansion, as it does for a missing path in the folders: the expansion runs again when something is put there.

The macro then calls `canonicalize` on the folder it found.
In wasm, `canonicalize` reads the link of each folder on the way to it, from the top down, and blaze stopped the expansion at the first one:

```text
error: blaze can't expand attribute macro `validate`: the proc macro `validate` of `zbus_lockstep_macros`, expanding `struct RemoveNodeSignal` in `xml_beside_macro`, reads `…` (which is `/…`), outside the directories a proc macro may read: its crate's CARGO_MANIFEST_DIR (`/…/xml-beside-macro`) and OUT_DIR (`unset`)
```

With the patch, a look (`stat` or `readlink`) at a folder above the crate's folder says it is a folder, as the kernel says.
Blaze does not keep that look as an input, as for the look at the working folder: the folder is there while the crate is.
A read or a listing of a path outside the folders where something is still stops the expansion.

The patch adds two tests to `crates/blaze-macro-eval/src/os/tests.rs`.
In the first, a wasm macro's look at `../xml` answers missing and is kept as an input, and its open of a file outside the crate still stops.
In the second, a wasm macro's `readlink` of `/` and of a folder above the crate answers "not a link", its `stat` answers "folder", and its listing of that folder still stops.

### Many short fn bodies and then a long one

Each node in a fn body gets its id from a run of hash values, called slots, that its body takes: one slot for each 1,024 bytes of the body, from 65,536 for each file.
A body looks for a free run from the hash of the item that holds it.
Without the patch, the bodies took their runs in the order blaze found them.
gpui's `#[derive_inspector_reflection]` on its `Styled` trait writes some 6,000 short bodies and then one fn that lists all the trait's methods, some hundreds of slots long.
The short bodies are spread over all the slots, so no free run is long enough for the long body, and the daemon panicked while it resolved gpui's names:

```text
the daemon panicked at crates/span/src/ast_id.rs:1238:5 on thread blaze-work-0: the fn bodies of one file need more than 65536 slots to number their nodes
```

The panic showed only after `wasm-macro-fuel.patch` let the macro run to its end.
With the patch, the longest bodies take their runs first, and bodies of one length take them in the order they start in the file.
The patch adds a test to `crates/span/src/ast_id.rs` that maps a file in the shape of gpui's expansion.

### A macro that spends much fuel

Blaze gives each run of a wasm proc macro a budget of fuel, about one unit for each wasm instruction, and stops a macro that spends all of it as one that may loop forever.
gpui's `#[derive_inspector_reflection]` expands all the style macros of its `Styled` trait, some 3,200 methods, and parses them.
In a check of a workspace that uses gpui, it spent 29,408,359,019 units in 10.5 seconds, 1.7 times the budget of 2^34:

```text
error: blaze can't expand this macro: the proc macro `derive_inspector_reflection` of `gpui_macros`, expanding `trait Styled` in `gpui`, ran out of its 17179869184 units of fuel in its wasm module: it may loop forever
```

gpui and the 261 units behind it were not checked.
With the patch, the budget is 2^36, 2.3 times what gpui's macro spends.
At the pace of gpui's macro, a macro that loops forever now stops after about 25 seconds, not 6.
The patch adds a test to `crates/blaze-macro-eval/src/wasm/engine.rs` that runs a module that spends as much as gpui's macro, under the budget.

### Many values in one wasm function

Blaze 0.20261105.4 compiles each function of a proc macro to wasm with its own code generator.
Without the patch, it gave each value of a function a wasm local of its own.
`rust-embed`'s derive hashes each file that it embeds with sha2, and sha2's `compress_block` has more values than the 50,000 locals that a wasm function can have.
Wasmtime refused the derive's module:

```text
error: blaze can't expand derive macro `rust_embed::RustEmbed`: the proc-macro crate `rust_embed_impl` (Crate(Id(76438))): the wasm module of the proc-macro crate `rust_embed_impl` does not compile: failed to compile: wasm[0]::function[945]::sha2::sha256::soft::unroll::compress_block: WebAssembly translation error: Invalid input WebAssembly code at offset 565442: too many locals: locals exceed maximum
```

In a check of a workspace with such a derive, its crate and the 246 units behind it were not checked.
The patch backports blaze's later commits ce85d4fed, 416c87996 and 4f47df5e9.
With it, a value that no other block reads gives its local back after its last read, and the next value of its kind takes it.
A value that another block reads, and a block's parameter, always get a new local.
Blaze writes the blocks in the order they are laid out, not in the order they run, so a local that was given back can be written again between the write and the read of such a value.
Without that part, commit 4f47df5e9, the derive's module compiled but trapped:

```text
the proc macro `RustEmbed` of `rust_embed_impl`, expanding `struct Assets` in `embed_workspace_assets`, trapped in its wasm module: ... alloc::raw_vec::capacity_overflow ... memory fault at wasm address 0xffffffe0 in linear memory of size 0x130000: wasm trap: out of bounds memory access
```

The commits apply unchanged; only their tests call `lower` with this release's `Calls` argument.
The tests, in `crates/hir-ty-codegen/wasm.rs`, run lowered functions in Wasmtime against a model: a block with more values than a wasm function has locals, a loop, and a function laid out against the order it runs in.
Their controls give each value a local of its own, which Wasmtime refuses, and give a value read across blocks a local given back, which gives a wrong sum.

### A read in the workspace

Cargo runs rustc for a workspace member in the workspace's root folder, and a proc macro there can read the workspace's files.
`rust-embed`'s derive with `#[folder = "../../assets"]` lists, reads and hashes each file of a folder outside its crate.
Without the patch, blaze stopped the expansion at that folder (here, the fixture `crates/embed-workspace-assets` in a folder `/work`):

```text
the proc macro `RustEmbed` of `rust_embed_impl`, expanding `struct Assets` in `embed_workspace_assets`, reads `work/embed-workspace-assets/app/../assets` (which is `/work/embed-workspace-assets/assets`), outside the directories a proc macro may read: its crate's CARGO_MANIFEST_DIR (`/work/embed-workspace-assets/app`) and OUT_DIR (`unset`)
```

With the patch, a proc macro may also read below the folder it runs in.
For a workspace member, that is the workspace's root.
For another crate, that is the crate's own folder, which it may read already.
A build script sees the workspace too ("Build scripts and proc macros run in a sandbox" in blaze's `docs/cargo.md`).
Blaze keeps each file that the macro read and each folder that it listed as an input of the expansion, so the expansion runs again when one of them changes.
It keeps the result for this checkout only, as for each expansion that reads outside its crate.
A path above the folder the macro runs in still stops the expansion.

The patch changes a test in `crates/blaze-macro-eval/src/os/tests.rs` and adds one.
In the changed test, a macro that runs in the workspace's root reads a file there and lists the folder, and blaze keeps both as inputs.
A file above that folder is still refused.
The added test opens each relative path of up to four names, 41,370 paths, in a workspace with links out of it and back in, and a folder beside it whose name starts with the workspace's name.
A path that leads into the package, OUT_DIR or the workspace's root opens; each other path to a file or folder is refused.
`fs::canonicalize` gives the expected answer for each path.

The standard library's packages are members of its own workspace, mounted beside the build's; that workspace has members with no unit of their own, and their package ids sort before the build's.
`crates::root` took its workspace root from the first member package, which was a standard library package, so every member's proc macro ran in `/rustc/<commit>/library` instead of the build's workspace root, and `#[derive(RustEmbed)]` in codex-gpui still stopped at `../../assets`.
`proc-macro-cwd-workspace-root.patch` takes the build's workspace root from a member outside the standard library's tree and gives a package in that tree its own package directory.
`the_builds_workspace_root_is_never_a_standard_library_package` in `crates/blaze-lower/src/tests.rs` marks a standard library package with a unit and one without as members of its workspace and asserts that workspace members run in `/w` and the standard library crate in its own directory.

### A test with its own `main`

Cargo builds a test target with `--test` only when it is in libtest's harness.
A `[[test]]` with `harness = false` is a program with its own `main`, and has no `cfg(test)`.
Blaze gave it `cfg(test)` and tried to add its harness to the root.
codex-gpui's app has such a target, `tests/flows.rs`, and its check stopped:

```text
error: blaze could not make this unit: applying the harness of flows of path+file:///.../crates/app#0.1.5: it failed at `flows` (test check for the host) of app v0.1.5: the root of `flows` (test check for the host) of app v0.1.5 can't have a module appended: FileId(27328) is not an alias
```

With `harness-false-is-no-test.patch`, blaze compiles a unit as a test only when its target has the harness.
The root of a `harness = false` target is then the file on disk, as for a binary.
The patch adds a test to `crates/blaze-lower/src/tests.rs`: a library test unit with `harness = false` has no `cfg(test)`, and its root is no alias.

A second fault then showed.
When `blaze test` and `blaze test --test flows` ran one after the other in one home, the second link of `flows` stopped:

```text
error: linking `.../flows-61938fca5d6ddc5e`: staging the change: linking: the function `flows::main` (InstanceKey(be68c4537d52)) is removed with nothing put in its slot, and the GOT cell of the function `flows::main` ... in the image `flows-61938fca5d6ddc5e` still calls it
```

The same command twice passed, and so did two binaries of one crate linked in turns.
Upstream fixed this after the release, in commit [`6e0fb7779`](https://github.com/indexable-inc/blaze/commit/6e0fb7779872db1698787c940866108c3ffa3699).
When a relink removes a function whose address was taken through its slot, its GOT cells and PLT stub now go with it.
`blaze.nix` downloads that commit by its hash and applies its changes to `crates/`.
`check.sh` runs `test` and then `test --test flows` on `crates/app-test-targets` in one home.

### A crate's own `eprintln!`

Blaze adds its fork server to the root of each test crate.
The server called `eprintln!`, `format!`, `vec!` and `write!` by their bare names.
A crate that defines its own `eprintln!` at its root gave the server that macro.
codex-gpui's app has such a macro, which calls its own module `logging`, and its library test stopped with 8 errors:

```text
error[E0433]: cannot find module or crate `logging` in this scope
```

With `fork-server-names-std-macros.patch`, the server calls `std::eprintln!`, `std::format!`, `std::vec!` and `std::write!`.

### A test that reads `CARGO`

Cargo sets `CARGO` to its own path for each rustc that it starts, so `env!("CARGO")` compiles in each crate.
Blaze passed on only the shell's environment, and codex-gpui's app's tests stopped:

```text
error: environment variable `CARGO` not defined at compile time
```

With `compile-env-has-cargo.patch`, the command sets `CARGO` to blaze's own path for the daemon, and replaces a value from the shell.

`crates/app-test-targets` holds all three faults: a library with its own `eprintln!` and module `logging`, a `harness = false` test `flows`, and a test `cargo_program` that reads `env!("CARGO")`.
Without the three patches, `blaze check --all-targets` and `blaze test` stop there with exit 101; with them, both pass.

### The upper half of a 32-bit argument

Blaze's stencil backend keeps each value in an eight-byte slot.
A 32-bit integer writes only its low four bytes, so the four bytes above them hold whatever the slot held before.
When a call signature asks for no extension, the stencil backend moves all eight bytes of the slot to the argument register, and the upper half of a 32-bit argument is that old data.
`AbiScalar::param` extended only integers narrower than 32 bits.

`corosensei` 0.3.4's `DefaultStack::new(16 << 20)` calls libc's `mprotect` with `prot` 3.
glibc passes the `int prot` on to the kernel in the whole register, and the kernel reads it as an `unsigned long`.
With `0x627f00000000` in the upper half, the kernel returned `EINVAL`:

```text
error: a 16 MiB stack: Invalid argument (os error 22)
```

With `extend-32-bit-arguments.patch`, `AbiScalar::param` extends every integer narrower than a word: a signed integer sign-extends and an unsigned one zero-extends.
Both the stencil and Cranelift call code apply the extension.
`crates/corosensei-stack` runs `DefaultStack::new(16 << 20)` and checks that it succeeds; `check.sh` compares its output and test with cargo's.

### A build script asks for the target's features

cpufeatures 0.3.2's build script asks the rustc that Cargo names for the target's features:

```text
rustc --print target-features --target x86_64-unknown-linux-gnu
```

It reads the names of rustc's first section, until the first blank line.
Blaze's rustc stand-in had no answer to that question, and the build stopped.

With `answer-target-features.patch`, blaze answers `--print target-features` with what the pinned rustc printed for the target, recorded in `rustc.json` by `harness/answers.py` as the rest of the target data is.
The patch adds the print to `crates/blaze-cargo/src/answers/own.rs`, the recorded text to `crates/blaze-units/src/stdlib/rustc.json` and a function for it to `crates/blaze-units/src/stdlib/target.rs`, and a test to `crates/blaze-units/src/stdlib/tests.rs`.
`check.sh` runs `check`, `test` and `run` on `crates/cpufeatures`, which depends on cpufeatures 0.3.2.

### Repeated read-only data, and a build id

`blaze build --release -p antt` stopped in two places.

First, the code generator's dedupe stopped with `DataOrder`.
A read-only datum named another datum that had a copy after it.
`rename_data` in `crates/blaze-codegen/src/dedupe.rs` refused it, because it renamed only names that come before.
`blaze-antt-release.patch` gives such a datum the name of the copy that dedupe keeps, wherever that copy is.
Its test is `a_datum_naming_one_with_a_copy_after_it_is_renamed`.

Second, a build script that gave `cargo:rustc-link-arg=-Wl,--build-id=sha1` was refused.
The sandbox's list of link arguments (`LINK_ARGS` in `crates/blaze-cargo/src/directives.rs`) did not have it.
The linker's argument parser (`crates/blaze-link/src/args.rs`) also refused it.
The patch adds `-Wl,--build-id` and `-Wl,--build-id=sha1` to the list.
The linker takes `--build-id` and its `=sha1`, `=md5`, `=uuid` and `=fast` forms as an option it already gives.
A build id is a note in the output: it names no path and loads nothing.
Its tests are the two `--build-id` cases in `crates/blaze-link/src/args/tests.rs` and `link_args_are_the_list_and_rpaths_where_search_may_go`.

In blaze's own source, run its tests with `blaze --ignore-pin test`.
Without `--ignore-pin`, blaze runs the release that the source pins, without these patches.
The `blaze-cargo` test program does not link with this blaze: `undefined symbol blake3_hash_many_avx512`.
Blaze built without this patch, from source without it, fails there the same way.

## What the library changes

Blaze 0.20261105.4 places each file that it builds with `ioctl(FICLONE)`, which shares the blocks of a file in its store.
Only some file systems can share blocks, such as XFS and Btrfs.
On ext4 and tmpfs, every command stops with exit 101:

```text
cannot share blocks ... Operation not supported (os error 95); blaze does not copy instead
```

`ficlone-copy.c` defines `ioctl`.
When the file system refuses a `FICLONE` for one of the reasons that blaze itself treats as "cannot share" (`EOPNOTSUPP`, `EXDEV`, `EINVAL`), the library writes a copy of the bytes into the target file.
It copies only from a readable regular file into a writable regular file not opened for appending, which is what the kernel can share.
The target then has the same contents that a clone gives.
Every other call gets libc's answer unchanged, and so does a `FICLONE` that the file system accepts.

`blaze.nix` adds the library to `blaze` and `blaze-engine` as their first needed library (`patchelf --add-needed`), so its `ioctl` comes before the one in libc.
The library is not in `LD_PRELOAD`, so the build scripts, tests and programs that blaze starts do not load it.

`ficlone-copy-test.c` checks the library, and `blaze.nix` runs it each time it builds the library, so a failure stops the build.
It checks two rules:

1. When the file system refuses to share a readable regular file into a writable regular file not opened for appending, the library answers success, and the target holds exactly the source's bytes, whatever their size and whatever the target held before.
   It copies from memory files (memfd) into a memory file and into a file in the working folder, so both ways of copying run on any build machine.
   The sizes are the edges of a page and of the library's 64 KiB buffer, then 200 sizes up to 1 MiB from a fixed seed, for each target.
2. Any other refused `FICLONE` gets the same answer that the kernel gives without the library, and the target keeps its bytes.
   It tries each pair of 7 kinds of source (such as a write-only file, a pipe or a folder) and 5 kinds of target (such as a read-only file or a file opened for appending).

## What the patches change

### `keep-first-unit-record.patch`

Without this patch, blaze 0.20261105.4 can stop after edits to a crate that a build script uses, in a home that built the same sources before:

```text
error: the store holds other bytes under Key(...) than unit 0 (`app` of ...) made now, a Query value
```

Blaze exits 1, so it does not pass falsely.
With the release's own build, `check.sh` gave it in its second run in one home, after edits 8 (`dep-44`) and 10 (`dep-42`), and not in a home that started empty.
Blaze built from its source without the patch did the same.

This is why:

1. Before blaze compiles a unit, it looks in its store for the unit's record.
   The record's key covers the unit's sources and the contents of each file that a build script wrote and the unit read, such as app's `saw.rs`.
2. Blaze reads these files for the lookup before the build script runs again.
   After an edit to `mac` or `dep`, the file still holds what the build script wrote for the edit before, so the lookup finds no record, and blaze compiles the unit.
3. The compile reads the new file, so blaze files the record under the key of the new contents.
   In a home that built the same sources before, the store holds a record under that key already.
4. The two records differ only in the content key of the test program that the link made.
   Blaze makes a test program by patching the one that it made before, so the program's bytes depend on the edits before it.
5. The store keeps the first value of each key and refuses other bytes, so blaze stops.

The patch changes one function: `store` in `crates/blaze-cargo/src/serve/unit/compile.rs`.
Before blaze files a unit's record, it asks the store whether the key holds a record already.
If it does, blaze keeps that record, does not file the new one, and writes this line in its daemon's log, `v2/serve.log` in blaze's home:

```text
blaze serve: unit 0 (`app`): its record is not kept: the store holds one under ...
```

Blaze already does the same when every slot of a record's key holds other names: it does not file the record.
The record that stays was made from the same inputs, as blaze's key covers every input of a record.
The unit compiled in this command either way, and its tests run the program that it compiled, so the patch costs no time.
With the patch, `check.sh` ran 10 times in one home on a NixOS x86-64 computer, and each run passed.
Blaze wrote the line 34 times: none in the first run, 2 in the second (edits 8 and 10), and 4 in each later run.

### `macro-written-before-mod.patch`

Without this patch, `macro_rules_attribute` 0.2.3 stops with `cannot find macro this_macro_is_private in this scope`.

In Rust, a `macro_rules!` is in scope in each module that is declared after it.
Blaze gives a child module the macros that its parent has when blaze collects the `mod`.
A macro that is called by a path, such as `$crate::define! { .. }`, resolves only after blaze collected every `mod` of the crate.
So a `macro_rules!` that such a call writes was in scope in its own module, but in no child module.
`macro_rules_attribute` writes `this_macro_is_private!` in this way, and uses it in its module `nested_derive`.

With the patch, a macro call that finds nothing else looks in the modules around its own.
It takes the nearest one's latest `macro_rules!` of that name that stands before the `mod` that leads to the call.
The patch only adds this last step, so a call that found a macro before finds the same one now.
It does not find a macro whose place before the `mod` is not known, because no one file holds both.
Where a macro written this way has the name of another one in scope, or of one in std, rustc refuses the call as ambiguous (`E0659`), and blaze takes one of the two.

The patch holds a test of the rule for blaze's own test suite.
It tries a definition written directly and through one, two and three macros, at each of four places, with the modules in one file and in files of their own.

A second test moves the definition before and after the module and removes it.
It checks that the result after each edit matches a fresh run.

### `infer-f32-from-float.patch`

In `faer` 0.22.6, `matmul_imp` contains `1.0.into()` in an arm that needs an `f32`.
Blaze considers both `From<f32>` and the unstable `From<f16>` for `f32`.
It cannot choose, so it defaults the literal to `f64`, which cannot convert to `f32` with `From`.
The error affects the type check of the whole function, including its inline constants.
A build that uses `matmul_imp::<f64>` then stops at `const eval: MirLowerError(HasErrors)` even when the workspace check passed.

The patch excludes the `f16` conversion when the source is a float variable, the target is `f32` and the crate has not enabled `f32_from_f16`.
It leaves explicit input types and other traits alone.
See [Rust issue 123831](https://github.com/rust-lang/rust/issues/123831) and the note in the pinned standard library's `core/src/convert/num.rs`.

### `nested-item-impl-trait.patch`

Without this patch, a nested `fn` in an `impl` method does not resolve methods of the trait that the `impl` implements unless the trait is imported into the module.
In `faer` 0.22.6, `impl Debug for MatRef` in `src/mat/matref.rs` has a nested `fn imp` in `fmt` that calls `this.row(i).fmt(f)?`, and `src/row/rowref.rs` has the same shape.
`Debug` is named only in the `impl` header (`core::fmt::Debug`), not imported into the module, so a test that prints a matrix stops at `matref.rs:1384` with E0599: no method named `fmt` found for `RowRef`.
The `infer-f32-from-float.patch` change does not affect it: a minimal `struct S; impl core::fmt::Debug for S { fn fmt(...) { fn imp(s: &S, ...) { s.fmt(f) } imp(self, f) } }` stops the same way under blaze 0.20261105.4 without `faer` or floats.

Rust gives a nested item the trait of the `impl` that holds the body around it (rustc's `current_trait_ref`), and stops at the nearest `impl`: an item of an inner inherent or trait `impl` does not see an outer `impl`'s trait.
blaze found an `impl`'s trait only in the `impl`'s generic-parameter scope, which is in the resolver of the method itself but not of a nested item: a nested item is declared in a block module whose `BlockId` names the body that lowered the block.
The patch adds `Resolver::enclosing_impl`, which finds the nearest `impl` from the resolver's scopes, walking block modules through `BlockId::owner` and each body's container, and uses it for method resolution's `TraitsInScope` and for `record_trait_uses`.
`Resolver::try_for_each_trait_in_scope` also yields that trait at the block scope.

The patch holds a test in blaze's `hir-ty` suite, `a_nested_item_uses_the_trait_of_its_enclosing_impl`.
It infers every body in a fixture with a nested `fn` in an `impl` method, one two levels deep, and checks that no method call is unresolved.
The test `faer_matrix_debug_formats_without_importing_fmt` in `crates/macro-crates` checks the same shape by formatting a matrix for a test, and `check.sh` runs it under blaze and cargo.

### Upstream commit `a33cfd177`

Without this commit, `const-random-macro` (through `ahash` 0.8's `compile-time-rng` feature, in `crates/wasi-under-macro`) and `py_literal` 0.4.0 stop, because `const-random-macro` keeps its seed and `pest_derive` keeps a table (`pest_meta::validator::BUILTINS`) in a static from one call to the next: `left an address of its heap in the static ... which the wasm host does not do yet`.

Upstream fixed this after the release, in commit [`a33cfd177`](https://github.com/indexable-inc/blaze/commit/a33cfd177d23858db5c844aa8df0d7f09f5a7970).
`blaze.nix` downloads that commit by its hash and applies its changes to `crates/`.
Blaze then runs a macro's earlier calls again, in order, before a call that needs what they left.
That repeat makes a session's cost grow with the square of its call count: a 120-call probe
added 8.95 ms per earlier call. `wasm-macro-heap-state.patch` replaces it: after each call,
blaze keeps the instance's linear memory and mutable globals and writes them into the next fresh
instance, so earlier calls do not run again. The output stays the same and the time per call
stays flat. Its test `a_calls_linear_memory_and_mutable_globals_are_kept_for_the_next_instance`
checks the kept heap memory and allocator global.

## What it costs

- Copies take disk space that clones do not.
  After one `check.sh` run, blaze's home held 12 GB for five small crates, and 14 GB after 10 runs.
- Blaze is slower than cargo on small crates.
  On a busy 16-core machine, an edit and `blaze check` took 1.5 to 1.8 s with blaze's daemon running, and 0.1 s with cargo.
  An edit and `blaze test` took 6 to 40 s, and 0.4 s with cargo.
  The first command after the daemon starts takes about 15 s.
- Blaze starts a daemon (`blaze serve`) for each user, or for each `BLAZE_HOME`, which listens on a Unix socket, `$XDG_RUNTIME_DIR/blaze/v2.sock`.
  With `BLAZE_HOME` set, the socket is `$BLAZE_HOME/v2.sock`.
  It opens no network port.
  `blaze stop` stops it.
- Only one daemon of a user can run at a time where the locked-memory limit is the Linux default, 8 MiB (`ulimit -l` gives 8192).
  Each daemon locks 8 MiB of memory for io_uring: two rings with four 1 MiB buffers each (`DIRECT_BUFFERS` and `DIRECT_PIECE` in `crates/blaze-core/src/uring.rs`), and Linux counts locked memory for each user, not for each process.
  A second daemon, such as one with another `BLAZE_HOME`, stops with `io_uring registered buffers: Cannot allocate memory (os error 12)`, and each blaze command that needs it fails.
  A daemon that is killed, for example when its sandbox ends, can keep the locked memory for a moment after it ends.
  In 40 quick restarts where the sandbox ended right after `blaze stop` returned, 3 new daemons failed so; in 40 that waited for the daemon to end first, none failed.
  To let more daemons run, raise the user's limit, for example with `security.pam.loginLimits` (`memlock`) for login sessions and `LimitMEMLOCK` for systemd services.
  The aws-crew computers raise it to 64 MiB for `crew`, so up to eight daemons fit ([aws-crew](../aws-crew/README.md#locked-memory-for-blaze-daemons)).
- Blaze's daemon keeps what it built in memory, as a cache, up to a budget that it reads once, when it starts.
  The budget is the least of the machine's memory, the `memory.max` of each cgroup above the daemon, `BLAZE_DAEMON_MEMORY_GB` (GiB) and `RLIMIT_AS`.
  Blaze takes off what the other processes of its own cgroup hold at that moment, and 1 GiB more.
  The files of blaze's home on a tmpfs, such as `/dev/shm`, count as the other processes' memory: its standard library alone is about 1.1 GiB.
  With no limit on a machine with 123 GiB, the budget was 120.75 GiB.
  Then, when the edits of `blaze-seatbelt/build.sh` ran in a new copy of `fixture/` for each of 8 edit orders, the daemon grew from 5.5 GiB to 47.8 GiB resident, and its home to 36 GB.
  The budget does not cap resident memory: with budgets of 0.6, 1.6 and 5.4 GiB, the daemon held 4.1, 6.4 and 22.5 GiB.
- A small budget makes blaze commands fail with exit 101; they do not pass falsely.
  When nothing is left, the daemon does not start: `no memory is left of the 16.00 GB of BLAZE_DAEMON_MEMORY_GB=16 less 16.44 GB others use in cgroup ...`.
  With 0.6 GiB, `blaze test` of `fixture/` stopped with `... needs 0.62 GB of memory as predicted, more than blaze may use here`; with 1.6 GiB, it passed.
  With 5.4 GiB, 8 of about 133 commands in a series of edits stopped with `the lints over every configuration are given with no task reading the front end, and one still does`; without a limit, none did.
  A command that sets `BLAZE_DAEMON_MEMORY_GB` to another value than the running daemon has, or sets it when the daemon has none, is refused until `blaze stop`.
  So do not set `BLAZE_DAEMON_MEMORY_GB` where other work shares blaze's cgroup, because that work's memory is taken off it.
  To limit blaze on a shared machine, put a memory limit (`MemoryMax`) on the cgroup of the work that runs blaze.
  Or start the command that starts the daemon in a cgroup of its own, for example with `systemd-run --user --scope -p MemoryMax=16G blaze check`.
  That does not work in a sandbox with its own process namespace, where `systemd-run --user` cannot reach the user's service manager.
- On first use in each home, blaze downloads the standard library of Rust `nightly-2026-10-27` (153 MB).
- `blaze check` can give a follow-on error that cargo does not give.
  On `crates/broken-derive`, it reports `Wrapper: Serialize` as well as `NotSerial: Serialize`, both `E0277`.

## What it cannot build

Blaze 0.20261105.4 is a prerelease, and some crates that cargo builds stop it:

- A build script that downloads fails, because blaze runs build scripts without network: `failed to lookup address information: Temporary failure in name resolution`.
  Give such a script its files before the build.
  "ONNX Runtime for ort-sys" does this for `ort-sys`.

- Formatting a `faer` 0.22.6 matrix with `Debug` stops at `UnresolvedMethod("fmt")` in `matref.rs`.
  Compare the entries directly to check a matrix product without that formatter.

- On x86-64 Linux, `catalog --help` stopped with `SIGSEGV` before `main` in a development build.
  With the `ORT_CACHE_DIR` below, `blaze run --release --locked -p catalog --bin catalog -- --help` printed the command list.
  The release binary also printed it when run directly.

- One of ten consecutive `blaze test` commands on `macro-crates` stopped with `LOOP_STALLED` before the tests ran.
  To repeat the tests without asking the daemon to build each time, run the test binary from the successful link directly.
  This checks the same build, not edits to its sources.

It also stops on a workspace that was deleted and made again at the same path while its daemon runs:

```text
error: could not find `Cargo.toml` in `...` or any parent directory
```

Blaze exits 101 on each command until `blaze stop`; then the next command, with a new daemon, builds.

## ONNX Runtime for ort-sys

The build script of `ort-sys`, which `ort` and `fastembed` use, downloads ONNX Runtime when its feature `download-binaries` is on.
It looks first in the folder that `ORT_CACHE_DIR` names, and it downloads nothing when that folder holds the files.
`ort-binaries.nix` makes that folder from the archive that the script would download, with the SHA-256 that `ort-sys` has for it.

```sh
ort=$(nix build --impure --no-link --print-out-paths --expr \
  'import ./blaze-x86_64-linux/ort-binaries.nix { pkgs = import <nixpkgs> {}; }')
ORT_CACHE_DIR=$ort blaze test --locked
```

Use the store path that Nix prints, not a symlink to it.
With a symlink under `/dev/shm`, the build script did not find the files and tried to download them.
Give `ORT_CACHE_DIR` to each blaze command that builds `ort-sys`: blaze gives a build script the environment of the command, not of its daemon.

It holds ONNX Runtime 1.31.0 for x86-64 Linux with no extra features, which `ort-sys` 2.0.0-rc.15 asks for.
When a project moves to another `ort-sys`, or turns on one of its features such as `webgpu`, take the new archive and its SHA-256 from `build/download/dist.tsv` in the source of `ort-sys`, and change them in `ort-binaries.nix`.
Until then, the build stops at the download: the folder's name is the SHA-256, so `ort-sys` does not take the files of another version.

## In a sandbox that maps only the user

Some sandboxes, such as bubblewrap run without root, put programs in a user namespace that maps only the user's own uid.
There, each folder bound in from outside that root or another user owns shows the overflow uid (65534, `nobody`).
Blaze refuses to keep its daemon's folder under such a folder:

```text
error: the daemon's directory /home/<user>/.cache/blaze/v2: /home belongs to another user, who can replace what is in it
```

The kernel shows every owner that the namespace does not map as the overflow uid, so nothing inside the sandbox can tell root from another user.
To accept the overflow uid would also accept a folder that another user owns, which is what blaze's check is for.

The sandbox's own root is different: bubblewrap makes it as a tmpfs that belongs to the user, in a mount namespace that other users cannot enter.
Blaze's own check accepts a folder in it unchanged.
So the `blaze` that `blaze.nix` builds sets `BLAZE_HOME=/blaze` when all of these are true:

- `BLAZE_HOME` is not set, or is empty.
- The user is not root.
- `/` belongs to the user, and the user can write to it.

Outside such a sandbox, `/` belongs to root, so nothing changes.
A `BLAZE_HOME` that the user sets always wins.

This costs:

- Blaze's store and build folders are in the sandbox's memory, and they go when the sandbox ends.
  A new sandbox builds everything again and downloads the standard library again.
- All programs in one sandbox share one daemon.
  A daemon in the sandbox and a daemon outside it are two daemons, so under the default locked-memory limit only one of them can run.
- When the sandbox ends while its daemon runs, the daemon is killed, and for a moment the user's next daemon can fail to start ("What it costs").
  To prevent this, run `blaze stop` and wait until the daemon has ended before the sandbox ends.
- The wrapper runs the program as `.blaze-wrapped`, so the daemon shows as `.blaze-wrapped serve`.

To run `check.sh` in such a sandbox, give it a work folder in the sandbox's root, such as `/check`.

`sandbox-check.sh` checks this with bubblewrap (`bwrap` on `PATH`, or `BWRAP` naming it) and util-linux's `waitpid`:

```sh
sh blaze-x86_64-linux/sandbox-check.sh <blaze package> <work folder>
```

1. It runs the wrapper's rule in five kinds of root, each with `BLAZE_HOME` not set, empty and set: the machine's own `/`, bubblewrap's root as the user, the same read-only, the same with the user mapped to root, and the machine's `/` bound in read-only.
   Only bubblewrap's root as the user, with no `BLAZE_HOME`, may give `/blaze`, and a `BLAZE_HOME` that is set must stay.
2. In a sandbox like the one above, with `/dev`, `/home`, `/tmp`, `/run` and `/sys` bound in, blaze without the wrapper must refuse its daemon's folder, and `blaze test` with the wrapper must pass on `serde-fixture/`.
   Then `blaze stop` must end the daemon within 60 s.

It ends with `checked: the wrapper starts blaze only in the user's own root` and exit 0, or with the failures and exit 1.

## Check it

```sh
sh blaze-x86_64-linux/check.sh <blaze program> <work folder>
```

It runs on x86-64 Linux, with `cargo` and util-linux's `waitpid` on `PATH`, and network access to crates.io and blaze's toolchain downloads.
It copies the twelve crates in `crates/` and `blaze-seatbelt/`'s `fixture/` and `serde-fixture/` into the work folder, and runs each command with blaze and with cargo:

- `check` and `test` on `serde-fixture/` (serde's derive), `crates/buildscript` (a build script that writes code, a `cfg` and an environment variable), `crates/macro-crates` (the two macro crates, and the float conversion and matrix `Debug` formatting from `faer`), `fixture/` (a workspace with a build script and a proc macro), `crates/wasi-under-macro` (a proc macro that needs `wasi` only on `wasm32-wasip1` and keeps a heap address in a static), `crates/no-std-macro` (a `#![no_std]` proc-macro crate), `crates/xml-beside-macro` (a proc macro that asks whether `../xml` exists and canonicalizes `xml/`) `crates/embed-workspace-assets` (`rust-embed`'s derive on the folder `assets/` of its workspace, outside its crate), `crates/app-test-targets` (a crate's own `eprintln!`, a `harness = false` test and a test that reads `env!("CARGO")`) `crates/corosensei-stack` (a program that maps a 16 MiB corosensei stack), `crates/cpufeatures` (a crate that depends on cpufeatures 0.3.2, whose build script asks `rustc --print target-features`) and `crates/derived-clone-projection` (three `bitflags` types whose derived `Clone` fields resolve to `u32` and `u8`), "The patches".
  Both must pass, and their tests must have the same names and results.
- `run` on `crates/buildscript`, `crates/cpufeatures`, `crates/wasi-under-macro`, `crates/no-std-macro`, `crates/xml-beside-macro`, `crates/embed-workspace-assets` and `crates/corosensei-stack`, and `run -p app` on `fixture/`.
  Both must print the same output, and `corosensei-stack` must print `ok: a 16 MiB stack`.
- `test --test flows` on `crates/app-test-targets`, after its `test` in the same home.
  Both must pass, and blaze must print the test's own line, `flows: 1 passed`.
- `run` on `crates/embed-workspace-assets` again, after an edit to `assets/hello.txt`.
  Both must print the same output, which must show the edited file.
- `check` and `test` on `crates/broken-derive` (a serde derive on a field type without `Serialize`) and `crates/broken-build-script` (a type error in the code that a build script writes).
  Both must fail with the same rustc error code.
- The edits to `fixture/` that `blaze-seatbelt/build.sh` makes, with a `blaze test` after each one: a changed bound in `dep`, six edits to the macro crate `mac`, then three edits to `dep`'s number.
  app's build script uses `mac` and `dep`, so it must run again after each edit to them.
  The test must pass while `mac` writes 42 and fail while it writes 43, with the test counts that `build.sh` expects.
- Last, it stops the daemon that it started and waits up to 180 seconds until it ends, printing how long it waited.
  It fails if the daemon outlives that wait.

Blaze runs with a home of its own in the work folder (`BLAZE_HOME`), which holds its store and its daemon's socket.
So the check does not use or stop a daemon that the user started.
But while a daemon of the same user runs, the check's daemon cannot start under the default locked-memory limit ("What it costs"), and the check fails.

It ends with `checked: blaze matches cargo on every crate` and exit 0, or with the failures and exit 1.
Blaze's home stays in the work folder from one run to the next, as a user's home does, because blaze's store fault shows only in a home that is used again ("What the patches change").
With six crates on x86-64 NixOS, the home held 15.7 GB after one run and 16.6 GB after three.
To start with an empty home, delete the work folder.
Put the work folder in memory (`/dev/shm`) where there is room for the home and the separate cargo build, and delete it afterwards.

## Install it

On NixOS, copy `blaze.nix`, `package.nix`, the thirty-two `.patch` files, `ort-binaries.nix`, `ficlone-copy.c` and `ficlone-copy-test.c` into one folder of the system configuration, for example `blaze-x86_64-linux/`, and add the package:

```nix
blaze = import ./blaze-x86_64-linux/blaze.nix { inherit pkgs; };
# ...
environment.systemPackages = [ blaze ];
```

To give each command the `ORT_CACHE_DIR` default ("ONNX Runtime for ort-sys"), import `package.nix` instead:

```nix
blaze = import ./blaze-x86_64-linux/package.nix { inherit pkgs; folder = ./blaze-x86_64-linux; };
```

Then rebuild the system.
Where other hosts of one configuration keep another copy of this folder, give this copy its own folder name and select it by host name, so a change to one copy does not rebuild the others:

```nix
blazeBase = if config.networking.hostName == "<host>" then
  import ./blaze-<copy>/package.nix { inherit pkgs; folder = ./blaze-<copy>; }
else ...;
```

Nix builds blaze from its source: its compile took 15 minutes with 4 cores, and about 7 minutes with 12 cores.
`blaze --version` then says `blaze 0.20261105.4 (e930296 2026-11-05)`, as the release's own build does.

To install it for one user without root, build it from this folder and add it to the user's Nix profile:

```sh
nix-build -o result-blaze -E 'import ./blaze-x86_64-linux/blaze.nix { pkgs = import <nixpkgs> {}; }'
nix profile add ./result-blaze
```

The profile's `bin` must come before the system's in `PATH`, as it does by default on NixOS.

`blaze.nix` builds blaze with Cargo's `release` profile, not with `dist`, the profile of blaze's releases.
Blaze builds its releases with itself, and `blaze.nix` builds blaze with rustc.
With rustc, `dist`'s thin LTO can inline a function into code in another crate.
Blaze's check for thread-locals in code that waits looks only at code that can be inlined without LTO.
A `dist` build made with rustc crashed once in its first `check.sh` run, in its allocator (`SIGSEGV` in mimalloc's `_mi_page_free_collect`, during type inference).
This was not proven to be the cause.
Blaze's own measurements give `release` 3 to 9% more time than `dist` (`docs/reports/RELEASE-BUILD.md` in blaze's source).
Leave `BLAZE_DAEMON_MEMORY_GB` unset where blaze shares a cgroup with other work ("What it costs").

## Undo it

Point the system configuration back at the blaze it used before, or remove the package, and rebuild.
To go back at once, run `nixos-rebuild switch --rollback` as root.
Then also put back the configuration from before the install, because the next rebuild uses `/etc/nixos` as it is.
Keep a copy of the system configuration from before the install for this.
For a user's profile, run `nix profile remove blaze`.
Each user's blaze home (`~/.blaze` and `~/.cache/blaze`) can then be deleted.
A home at `/blaze` in a sandbox goes when the sandbox ends.

## Update it

`blaze.nix` pins all that it builds from, so the package changes only when someone edits it:

- `version`, `commit` and `commitDate`: the release tag, and the short commit and its date that the release's own build gives `blaze --version`.
- The source's `hash` and the `cargoHash` of its crates.
- The Rust nightly, as the tag's `harness/toolchain` names it, and the `rust-overlay` commit that has it (the one in the tag's `flake.lock`).
- The LLVM build and its `sha256`, as the tag's `crates/hir-ty-codegen/llvm.json` names them for `x86_64-unknown-linux-gnu`.
- The thirty-three `.patch` files, and upstream's commits `a33cfd177` and `6e0fb7779` with the `hash` of their changes to `crates/`.

Blaze 0.20261105.4 does not install updates by itself: its `[update] mode` is `warn` unless a user sets it.
After an edit to this folder, build again and install the result as before.
On NixOS, build the new system as an unprivileged user from a copy of the configuration first, and run `check.sh` with that system's blaze.
Switch only when it passes.
A daily update job that rebuilds the system against a newer nixpkgs rebuilds blaze with it, from the same pins.
For a user's profile, run `nix profile remove blaze` and then `nix profile add ./result-blaze`.
`nix profile add` alone does not replace the old build: it stops, because both builds give `bin/blaze`.

Move to a newer release only when it builds and runs build scripts and proc macros on x86-64 Linux, and `check.sh` passes with it.
To move:

1. Set `version`, `commit` and `commitDate`, and the toolchain and LLVM pins, from the new tag.
2. Set `hash` and `cargoHash` to `pkgs.lib.fakeHash`, build, and copy each hash that Nix says it got.
3. Drop the download of `a33cfd177` or `6e0fb7779` when the new tag has that commit in its history.
4. Remove each patch that the release no longer needs ("When to retire it"). If a patch does not apply, see whether the release changed the code that it changes.
   To check `macro-written-before-mod.patch` itself, apply it to blaze's source and run `blaze --ignore-pin test -p hir-def` there.
5. Run `check.sh` three times or more with the same work folder.

Keep it out of any job that moves tools to their newest release with an x86-64 Linux archive: today that is 0.20261122.0, which has no toolchain.

## When to retire it

Retire the library when blaze copies on its own where it cannot share blocks.
To check a release, build it without the library and run `check.sh` with its work folder in `/dev/shm`.

Retire a patch when the release passes its failing check without it ("The patches"):

- `keep-first-unit-record.patch`: build the release without it and run `check.sh` three times with the same work folder.
- `keep-one-front-end.patch`: run its `blaze-cargo` test without the `job.rs` change. All eight orders of three builds across two checkouts must reuse only consecutive builds and read saved results on return.
- `host-features-for-wasm-macros.patch`: build the release without it and run `blaze test --locked` in a copy of `crates/wasi-under-macro`.
- `macro-written-before-mod.patch` and `infer-f32-from-float.patch`: build the release without them and run `check.sh`; `crates/macro-crates` must pass.
- `nested-item-impl-trait.patch`: build the release without it and run `check.sh`; `crates/macro-crates` must pass, and blaze's `hir-ty` test `a_nested_item_uses_the_trait_of_its_enclosing_impl` must pass.
- `no-std-wasm-macro-glue.patch`: the same in a copy of `crates/no-std-macro`.
- `ident-pattern-import-use.patch`: blaze's test `a_glob_import_used_by_identifier_patterns_is_used` with the patch's lines added passes without the rest of the patch.
- `woken-module-logs.patch`: the release has blaze's commit ff48052bc.
- `looks-outside-macro-package.patch`: the same as for `no-std-wasm-macro-glue.patch`, in a copy of `crates/xml-beside-macro`.
- `long-fn-bodies-first.patch`: blaze's test `a_long_body_after_many_short_ones_has_its_ids`, with the patch's lines added, passes without the rest of the patch.
- `wasm-macro-fuel.patch`: blaze's test `the_budget_runs_gpuis_inspector_expansion_to_its_end`, with the patch's lines added, passes without the rest of the patch.
- `wasm-macro-heap-state.patch`: blaze's test `a_calls_linear_memory_and_mutable_globals_are_kept_for_the_next_instance` fails without it, and a 120-call probe repeats earlier calls with a rising time per call.
- `wasm-values-share-locals.patch`: the release has blaze's commits ce85d4fed and 4f47df5e9.
- `macro-reads-workspace-root.patch`: the same as for `no-std-wasm-macro-glue.patch`, in a copy of `crates/embed-workspace-assets`, with `wasm-values-share-locals.patch` or the release's own fix.
- `harness-false-is-no-test.patch`, `fork-server-names-std-macros.patch` and `compile-env-has-cargo.patch`: build the release without the patch and run `check.sh`; `crates/app-test-targets` must pass.
- `blaze-antt-release.patch`: the release has its three tests and they pass without the rest of the patch.
- `closed-projection-type-form.patch`: build the release without it and run `check.sh`; `crates/derived-clone-projection` must pass.
- `aeskeygenassist.patch`: build the release without it and run the `aes-fips-551d` FIPS-197 tests; both must pass.

Retire each macro patch when blaze builds `crates/macro-crates` without it.
To check a release, build it without the patch and run `check.sh`.

Retire `infer-f32-from-float.patch` when the `faer_accumulation_infers_the_input_of_into` test and the catalog tests pass without it.

Retire the wrapper when blaze accepts its daemon's folder in a sandbox that maps only the user.
To check a release, build it with the wrapper and run `sandbox-check.sh` with it.
When it fails with `blaze without the wrapper started in the sandbox`, the release no longer needs the wrapper.

Retire this folder when a blaze release with the fixes in `blaze-seatbelt/` runs build scripts and proc macros on x86-64 Linux.
To check such a release, run `check.sh` with it.
Then also remove `run_older_blaze_check` from `hooks/lsp-diagnostics.sh`, which is there for this blaze's options.

## Review a diff in the current session

`git diff HEAD | ponytail-review` prints the review instructions and the diff for the calling session.
Use a small, non-sensitive diff that fits in the session's tool output.
The session reads the output and gives the findings. The command does not start a model or sign in.
An empty input returns status 2.

Build from the repository root with the worker's nixpkgs:

```sh
pkg=$(nix build --impure --no-link --print-out-paths --expr \
  '(import ./blaze-x86_64-linux/blaze.nix { pkgs = import <nixpkgs> {}; }).ponytail-review')
PATH="$pkg/bin:$PATH" bash blaze-x86_64-linux/check-ponytail.sh
```

The check compares the request with a real build script diff and checks empty input.
Complete the review in the calling session before installing with `nix profile add "$pkg"`.
For updates, rebuild and check from the latest checkout, then run `nix profile remove ponytail-review && nix profile add "$pkg"`.
To undo the install or yield to a system package, run `nix profile remove ponytail-review`.

With `blaze = import ./blaze-x86_64-linux/blaze.nix { inherit pkgs; };`, add `blaze.ponytail-review` to `environment.systemPackages`.
This attribute does not change the Blaze build. Move it before retiring this folder if the command is still in use.
