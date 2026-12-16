# runner-up

[runner-up](https://github.com/kunchenguid/runner-up) runs GitHub Actions jobs on this host, one fresh Docker container per job.
It replaced the removed CI pool.
runner-up starts a container only when a job waits, so an idle host runs one small coordinator process and no job container.

## Turn it on

Add a `runner_up` block with a `repos` list to `.local/host.yml`.
`repos` is required.

```yaml
crewship:
  runner_up:
    repos: # the repositories runner-up serves
      - { repo: owner/name, slots: 2, labels: [my-label] }
  #   total_slots: auto         # most jobs at one time; auto takes half of the host
  #   job_cpus: 4               # CPU cap of each job container
  #   job_memory_gb: 8          # memory cap of each job container
  #   cpu_weight: 20            # CPUWeight of the slice (default 100 is the share of other work)
  #   io_weight: 20             # IOWeight of the slice
  #   nice: 10                  # Nice of the coordinator
  #   memory_max: 50%           # MemoryMax of the slice, a size (64G) or a percent of the host
  #   cpu_share: 50             # CPUQuota of the slice: this percent of the host's CPUs
  #   io_write_device: /dev/sdc # disk to cap writes on; no write cap without it
  #   io_write_mb: 120          # IOWriteBandwidthMax of the slice, in MB/s
  #   io_write_iops: 600        # IOWriteIOPSMax of the slice
  #   disk_max_gb: 50           # build cache the hourly cleanup keeps
  #   pause_pct: 80             # fallback when the running places or the free space cannot be read: data disk use at or above which no new job starts
  #   resume_pct: 75            # fallback: data disk use below which jobs start again
  #   job_gb: 30                # GB a running job may still write; no new job starts when the free space is below job_gb for each running place
  #   io_heavy: []              # instance names (repo lowercased, other characters to '-') the guard pauses while the io pressure stays high
  #   cache_max_gb: 20          # size cap of the shared compile cache
  #   data_dir: /mnt/data/ci    # state; default is ~/.local/state/runner-up
  #   machines: []              # other machines; see "Other machines"
```

`./ship.sh launch` installs the latest runner-up release (checksum verified, see [Dependencies](dependencies.md#latest-releases)), writes the configs and the units, and starts one coordinator for each repository (`runner-up@<repo>`).
A second apply changes nothing.
It needs the `docker` profile.

## How the config is made

`~/.config/runner-up/<repo>.json` is a template of one repository's entries: one file and one coordinator (`runner-up@<repo>`) for each repository, where `<repo>` is the name in lower case with a dash for each run of other characters (`owner/My_Repo` is `owner-my-repo`).
A coordinator applies an edited file by itself, so a change needs no restart and no job stops.
Every coordinator runs in `runnerup.slice` and keeps its own state in `<state dir>/<repo>`.

| `runner_up`                 | runner-up config                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| --------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `repos[].repo`              | one entry in `github.repos`                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `repos[].slots`             | that many places, named `<slot name>-<n>`                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| `repos[].name`              | the slot name; a second group of one repository (a quick group) keeps its own places                                                                                                                                                                                                                                                                                                                                                                                                |
| `repos[].labels`            | one pool for each label except `self-hosted`, `linux` and the other labels that runner-up reserves; only the entry's own places serve it                                                                                                                                                                                                                                                                                                                                            |
| `job_cpus`, `job_memory_gb` | `--cpus` and `--memory` of each place; `job_cpus` is also the default `CARGO_BUILD_JOBS` of each job, so a Rust job does not start a compile for every CPU of the host, and each job also gets `MOLD_JOBS=1` (one mold link at a time; harmless without mold). The thread count of one link stays bounded by the container `--cpus` quota, not reduced. A job's own value of either variable wins. To cap a heavy repository, give its entry fewer `slots` (for example `slots: 2`) |
| `total_slots`               | split across the coordinators by their repositories' `slots` (each share is at least 1, so with more repositories than `total_slots` the sum is a little higher). Each coordinator's machine budget is its share times the job caps; the slice caps limit all of CI together                                                                                                                                                                                                        |
| `repos[].docker: dind`      | local places with one Docker daemon per job (see [Docker in a job](#docker-in-a-job))                                                                                                                                                                                                                                                                                                                                                                                               |

A pool is a scale set of GitHub, and it is global to its coordinator: it opens in every repository that the coordinator serves.
That is why each repository has a coordinator of its own, with only its own labels.
One coordinator for all repositories would open a scale set in each repository for every label, 272 for 16 repositories and 17 labels, and GitHub refuses many of them.
A scale set stays in the repository settings after its coordinator stops; it is idle and harmless.
The workflow asks for the pool with the label alone: `runs-on: my-label`.
`runs-on: [self-hosted, linux, my-label]` does not go to runner-up.

## Caps

Every job container and image build runs in `runnerup.slice`, so these caps hold for all of CI as one group:

| Cap                                     | Value                                      | Effect                                                                                                                                                                                                                                                                                                                    |
| --------------------------------------- | ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `CPUWeight`                             | `cpu_weight` (20)                          | When the host wants the CPU, CI gets about a fifth of what an equal-weight task gets. An idle CPU is free for CI.                                                                                                                                                                                                         |
| `IOWeight`                              | `io_weight` (20)                           | The same for disk I/O.                                                                                                                                                                                                                                                                                                    |
| `MemoryMax`                             | `memory_max` (50%)                         | A hard limit. The kernel stops the biggest process of the slice at the limit, not a process of the host.                                                                                                                                                                                                                  |
| `CPUQuota`                              | `cpu_share` (50)                           | A hard limit: this percent of the host's CPUs, even when the host is idle.                                                                                                                                                                                                                                                |
| `IOWriteBandwidthMax`, `IOWriteIOPSMax` | `io_write_mb` (120), `io_write_iops` (600) | Hard limits on `io_write_device`; none without it. Lower values starve Rust builds: at 40 MB/s and 200 IOPS `cargo nextest` ran over an hour and runs queued for hours. A `systemctl set-property --runtime` value is not in the recipe and an apply does not remove it; reset it with `systemctl revert runnerup.slice`. |
| `Nice`                                  | `nice` (10)                                | Priority of the coordinator and its place runners.                                                                                                                                                                                                                                                                        |
| Process limit                           | 8192 for each job                          |                                                                                                                                                                                                                                                                                                                           |
| Concurrency                             | `total_slots`                              | At most `max(total_slots, number of repositories)` jobs run at one time, because each coordinator keeps at least one slot. The slice CPU and memory caps always hold, whatever the count.                                                                                                                                 |

runner-up starts a job with a plain `docker run`, which puts the container in `system.slice`.
The unit puts a `docker` shim first in `PATH` (`~/.local/share/runner-up/shim/docker`, from `blueprint/maintenance/runner-up-docker`).
The shim adds `--cgroup-parent runnerup.slice` and `--pids-limit 8192` to `docker run` and `--cgroup-parent` to `docker build`, and uses `sudo -n docker` when the account is not in the `docker` group.
Before `docker run --name X` it waits (up to `RUNNER_UP_NAME_WAIT`, 1800 s) while a container named `X` still exists, and runs `docker rm -f X` each poll: a slow `--rm` removal of the last job's container otherwise makes docker refuse the name, and the coordinator places the job again in a loop that ends in exit code 3 (`ExitUnstarted`).
runner-up 0.1.12 has no wait of its own: when a container ends in under `RUNNER_UP_EARLY_SECS` (30 s) with a non-zero code, it places the job again at once (#1461).
The shim runs the container as a child and counts these early ends for each container name in `$XDG_RUNTIME_DIR/runner-up-early/` (`RUNNER_UP_EARLY_DIR`). It holds the exit for 5 s, 10 s, 20 s and so on, up to `RUNNER_UP_EARLY_MAX` (300 s), and writes each hold, with the exit code and the last 5 stderr lines of the container, to the journal as `runner-up-docker`. A container that runs longer, exits 0, or has no early end for an hour clears the count.
The coordinator's own processes run under `Nice=` and a low I/O priority in the user manager.

Check the caps:

```bash
systemctl show runnerup.slice -p CPUWeight -p IOWeight -p MemoryMax
sudo docker inspect runner-up-<place> --format '{{.HostConfig.CgroupParent}}'   # runnerup.slice
```

## Build gate

One host-wide job pool keeps Cargo builds from piling up: `build-gate <command...>` (from `blueprint/maintenance/build-gate`, installed as `~/.local/bin/build-gate`). It waits, and never fails, while `/sdc-disk` is above 85% or `/proc/pressure/io` `full` avg60 is above 40. Then it takes one `flock` slot in `/tmp/build-gate` and holds it until the command ends. Every caller reads the one slot count from `~/.local/share/build-gate/slots` (`BUILD_GATE_SLOTS_FILE`; it survives a reboot; build-gate fails when the file is missing; set `build_gate_slots` under `runner_up`; the Ansible default is `total_slots` plus one per `repos` entry; apply fails with a lower value). Never set it below the jobs runner-up can place: the gate holds a runner that already has a job, and runner-up removes a runner that gets no job in time, so the job waits again and its places go offline. `BUILD_GATE=off` skips the gate; `BUILD_GATE_DISK_PATH`, `BUILD_GATE_DISK_PCT`, `BUILD_GATE_IO_PCT` and `BUILD_GATE_DIR` change the limits. A command that runs under the gate does not wait again.

Set `build_gate: true` under `runner_up` to install the pool on a host:

- runner-up jobs: the service gets `RUNNER_UP_BUILD_GATE`, and the docker shim starts each `docker run` through the gate, so a job holds a CI slot for its whole run. That gate runs with `BUILD_GATE_SLOTS_ONLY` set, so it waits for a free slot only and ignores the disk and io levels: a placed runner that waits is removed at its idle timeout, and the disk guard pauses new places instead.
- Host builds (workers, mates): `~/.local/bin/cargo` and `~/.local/bin/blaze` are shims. A shim runs the heavy subcommands (`build`, `test`, `check`, `clippy`, `nextest`, `doc`, `install`, `bench` for cargo; `build`, `test`, `check` for blaze) through `build-gate` with `BUILD_GATE_WORKER` set, then `cargo.wrap` beside the cargo shim when that file is executable (it sets the shared target dir), else the next real binary on `PATH`; the blaze shim prefers `blaze-bin` beside it, then the next real binary; other subcommands skip the gate. A worker build or test takes one of the 4 worker slots (`BUILD_GATE_WORKER_SLOTS`; written to `~/.local/share/build-gate/worker-slots`; set `build_gate_worker_slots` under `runner_up`) and never a CI slot. Rule: run each build and each test suite of a worker as `build-gate <command>`. The install puts `~/.local/bin` before `~/.cargo/bin` in `~/.profile` and `~/.bashrc`; rollout check: `command -v cargo` and `command -v blaze` must print `~/.local/bin/cargo` and `~/.local/bin/blaze`.
- Rollout is a host step, not code: set `build_gate: true` for the `codex-gpui` host or coordinator first, wait one full cycle, then set it fleet-wide.

## Blaze on an XFS image

The pinned Blaze (`crewship_blaze_version`) places files by reflink and refuses to copy.
The store, every target directory and the std cache must be on one file system that shares blocks.
ext4 cannot (`ext2/3/4 cannot share blocks: Operation not supported`).
On a host whose disks are ext4, keep them on an XFS image file.

Set `blaze_xfs_mount` under `runner_up` (with `build_gate: true`) to the mount of the image.
Apply asserts that the mount is XFS, then:

- writes `~/.config/blaze/xfs.env` (`BLAZE_XFS_MOUNT`, `BLAZE_HOME`, `XDG_CACHE_HOME`, `CARGO_HOME`), which the blaze shim and the daemon unit both read;
- gives Blaze its own `CARGO_HOME` (`~/.local/share/crewship/tools/blaze/cargo-home`): the account's `~/.cargo/config.toml` without `rustc-workspace-wrapper` and `rustc-wrapper` (the pinned Blaze fails on a rustc wrapper), with `registry` and `git` linked to the account's caches;
- installs `/etc/systemd/system/blaze-pinned.service`, the one daemon (`blaze-bin serve --memory-gb 24`, `MemoryMax=32G`, `LimitMEMLOCK=64M`). It starts again every 15 s, up to 30 times in 15 minutes, because `serve` can fail with `io_uring_setup failed with ENOMEM` while the host is short of memory. Apply starts it when it is not running and never restarts it: a restart ends the builds that run;
- installs `crewship-blaze-xfs-clean.timer` (daily, root): it removes `<mount>/targets/<hash>` when the directory in its `source` file is gone and untouched for a day, then runs `fstrim` on the mount.

With the settings file, the shim gives each `build`, `test`, `check`, `run` and `bench` its own `CARGO_TARGET_DIR=<mount>/targets/<hash of the real working directory>` and writes the directory into `source`.
It overrides a `CARGO_TARGET_DIR` that the caller exported, and it fails when the mount is missing.
A build that already runs keeps its old target.
Without the settings file the shim works as before.

One-time host steps (apply does not make the image):

1. `truncate -s <size> <image>` on a file of the data disk, never on the system disk; `mkfs.xfs <image>`; a line `<image> <mount> xfs loop,nofail,x-systemd.requires-mounts-for=<data disk> 0 0` in `/etc/fstab`; `mount <mount>`; `chown` the mount root to the account.
2. `administrator soft memlock 65536` and `administrator hard memlock 65536` in `/etc/security/limits.d/` (the account name replaces `administrator`).

The size of the image file is the hard cap for the store, all targets and the cache together: a full image fails a build with `ENOSPC` and never fills the data disk. The image grows online (`truncate -s <larger>`, then `xfs_growfs <mount>`) and does not shrink.
The pin has no store-size setting: `BLAZE_STORE_MAX_GB` in the unit starts to work at v0.20261127.0.

## Disk

A job container is removed when its job ends (`docker run --rm`), and its work directory goes with it.
`runner-up-clean.timer` runs `runner-up-maintain clean` every hour:

- removes stopped containers that carry the label `runner-up.place` and are older than an hour (a place that crashed left them);
- removes unused outer bridge networks that carry the label `runner-up.dind` and are older than an hour;
- removes untagged image layers;
- keeps the Docker build cache under `disk_max_gb`.

Each step has a 210-second limit, with up to 5 more seconds for forced termination.
Set `RUNNER_UP_PRUNE_TIMEOUT` to a positive whole number of seconds to shorten this limit.
A failed or timed-out step does not skip the remaining steps, but the unit ends failed.
It never touches a running container.

`runner-up-guard.timer` runs `runner-up-maintain guard` every 2 minutes.
When the free space on the disk of `data_dir` (the home when unset) is below `job_gb` (30 GB) for each running place container (`docker ps --filter label=runner-up.place`), at least one, the guard stops the coordinators, so no new job starts; running jobs finish, because stopping a coordinator leaves its places alone.
A large test job builds about 26 GB in its container layer, so this rule stops new starts before a wave of jobs fills the disk. It is a soft limit; see the limits below.
The rule counts GB, not percent: one percent of a large data disk is tens of GB, and a disk that rests between `resume_pct` and `pause_pct` once kept every coordinator stopped for 4 hours with room for several jobs ([#1745](https://github.com/i098/Crewship/issues/1745)).
Each run also removes every stopped place container, with the job's target directory in its layer, so a crashed place does not hold the disk for an hour; a running container stays.
With room for one more `job_gb` beyond the running places, the guard queues starts only for the coordinators it stopped.
When `docker ps` fails or times out, or `df` gives no free space, the guard uses the percent rule instead: it stops the coordinators at or above `pause_pct` (80) and starts them below `resume_pct` (75). Keep `pause_pct` below the 85% level where the [build gate](#build-gate) stops all builds, so the guard acts first.
The guard leaves a coordinator with an I/O pause to the I/O resume rule.
For the other coordinators, the guard keeps each entry until the coordinator is active.
Use `runner-up-maintain io-pause <unit...>` to pause only runner-up coordinators for I/O pressure. The guard resumes them after pressure decreases.
The guard also pauses by itself: when `/proc/pressure/io` `full avg60` stays above 40% for 3 minutes, it io-pauses the running coordinator of `io_heavy` that started last, one per run; its running jobs keep running.
When `full avg60` stays below 40% for 2 minutes, each guard run checks one recorded unit.
It removes the unit if active. Otherwise, it queues a start and moves the unit to the end of the list.
A pressure spike resets the two minutes.
The disk rule keeps its own units: no unit the disk rule stopped starts while the place rule holds them (or, in the percent fallback, while the disk is at `resume_pct` or above).
There is no hard size limit for one job container, and this change does not add one. The place rule is a soft limit:

- One job can still write more than `job_gb` into its container layer.
- The guard checks the place rule once for each run (every 2 minutes), so places can start between two runs.

A hard cap is not possible on this host. The data disk is ext4 (`findmnt -T /sdc-disk` shows `/dev/sdc1 ext4`). Docker documents the `overlay2` option `--storage-opt size=` for xfs mounted with `pquota` only. This host also uses the containerd image store. A hard cap needs a quota-capable file system and is follow-up work.

Each guard run also starts a coordinator in the failed state when no pause holds it (the disk rule does not hold it, it is not in either record, and an `io_heavy` unit waits while the IO pressure is above 40%), so a crashed coordinator comes back within about 2 minutes without a person; a unit a person stopped by hand stays stopped.
The job image `crewship-ci-runner:latest` is built from `blueprint/containers/ci-runner.Dockerfile`.
The build gives each job image the informational label `runner-up.keep=1`; nothing filters on it. The guards' unused-image step removes unused images by ID and skips an image when any of its tags is named by `RUNNER_UP_IMAGE` (default `crewship-ci-runner:latest`) and `RUNNER_UP_DIND_IMAGE` (default `crewship-ci-runner-dind:latest`), so an unlabelled or externally built image stays too.
`runner-up-image-boot.service` runs at boot, before the coordinators, and builds a job image only when `docker image inspect` fails for it. The coordinator's start does the same check.
`runner-up-image.timer` refreshes the base image every hour.
A coordinator that serves Docker-in-Docker places also ensures the derived image and checks that the inner daemon answers.
Managed apply loads the systemd slice limits before it prepares the Docker-in-Docker image.
Managed apply checks the same runtime before it publishes the config.
Image preparation during apply, coordinator startup, and timer refresh has a one-hour deadline.
With `start_services: false`, apply does not publish new or updated configs that contain Docker-in-Docker places.
Run a managed apply to publish those configs and enable new coordinators.
The runner-up image timer tests the new derived image before it replaces the image that jobs use.

## Cut over one repository

Move a repository only after a real job passed on runner-up. No step stops a busy runner.

1. Add the repository's entry to `runner_up.repos` and apply.
   For a `docker: dind` entry, complete the [Docker setup](#docker-in-a-job) first.
   `runner_up.repos` is the full list; every repository that already moved stays in it.
   Apply starts `runner-up@<repo>` for the new repository and leaves the other coordinators alone.
2. Run the repository's workflow from a branch with `runs-on: <label>` (the label alone) on one job.
   It must pass on a runner named `runner-up-<place>`.
3. Merge that `runs-on` change.
4. Repeat for the next repository.

The CI pool is removed. Apply stops and disables the units that an earlier apply made (`ci-runner@*`, `ci-pool-watch`, `ci-pool-image`) and leaves their files on the host.
Pause the runner-up guard, then stop and disable all Docker-in-Docker places and coordinators. Do this before changing Docker-in-Docker pools, `data_dir`, `io_write_device`, or slice limits.
Removing a repository from `runner_up.repos` stops its coordinator and deletes its unit link and config; running jobs finish, and its scale sets stay idle in GitHub.

## Other machines

`runner_up.machines` adds machines that a coordinator reaches over SSH.
A machine's budget is not shared between coordinators, so a machine joins one repository's coordinator: `runner_up.machines_repo` (default is the first repository of the list).
Each machine needs a hard `cores` and `memory_gb` budget: a place takes a job only while its size fits the budget, so the machine never runs more.

```yaml
runner_up:
  machines:
    - name: laptop
      ssh: [ci@laptop]
      provider: docker # on a Mac, Docker from OrbStack
      slots: 1 # one place: one job at a time
      job_cpus: 2
      job_memory_gb: 4
      cores: 2
      memory_gb: 4
      # agent: /Users/ci/bin/runner-up-agent   # a wrapper, for example `taskpolicy -b nice -n 19 runner-up "$@"`
```

The machine's places serve the pools of that coordinator.
runner-up must be on the machine under the name in `agent` (default `runner-up`), and the SSH account must reach Docker.
On a Mac, runner-up v0.1.12 mounts its own file into the Linux container for the fork guard, and that file is a Mach-O program, so the job fails with `exec format error`.
Put a `docker` wrapper first in the agent's `PATH` that replaces the mount that ends in `:/opt/runner-up/runner-up:ro` with the `linux-arm64` release of runner-up (checksum verified).
The `agent` wrapper sets that `PATH`, starts OrbStack when it is stopped, and runs `taskpolicy -b nice -n 19 runner-up "$@"`.
The slice, the shim and the cleanup of this page apply to the coordinator's host only; cap a Mac with its own settings (`orb config set cpu` and `memory_mib`) and the budget above.

## Container engine

runner-up needs only a `docker` command that works.
On a Mac, use OrbStack: it is a drop-in `docker` with low idle CPU and memory, and its VM takes its cores and memory from `orb config set`.
On Linux, keep Docker.
Podman with its Docker socket is also a drop-in, but it would save only dockerd itself: on the Crewship host that is 141 MB of memory and 0.5% of one core while idle.
`fleet_guards` and `project_databases` need dockerd on the same host anyway, and a rootless engine cannot put a container in the system slice that carries the caps.

## Docker in a job

Use Ubuntu 24.04 with [Sysbox 0.7.2 or later](https://github.com/nestybox/sysbox/releases/tag/v0.7.2).
Register `sysbox-runc` with Docker.
Apply and launch reject all other releases, including Ubuntu 26.04.
Keep the host's default Docker runtime unchanged.
Use Docker with the systemd cgroup driver.
Check the runtime and driver with `sudo docker info --format '{{json .Runtimes}} {{.CgroupDriver}}'`.
Set `runner_up.data_dir` to an existing directory on the block device named by `runner_up.io_write_device`.
The disk guard monitors this directory, and `runnerup.slice` caps writes to that device.
Set the Sysbox manager's [`--data-root`](https://github.com/nestybox/sysbox-mgr/blob/master/main.go) to a directory on the same filesystem.
Before managed apply, drain the Sysbox containers and use `sudo systemctl edit sysbox-mgr.service`.
In `[Service]`, reset `ExecStart=` and repeat the existing command with all its flags and the new `--data-root`.
Reload systemd and restart `sysbox.service`.
Apply does not move data or restart Sysbox.

Set `docker: dind` on an entry in `runner_up.repos`.
Use a separate pool label for that entry if the same repository also has plain places.
Remote machines do not serve Docker-in-Docker pools.

The job starts only after its own Docker daemon answers on a Unix socket inside its container.
The job can use `docker`, `docker compose`, and `docker buildx`.
The job, daemon, and nested containers stay under the job's CPU, memory, and process caps in `runnerup.slice`.
The job does not get the host Docker socket or the shared build cache.
Each place uses a separate outer bridge network with outbound access and no host port mappings.
The shim removes the network when the place exits.
Docker images and volumes inside the job go away with the place container.

The first job must print `runner-up-dind-ok`. The second job must use the same place and report a different daemon ID.
While the Compose service is active, run `sh tests/runner-up-dind-smoke.sh --host <outer-container-name>` on the host with Docker access.
The host check must print cgroup paths under `runnerup.slice` for `dockerd` and the nested process.
Run `sh tests/runner-up-dind-smoke.sh --host-network ~/.local/share/runner-up/shim/docker` on the host to check network isolation.
The check launches two overlapping places and confirms that only the first can reach its published service.
It also confirms that the shim removes both outer networks when the places exit.

## Not covered

- **Docker in plain places.** Use a local `docker: dind` entry for workflows that need a Docker daemon.
- **Caches between jobs.** The removed CI pool mounted per-slot tool, cargo, apt and bun caches.
  A runner-up job starts with the caches of the image, so `actions/cache` and `Swatinem/rust-cache` restore from GitHub, and a job that relied on a warm local cache runs slower.
  Plain local places use the [shared build cache](#shared-build-cache).
- **Data-disk scratch.** Outer container writes go to the host Docker data root.
  Set that root with `crewship.data_dir` ([Data disk](configuration.md#data-disk)).
  Inner Docker writes go to the separate Sysbox store described above.
- **Updates of runner-up.** An apply installs the newest release; the running coordinator keeps its version until you run `systemctl --user restart 'runner-up@*'`.
  A restart stops no job.

## Shared build cache

Plain local runner-up jobs share one directory, `<data_dir>/ci-shared-cache/` (`~/.local/share/ci-shared-cache/` without a data directory).
Apply never deletes it.
Jobs on other [machines](#other-machines) and Docker-in-Docker jobs do not get it.

| Directory                                                        | Mounted at                                                                                       | Use                                                                                                                                                                                                             |
| ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `sccache`                                                        | `/sccache`                                                                                       | The compile cache. The job image has `sccache` and sets `RUSTC_WRAPPER=sccache`, `SCCACHE_DIR`, `SCCACHE_CACHE_SIZE` and `CARGO_INCREMENTAL=0` for each job, and its config sets a 60 s server startup timeout. |
| `cargo-registry`, `cargo-git`, `cargo-lock`, `cargo-lock-mutate` | `~/.cargo/registry`, `~/.cargo/git`, `~/.cargo/.package-cache`, `~/.cargo/.package-cache-mutate` | One registry and git cache. The two lock files are mounted so cargo's lock holds across jobs.                                                                                                                   |
| `bun`, `npm`, `pnpm-store`                                       | `~/.cache/bun`, `~/.cache/npm`, `~/.cache/pnpm-store`                                            | Package stores.                                                                                                                                                                                                 |

`cache_max_gb` (default `20`, set under `runner_up`) caps the compile cache; sccache evicts the least recently used entries. Each job server counts its own use, so the cap holds roughly, not exactly. The directory is not shared with a live target directory: a job builds in its own checkout, and the job container, with its `target/`, goes when the job ends.

Limits: sccache caches only builds that run `rustc` through the wrapper, with the same compiler, flags and paths, so a first build on a new toolchain still compiles everything. `Swatinem/rust-cache` deletes the registry files that its own job does not use, and with a shared registry that can fail a job that runs at the same time; re-run that job. Every repository that runner-up serves can write the cache, so list only repositories whose code you trust. The account's own worktrees use their own cache: see [Data disk](configuration.md#data-disk).

## Files on the host

| Path                                                           | Contents                                                                    |
| -------------------------------------------------------------- | --------------------------------------------------------------------------- |
| `~/.local/bin/runner-up`                                       | The program (installer, latest release).                                    |
| `~/.config/runner-up/<repo>.json`                              | The setup of one repository. Apply writes it.                               |
| `~/.config/systemd/user/runner-up@.service`                    | The coordinator unit; one instance for each repository.                     |
| `~/.config/systemd/user/runner-up-clean.{service,timer}`       | The hourly cleanup.                                                         |
| `~/.config/systemd/user/runner-up-image.{service,timer}`       | The hourly image build.                                                     |
| `~/.config/systemd/user/runner-up-image-boot.service`          | The image check at boot.                                                    |
| `/etc/systemd/system/runnerup.slice`                           | The caps.                                                                   |
| `~/.local/bin/build-gate`                                      | The shared build gate.                                                      |
| `~/.local/bin/cargo`                                           | The cargo shim, with `build_gate`.                                          |
| `~/.local/share/build-gate/slots`                              | The host-wide build slot count, with `build_gate`.                          |
| `~/.config/blaze/xfs.env`                                      | The settings of the shim and the Blaze daemon unit, with `blaze_xfs_mount`. |
| `/etc/systemd/system/blaze-pinned.service`                     | The one Blaze daemon, with `blaze_xfs_mount`.                               |
| `/etc/systemd/system/crewship-blaze-xfs-clean.{service,timer}` | The daily target clean-up and `fstrim`, with `blaze_xfs_mount`.             |
| `~/.local/share/runner-up/`                                    | The docker shim and the image recipe.                                       |
| `~/.local/bin/runner-up-maintain`                              | The image build and the cleanup.                                            |

A hand install on the host (without the playbook) copies these repository files:

| Source in the repository                                                  | Target on the host                                                                                  |
| ------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- |
| `blueprint/fleet/doctor/pressure-guard.sh`                                | `{{ crewship_fleet_doctor_dir }}/pressure-guard.sh` (the path in `crewship-pressure-guard.service`) |
| `blueprint/maintenance/runner-up-maintain`                                | `~/.local/bin/runner-up-maintain`                                                                   |
| `blueprint/ansible/templates/runner-up-image-boot.service.j2` (render it) | `~/.config/systemd/user/runner-up-image-boot.service`                                               |

Then run `systemctl --user daemon-reload` and `systemctl --user enable runner-up-image-boot.service`. Do not edit these files on the host: a host-only change is lost, or breaks, at the next install.

## See what runs

```bash
runner-up status --config ~/.config/runner-up/<repo>.json   # places, running jobs and waiting jobs
runner-up usage --config ~/.config/runner-up/<repo>.json    # sampled use of finished jobs
journalctl --user -u 'runner-up@*' -f  # the coordinators
systemctl --user list-timers 'runner-up-*'
```

## macOS runner

runner-up runs Linux jobs only. For macOS jobs, `blueprint/maintenance/mac-runner.sh` runs just-in-time runners on a Mac that you reach with `ssh mac` (see [SSH to a Mac](security.md#ssh-to-a-mac)).
Each repository gets one launchd user agent. The agent asks GitHub for a JIT runner, runs one job, and exits; launchd then starts it again.
The agent reads the Mac's own `gh` login, so the Mac needs `gh` signed in with the `repo` scope. No token is stored.
Every file is in one folder, `~/actions-runner-<name>/`, except one plist for each repository in `~/Library/LaunchAgents/`.

Install, from this repository on the host (the folder name is free; this example uses `i098`):

```bash
ssh mac 'mkdir -p ~/actions-runner-i098 && cat > ~/actions-runner-i098/mac-runner.sh && chmod +x ~/actions-runner-i098/mac-runner.sh' \
  < blueprint/maintenance/mac-runner.sh
ssh mac '~/actions-runner-i098/mac-runner.sh install owner/name another/repo'
```

`install` downloads the latest official `osx-arm64` runner and checks its SHA-256 digest from the GitHub release. Run it again to update the runner or to add a repository. It restarts the agents that it names, and a job that runs on one of them stops.

In the workflow, run the job on the runner, and start the workflow only for files that can change the macOS result:

```yaml
on:
  pull_request:
    paths:
      [
        .github/workflows/mac.yml,
        "**/*.swift",
        "**/*.plist",
        "**/*[mM]ac[oO][sS]*",
      ]
jobs:
  test:
    runs-on: [self-hosted, macOS, mac-name] # mac-<repository name>
```

What a job gets:

- The account's own user, with a `HOME` in `~/actions-runner-<name>/home/`. Toolchains and caches that jobs install (rustup, npm, the tool cache) stay there. Repositories share that `HOME`.
- `PATH=/usr/bin:/bin:/usr/sbin:/sbin`, and Xcode when it is installed. No `gh` login.
- An empty work directory (`<owner>-<name>/_work/`) and `TMPDIR` for each job, and the launchd `Nice` value 10, so the Mac stays responsive.
- The same check as runner-up before the first step: the job-started hook ends the runner when the code comes from a fork's pull request or a `workflow_run` that one started.

A job runs as the account on the Mac, without a container. It can read what that account can read. Opt in only repositories whose code you trust, and see the trust notes in [Other machines](#other-machines).

See what runs:

```bash
ssh mac 'launchctl list | grep mac-runner'                          # one agent for each repository
ssh mac 'tail ~/actions-runner-i098/<owner>-<name>/agent.log'        # runner IDs and job results
gh api repos/OWNER/NAME/actions/runners                             # mac-<name>-<unix time> runners
```

Remove everything (the agents, their plists, and the folder):

```bash
ssh mac '~/actions-runner-i098/mac-runner.sh remove'
```

A runner that waited for a job then shows as offline in the repository settings. GitHub deletes an offline JIT runner within one day. To delete it at once, run `gh api -X DELETE repos/OWNER/NAME/actions/runners/ID`.

## Nix module

On Nix-managed hosts (`nix/system/ci.nix`, `nix/system/ci-system.nix`, `nix/home/ci.nix`), each repository in `crewship.config.runner_up.repos` runs as a system service `runner-up-<instance>.service` inside `runnerup.slice`.

- **Per-repository JIT isolation**: with `crewship.lockdown.ciJitRunners = true` (default), each repository gets a dedicated `ci-<instance>` nologin system user with no sudo and no `docker` group membership; coordinators talk to Docker only through `crewship-ci-docker-proxy.service` (`/run/crewship-ci-docker/docker.sock`, group `ci-docker`), which rebuilds container create requests from an explicit allowlist, resolves symlinks before checking bind mounts, isolates containers and networks per peer UID, and refuses privileged mode, host namespaces, unsafe capabilities, devices, and bind mounts outside the shared build cache and runner-up's read-only files.
  The proxy starts from its own single Nix store file so routine releases leave running jobs untouched; updating `ci-docker-proxy.py` itself restarts the proxy and ends in-flight jobs.
  Each `ci-*` account also gets `exclude-newer = "3 days"` in `/var/lib/ci-<instance>/.config/uv/uv.toml` (and `UV_CONFIG_FILE=/etc/crewship/ci-uv.toml` on its coordinator, configurable via `crewship.lockdown.uvExcludeNewer`); use `uv sync --frozen` in repositories whose `uv.lock` does not record `exclude-newer`.
  Setting `crewship.lockdown.ciJitRunners = false` keeps the system units, timers, and Docker filter running under `crewship.config.user` with state and cache under `/var/lib/runner-up` and `/var/cache/runner-up`.
- **Encrypted credentials**: each coordinator loads its GitHub JIT token from `/etc/credstore.encrypted/runner-up-<instance>.cred` (`--name=github-jit-token`) and, when `runner_up.machines` is configured, its SSH key from `/etc/credstore.encrypted/runner-up-ssh-key.cred` (`--name=ssh-key`, passed via `-i` and `/etc/crewship/runner-up/known_hosts` in the machine `ssh` list).
  Provision each credential from Secrets with `systemd-creds encrypt --with-key=auto --name=<name> - /etc/credstore.encrypted/<file>.cred`.
- **Per-repository overrides**: use `crewship.ci.runnerUpOverrides.<instance>` (a function from the generated config attrset to a modified attrset) for host-specific core, memory, image, place, or machine adjustments.
  Removing a repository from `runner_up.repos` removes its coordinator unit, `/etc/crewship/runner-up/<instance>.json`, and `ci-<instance>` user on the next switch.
