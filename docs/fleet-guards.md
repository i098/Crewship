# Fleet guards

`crewship.profiles.fleet_guards` installs the Docker guard, reapers, storage guard and browser ladder.
The profile is off by default.
See [Project databases](project-databases.md) for the optional per-project dev databases.

The controls address abandoned containers, orphan processes, idle dev servers and unbounded lane concurrency.

Sizing per lane count and the full list of pruners are in
[Capacity and pruners](capacity.md).

## What is provisioned

The Docker guard, reapers and storage guard require `fleet_guards`.
Each profile manages only its own units.
The Docker defaults and Firstmate spawn floor belong to their respective profiles.
See [Project databases](project-databases.md#worktree-environment) for the separate database seeder.

| Path (under the account home)                          | Purpose                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| ------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `oss-fleet/doctor/crew-guard.sh`                        | Shared log, COMMS.md and alert functions that the guard scripts source. |
| `oss-fleet/doctor/docker-guard.sh`                     | Every hour: removes stopped containers that agents left behind and reports long-running ones that nothing claims. See [Docker guard](#docker-guard).                                                                                                                                                                                                                                                                                                                        |
| `oss-fleet/doctor/dev-server-reaper.sh`                | Every 2 minutes: kills `next dev`/`next-server`/`tsc --noEmit` trees in treehouse worktrees whose lane last reported `done:`/`paused:`/`blocked:`/`failed:`, has no agent process, or whose agent transcript is idle >= 30 min (`REAPER_IDLE_MIN`). A dev server is 3-4 GB and restarts in 10 s; idle ones from finished lanes are what filled swap. One `next dev` per branch is inherent - Next compiles the whole app per process - so the fix is lifetime, not sharing. |
| `oss-fleet/doctor/storage-guard.sh`                    | Measures disk pressure, attempts alerts, and reclaims eligible data. See [Storage guard](#storage-guard) for delivery, retry, and reclaim rules.                                                                                                                                                                                                                                                                                                                            |
| `oss-fleet/doctor/pressure-guard.sh`                   | Every 5 minutes: above 70% disk or RAM use, prunes safe targets and alerts. See [Pressure guard](#pressure-guard).                                                                                                                                                                                                                                                                                                                                                          |
| `oss-fleet/doctor/devtools-bridge-reaper.sh`           | Every 10 minutes: stops attached chrome-devtools-axi bridges (`CHROME_DEVTOOLS_AXI_BROWSER_URL` set) whose process tree used no CPU and whose session state files did not change for 60 min (`REAPER_IDLE_MIN`). See [Devtools-bridge reaper](#devtools-bridge-reaper).                                                                                                                                                                                                     |
| `.config/systemd/user/crewship-*.{service,timer,path}` | `fleet_guards` enables the guard and reaper timers. Apply retires only selected `flotilla-*` guard units.                                                                                                                                                                                                                                                                                                                                                                   |
| Docker config in the Nix store                         | `init: true` and `live-restore: true` merged in (`nix/system/ci-system.nix`, any profile with docker).                                                                                                                                                                                                                                                                                                                                                                      |
| Firstmate `config/spawn-memory-floor-mb`               | `8000`: `bin/fm-spawn.sh` refuses a fresh spawn while host `MemAvailable` is below it. Free swap is not counted - "there is swap left" is the thrash state.                                                                                                                                                                                                                                                                                                                 |

## Cleanup pool roots

The storage guard, output pruner and dev-server reaper share `doctor/treehouse-roots.py`.
They read the native global config at `~/.config/treehouse/config.toml`, without shell startup files.
A nonempty `TREEHOUSE_ROOT` takes precedence over the native `root` value.
The resolver expands environment variables in that value and appends `.treehouse`.
The scripts also scan `~/.treehouse` for legacy pools and remove duplicate resolved roots.
They skip relative native roots because the timers have no repository context.
Repository-local roots, custom worktree layouts and per-command `--root` values are not discovered.

`WORKTREE_PRUNE_POOLS` still replaces pool discovery for the storage guard and output pruner.
It names the pool directory itself, so the scripts do not append `.treehouse`.
The reaper searches lane metadata under both roots and retains the existing `~/.no-mistakes/worktrees/<repo>/<run>` match.
Its process, lane-state and transcript-idle checks do not change.

## Storage guard

Nothing else alerts on a filling disk: docker-guard acts on containers,
Firstmate's orphan sweep on aged litter. Docker images, build cache, or one
looping process writing to `/var/log` can take `/` to 100%.

`crewship-storage-guard.timer` runs `storage-guard.sh` every five minutes.
It measures mounted block filesystems once per device, excluding pseudo filesystems and loop devices.
It also measures the filesystems that hold `/`, `/var/log`, the home, and Docker's data root.
The thresholds are the `STORAGE_*` settings of the unit in `nix/home/guards.nix`.

| Tier | Trigger (default)                                                        | Action                                                                                                                                                                                                                                                     |
| ---- | ------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| FILL | Growth projects a full filesystem within six hours, at or above 70% used | Alert before reclaim, including below WARN; repeat at most every 30 minutes. Silent at or above CRIT while that CRIT episode is already alerted: only the CRIT reminder repeats.                                                                           |
| WARN | 85% used                                                                 | Alert once per filesystem and episode; re-arm below 82%.                                                                                                                                                                                                   |
| CRIT | 92% used                                                                 | Alert first, then reclaim only eligible worktree output and Docker data; one alert per episode, repeated after 24 hours (`crewship_storage_guard_crit_remind_min`) while it stays open. The episode ends when usage falls below CRIT minus the hysteresis. |

The guard attempts alerts for all measured pressured filesystems before it starts consumer scans or reclaim.
It retries pending alerts before filesystem discovery, even when pressure has fallen.
Each pending record keeps the original body and a stable request ID.
Pending records and receipts also keep the event counter and episode state, so a failed sample write cannot reuse an earlier receipt.
The guard calls `fm-inbox.sh note --request-id <id> --json -- <body>` under `FM_HOME`.
The service sets `FM_HOME` to `crewship_firstmate_dir`.
A matching receipt must confirm a saved note and either announcement or prior acknowledgement.
Only that receipt clears the pending record.
Failed calls, invalid receipts, and uncertain announcements retain the record and return a nonzero service status.
`STORAGE_NOTIFY_TIMEOUT` bounds each inbox attempt to five seconds, plus a two-second hard-stop allowance.
`notify-master.sh`, or `wall` if necessary, provides a bounded fallback broadcast.
A broadcast never counts as an inbox receipt; its marker prevents repeated successful broadcasts during retries.
Older Firstmate versions without request IDs and JSON receipts cannot confirm delivery.
Upgrade Firstmate to restore acknowledged delivery; pending records remain until then.

With `crewship.data_dir` configured, state, pending alerts, receipts, logs, and diagnostics use `<data_dir>/storage-guard`.
The service passes `STORAGE_DATA_DIR` from `crewship.data_dir`.
The configured data directory must exist on a mounted filesystem different from root.
Apply checks the mount and creates the guard directory for the account with mode `0700`, including under a root-owned data directory.
The guard checks the mount before creating state.
When this check fails, the guard attempts a mount-error broadcast and exits before retries, discovery, diagnostics, or reclaim.
It never creates a root-backed substitute.
This check identifies the covering filesystem, not a pinned disk UUID.
Without `data_dir`, state remains in `oss-fleet/doctor/.storage-guard`; logs now reside there too.
This compatibility mode cannot retain new alerts when that filesystem cannot accept writes.
If a pending record cannot be saved, the guard still attempts inbox delivery and fallback broadcast before scans or reclaim.
It returns a nonzero status without recording retention or acknowledgement.
State creation or lock errors cause unsaved notifications and a nonzero status.
Only the lock owner can change pending records, receipts, broadcast markers, samples, logs, or diagnostic files.
Without the lock, the guard sends diagnostic output to standard error.
Lock contention exits without delivery or maintenance.
Changing the state directory does not migrate earlier samples or pending records; preserve and move them before switching.
Earlier alerts without pending records cannot be reconstructed.
Manual runs can set `STORAGE_DATA_DIR` to use the same placement.

After notification, CRIT runs `worktree-prune.sh` separately for each [cleanup pool root](#cleanup-pool-roots) on the affected filesystem.
Only filesystems measured at CRIT during the notification pass can start reclaim.
Later measurements can stop reclaim but cannot make another filesystem eligible.
`WORKTREE_PRUNE_CMD` can replace this command.
On Docker's filesystem, it then prunes build cache, dangling images, and unused images created more than 168 hours ago. It keeps the runner-up job images by name (`RUNNER_UP_IMAGE`, `RUNNER_UP_DIND_IMAGE`).
It re-measures before reclaim and after each step, and stops reclaim below CRIT.
After reclaim, the guard updates the usage sample so rapid growth from the reduced usage still triggers FILL.
The image filter uses creation time, not last use.
Existing worktree safety checks remain unchanged.

Diagnostics follow notification and record the top consumers in `storage-guard.log` and `<filesystem-key>.scan`.
The bounded `du` walk includes the filesystem root, its largest entry, the home, and `/var/log` on that filesystem.
The log also records growth since the previous scan and `docker system df` on Docker's filesystem.
Reclaim results remain in the log rather than delaying or changing the original alert body.

The guard never deletes volumes, containers, repositories, `/tmp` content,
logs or anything under the home except the worktree output below; it reports
them. Firstmate's orphan sweep owns whole leaked worktrees and `/tmp` litter,
and a runaway log needs whoever owns the process writing it.
`storage-guard.sh --dry-run` prints the measurement, the tier, what each CRIT
step would free (for the worktree step, each directory it would remove) and the
alert a real run would send, and changes nothing. `tests/test_storage_guard.py`
drives the tiers against stubbed `df`, `du`, `findmnt` and `docker`.

### Stale worktree output

`worktree-prune.sh` removes gitignored build output from Treehouse pool
worktrees (`<pool-root>/<pool>/<n>/<repo>`).
It uses the [cleanup pool roots](#cleanup-pool-roots).
A directory is removed only when all of these hold:

- Its name is `node_modules`, `.venv`, `venv`, `target`, `dist`, `build`, `.next`, `.nuxt`, `.turbo`, `.parcel-cache`, `__pycache__`, `.pytest_cache`, `.mypy_cache` or `.ruff_cache` (`WORKTREE_PRUNE_NAMES`).
- Nothing inside it changed for 7 days (`crewship_storage_guard_worktree_age_days`, or `WORKTREE_PRUNE_AGE_DAYS` by hand).
- The nearest enclosing git repository ignores it (`git check-ignore`), tracks no file in it, and has no untracked file in it that is not ignored.
- It holds no nested git repository, which could carry unpushed commits.
- It is a real directory, not a symlink, and its resolved path is still inside the worktree.

Tracked files, untracked work outside such directories, anything outside the
pools and every directory that fails one check stay. `find` discovers the
candidates by name and age: it stops at the first build directory, and measured
on 165 worktrees it took 23 s where `fdu --ignored only` took 94 s for the same
104 directories. The opt-in [`fdu` profile](configuration.md#profiles) is used
only for the size in each report line (`fdu --view summary`); without fdu, or
when fdu fails, `du` gives it. fdu never decides what is removed.
`~/oss-fleet/doctor/worktree-prune.sh --dry-run` prints what a real run would
remove. `tests/test_worktree_prune.py` runs it against real git repositories.

## Workspace guard

The storage guard acts on the whole disk; one worker that fills its task copy or scratch directory still takes space from every other worker first.
Set `crewship.fleet.workspace_guard.enabled: true` to cap each Firstmate task's workspace; it is off by default.
A switch installs the root-owned `/usr/local/bin/fm-workspace-guard` and the user service `fm-workspace-guard.service`, which runs its `watch` loop.

- A worker is every live process of the account with `FM_TASK_ID` in its environment, grouped by task id and its Firstmate home. Only a task with a record `<home>/state/<id>.meta` is enforced.
- Its workspace is its task copy (`worktree=` in the record) plus its scratch directories (`tasktmp=`, else `/tmp/fm-<id>`, and `/tmp/<id>`), measured with `du` at nice 19.
- Caps per task: 5% of the size and 3% of the inodes of the filesystem that holds `/` (10 GB and 380k inodes on a 200 GB ext4 disk). A filesystem with no inode count, such as btrfs, gets no inode cap.
- Over a cap, the guard freezes the worker's own cgroup (`cgroup.freeze`): every process stops in place and keeps its memory and files; nothing is killed. It freezes only a cgroup that is provably that worker's: an `fm-agent-<id>-<pid>.scope` that `fm-agent-scope` made, or the Rex terminal named by the record's `rex_block_id`. Any other worker, for example one in Herdr's shared cgroup, is reported and keeps running.
- Either way the task's status file gets one `blocked [key=workspace-quota]` line, which wakes its Firstmate.
- `fm-workspace-guard thaw <task-id> [--grant-gb N] [--grant-inodes N]` resumes the worker and appends the matching `resolved` line. The cap becomes the larger of the old cap and current use plus 2 GiB or 50k inodes, or the grant when one is given, and never less than current use. A worker thawed by hand (`echo 0 > cgroup.freeze`) gets the same at the next check.
- `watch` reads the free space of `/` every 15 seconds and runs a full check every 2 minutes, at once when 2 GiB or 100k inodes went in that time, and every 15 seconds while less than twice a cap is free.

The cap is not a kernel quota: a fast writer passes it by up to about 2 GiB or 100k inodes plus 15 seconds of writing before the next check.
Scratch kept anywhere else is not counted, and `fm-job` jobs a paused worker started run on to their own deadline.
`fm-workspace-guard status` prints each worker's use, cap and state, and `journalctl --user -u fm-workspace-guard` shows the service's log.
`tests/test_workspace_guard.py` drives a stand-in worker over a test cap: one `blocked` line, no second line on the next check, a `resolved` line once the task record is gone, a pause and thaw in the worker's own scope, and no pause of a worker in a shared cgroup.

Rollback: stop the loop first, then thaw every paused worker:

```bash
systemctl --user stop fm-workspace-guard.service
for f in ~/.local/state/fm-workspace-guard/*.frozen; do [ -e "$f" ] && fm-workspace-guard thaw "$(basename "$f" .frozen | cut -d@ -f1)"; done
```

Then set `crewship.fleet.workspace_guard.enabled` to false, run `./ship.sh switch`, and remove the stale `/usr/local/bin/fm-workspace-guard` link.

## Pressure guard

`crewship-pressure-guard.timer` runs `pressure-guard.sh` every five minutes.
It measures the filesystems that hold `/`, the home and Docker's data root, and RAM (`MemTotal` minus `MemAvailable`).
When any reading exceeds `crewship_pressure_guard_pct` (default 70), it prunes only these targets:

- Docker build cache and unused images created more than 24 hours ago, except the runner-up job images (`docker builder prune -af --filter until=24h`, `docker image rm` by ID of each unused image older than 24 hours with no tag named by `RUNNER_UP_IMAGE` or `RUNNER_UP_DIND_IMAGE`). The age limit keeps fresh CI runner images, because the guard runs every 5 minutes.
- `/tmp/pytest-of-*` dirs idle for 60 minutes, with no open file under them (`lsof +D`) and no `.git` inside.
- The uv and bun caches (`uv cache prune`, `bun pm cache rm`), only while no `uv` or `bun` process runs.

It never runs `docker volume prune`, and never touches worktrees, git checkouts or any file held open.
It then alerts through `fm-inbox.sh note`, falling back to `notify-master.sh` and `wall`, at most every `crewship_pressure_guard_repeat_min` (30) minutes.
The alert says when a reading is still over the threshold after the prune.
In that case the alert names the top three entries under each full filesystem, and the guard texts the owner one sentence with `fm-imessage` (`PRESSURE_TEXT_CMD` replaces it), at most once per hour (`PRESSURE_TEXT_REPEAT_MIN`, 60), not on every tick.
Docker runs as `sudo -n docker` when the account cannot use the socket directly.
On this host the uv and bun caches already live on another disk through symlinks, so the guard moves nothing.
The guard changes nothing below the threshold, so repeated runs are safe.

`pressure-guard.sh --dry-run` prints each step it would take and prunes, writes and alerts nothing.
Force a low threshold to see it: `PRESSURE_PCT=1 pressure-guard.sh --dry-run`.

## Memory caps

One busy job can use all memory and stall SSH and Tailscale, and a full `/tmp` tmpfs does the same while no process shows the pages.
The memory guard is on by default and needs no other profile; set `crewship.fleet.memory_caps.enabled: false` to turn it off.
Sizes come from the host's `MemTotal` and `SwapTotal` at switch time:

| Drop-in or unit | Setting | Size |
| --- | --- | --- |
| `/etc/systemd/system/user.slice.d/60-crewship-memory.conf` | `MemoryMax` of `user.slice`: user managers, plain SSH session scopes, Infinitary scopes and load-manager scopes for every user account | RAM minus a reserve of 8% of RAM, at least 1 GiB, for the system |
| `/etc/systemd/system/system.slice.d/60-crewship-memory.conf` | `MemoryMin` of system.slice | 1024 MiB |
| `/etc/systemd/system/{crew-recovery-ssh,ssh,sshd}.service.d/60-crewship-memory.conf` | `MemoryMin` and `OOMScoreAdjust=-900` | 256 MiB |
| `/etc/systemd/system/{tailmux,tailscaled,crewship-tailscaled}.service.d/60-crewship-memory.conf` | `MemoryMin` and `OOMScoreAdjust=-900` | 512 MiB |
| `/etc/systemd/system/infinitary.service.d/60-crewship-memory.conf` and `/etc/systemd/user/app.slice.d/60-crewship-memory.conf` | `MemoryMin` and service `OOMScoreAdjust=-900` | 512 MiB |
| `crewship-earlyoom.service` | earlyoom stops the largest eligible run before the limit | available memory at reserve plus 2% of RAM, at least 512 MiB; SIGKILL at reserve |
| `crewship-memory-guard.timer` | applies protection, caps tmpfs, remounts `/tmp` and `/dev/shm` at 13% of RAM, at most 32 GiB (at least 512 MiB), and alerts | every 5 seconds |
| `/etc/systemd/system/system.slice.d/` and `/etc/systemd/user/rex.service.d/` limits | Rex `TasksMax=8192`, `OOMPolicy=continue`, at most 5 starts in 15 minutes | |
| `~/.config/systemd/user/rex.service.d/61-crewship-memory.conf` | Rex `MemoryMax` and `MemorySwapMax` | 90% of the account cap, 90% of swap |

A host can set its own levels under `crewship.fleet.memory_caps`, in MiB. A level it leaves unset keeps the size in the table.

| Key | Sets |
| --- | --- |
| `earlyoom_mib` | available memory at which earlyoom sends SIGTERM to the largest run |
| `earlyoom_kill_mib` | available memory at which it sends SIGKILL; at most `earlyoom_mib`, and `earlyoom_mib` is below RAM |
| `alert_mib` | available memory at which the guard alerts |
| `tmpfs_max_mib` | the `/tmp` and `/dev/shm` cap |
| `shm_max_mib` | the `/dev/shm` cap alone; `0` sets none, so the guard neither remounts `/dev/shm` nor alerts on its use |

For example, `memory_caps: { earlyoom_mib: 10240, earlyoom_kill_mib: 5120, alert_mib: 25600, shm_max_mib: 0 }` suits a host that builds in `/dev/shm`.
A `/dev/shm` cap that the guard set earlier stays until the next remount or boot.
The standalone installer (see [Hosts outside Crewship](#hosts-outside-crewship)) does not read these keys.

One cap on `user.slice` covers every user account on the host, including plain SSH session scopes under `user.slice/user-<uid>.slice/session-*.scope`, Infinitary app and crew scopes under `user@<uid>.service`, and load-manager scopes. It also covers crew runs under a separate worker account whose UID differs from the Crewship account.
On a host with 270 GB of RAM (257558 MiB), this cap is 236954 MiB (248 GB) and leaves a 20604 MiB (21.6 GB) reserve; the protected minimums total 2304 MiB and the tmpfs cap is 32 GiB.
Long runs should still start through `infinitary-load-axi run` so the load manager counts them; the cap also covers runs that start in a plain SSH session.
tmpfs pages count against the cap of the cgroup that writes them.
`crewship-memory-guard` also remounts `/tmp` and `/dev/shm` with their cap at boot and when a host changes it, and counts their use in the alert.
`crewship-earlyoom` uses earlyoom with `-s 100,100` so swap does not postpone a stop or SIGKILL, and ignores `sshd`, `tailmux`, `tailscaled`, `infinitary` and `systemd-journal`.
It sends SIGTERM at the trigger and SIGKILL at the reserve.
The guard sends the low-memory alert through `FM_HOME/bin/fm-inbox.sh note`, then `MEMORY_NOTIFY_AXI` when set, falling back to `notify-master.sh` and `wall`, at most every 30 minutes.
It triggers when available memory is at or below the reserve plus 8% of RAM (at least 1 GiB) or when `/tmp` or `/dev/shm` reaches 80% of its cap, and names the four largest processes with PID, command and cgroup.

Apply sets a changed `MemoryMax` or `MemoryMin` on the running unit with `systemctl set-property --runtime` and reloads systemd for the rest; it restarts nothing.
It reads `user.slice` memory use first and does not write a cap at or below it, so it does not set a cap that running work already passed.
It names the unit instead, and the next apply writes the cap once the unit uses less.
On NixOS the check fails the switch before it links the drop-in, so the next switch writes it once the unit uses less.
The use is read once per apply, so a unit that grows in the seconds before the cap lands can still meet it.
The memory guard and earlyoom unit files are in `/etc/systemd/system`; `systemctl cat user.slice` and `systemctl cat crewship-earlyoom` show them.
The `memory-caps` check in `nix/tests/golden.nix` checks the sizes for small and large hosts and the disabled config.

To see a cap act without touching a real service, run an allocation in a throwaway unit with a small cap; the kernel kills it and the journal shows `oom-kill` for that unit only:

```bash
systemd-run --user --wait -p MemoryMax=64M -p MemorySwapMax=0 -- python3 -c 'b = bytearray(256 << 20)'
systemctl show user.slice -p MemoryMax -p MemoryCurrent; systemctl --user show rex.service -p MemoryMax -p OOMPolicy
systemctl status crewship-earlyoom crewship-memory-guard.timer
```

Rollback: set `enabled: false`, stop `crewship-earlyoom.service` and `crewship-memory-guard.timer`, remove the drop-ins and the guard and earlyoom unit files, and reload: `sudo rm /etc/systemd/system/user.slice.d/60-crewship-memory.conf /etc/systemd/system/system.slice.d/60-crewship-memory.conf /etc/systemd/system/infinitary.service.d/60-crewship-memory.conf && sudo rm -r /etc/systemd/system/crew-recovery-ssh.service.d /etc/systemd/system/tailmux.service.d /etc/systemd/system/tailscaled.service.d /etc/systemd/system/crewship-tailscaled.service.d /etc/systemd/system/ssh.service.d /etc/systemd/system/sshd.service.d && sudo systemctl daemon-reload`, and `rm ~/.config/systemd/user/rex.service.d/6[01]-crewship-*.conf /etc/systemd/user/app.slice.d/60-crewship-memory.conf /etc/systemd/user/infinitary.service.d/60-crewship-memory.conf && systemctl --user daemon-reload`.
To lift the memory caps on the running units at once (until the next boot): `sudo systemctl set-property --runtime user.slice MemoryMax=infinity`, `sudo systemctl set-property --runtime system.slice MemoryMin=0`, `sudo systemctl set-property --runtime crew-recovery-ssh.service MemoryMin=0 OOMScoreAdjust=0`, `sudo systemctl set-property --runtime tailmux.service MemoryMin=0 OOMScoreAdjust=0`, stop `crewship-earlyoom` and set `systemctl --user set-property --runtime rex.service MemoryMax=infinity MemorySwapMax=infinity`.
To widen a tmpfs cap until the next boot: `sudo mount -o remount,size=50% /tmp`.

### Hosts outside Crewship

A systemd host that Crewship does not manage, such as `baremetal-wqvj`, gets the same limits from `blueprint/maintenance/crewship-memory-guard-install`:
`sudo blueprint/maintenance/crewship-memory-guard-install install --user crew` computes the sizes from `/proc/meminfo` with the table above, writes `/usr/local/lib/crew-memory-guard/memory-guard.sh` and `apply-caps.sh`, installs `/etc/systemd/system/crew-memory-{guard,caps,earlyoom}` units, `crew-memory-guard.timer`, the `60-crew-memory.conf` drop-ins under `/etc/systemd/system` and `/etc/systemd/user`, and a `tmp.mount` drop-in that keeps the current `/tmp` flags with `size` at the tmpfs cap.
The user drop-ins cover `infinitary.service`, `com.getinfinitary.infinitary.run.service` and `app.slice`; the installer also masks the packaged `earlyoom.service` and runs `/usr/bin/earlyoom` from `crew-memory-earlyoom.service` with the same `-M`, `-s 100,100` and ignore list as `crewship-earlyoom`. On an older `earlyoom` without `--ignore` (Ubuntu 24.04 ships 1.7), the installer uses `--avoid` with the same pattern.
The guard sends its Inbox alert with `/usr/bin/infinitary-axi note --json --request-id <id> --source memory-guard` as the account, so the notice arrives in the Infinitary Inbox on a host with no Firstmate home.
`--dry-run` prints the files and sizes without changing anything; `--root DIR` stages a tree and `--skip-apt` skips the earlyoom package install.
The installer is idempotent; run it again after RAM changes so the sizes follow `MemTotal`.
Undo is `sudo blueprint/maintenance/crewship-memory-guard-install uninstall --user crew`, which stops the units, lifts the runtime cap, restores the 50% tmpfs mounts, removes the files and drop-ins, and removes earlyoom when this installer added it; `/usr/local/lib/crew-memory-guard/UNDO` records the same steps.

## Docker guard

Agents start containers for tests, databases and previews and seldom remove
them. `crewship-docker-guard.timer` runs `docker-guard.sh` every hour:

| Container                                                                                                                                                     | Action                                                                                                                                                                                              |
| ------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Stopped (exited, created or dead) for `crewship.fleet.docker_guard.stopped_hours` (24) or more, counted from its exit, or from its creation when it never ran | Removed with a plain `docker rm`: its volumes stay, and a container that started again since the check is refused.                                                                                  |
| Running for 48 h or more (fixed)                                                                                                                              | Reported, never stopped or removed: one log line, one `COMMS.md` line and one `notify-master.sh` alert per container. It is reported again only after it stops qualifying and then qualifies again. |
| Claimed: label `crewship.keep` (any value), or a restart policy other than `no`                                                                               | Never removed or reported.                                                                                                                                                                          |

The guard never touches volumes, images or networks.
To keep a container, start it with `--label crewship.keep` or `--restart unless-stopped`.
`docker-guard.sh --dry-run` prints each verdict and changes nothing.
`tests/test_docker_guard.py` drives the rules against a stubbed `docker`.

## Browser ladder

Three browser tiers share one cookie jar. The `fleet_browsers` profile, or
`fleet_guards`, installs them under `~/oss-fleet/browsers/`, and puts their
environment in shell profiles and the Herdr unit. Sources of truth:
`blueprint/fleet/browsers/fleet-browser` (runtime, `alive` probe),
`blueprint/fleet/browsers/env.sh` (defaults every shell inherits),
`blueprint/fleet/browsers/cookie-sync.ts` (jar), `blueprint/fleet/browsers/use-notice.ts` (owner notice) and the `chrome-devtools-axi` wrapper beside it, and
`nix/home/desktop.nix` (units, cadences).

| Tier        | CDP port                                                                                | Always on?                                                                      | Use it when                                                                                                                                                                                                                                                                                  |
| ----------- | --------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1 `obscura` | `127.0.0.1:9222`                                                                        | Yes (`fleet-browser-obscura.service`)                                           | Default for everything: clicks, screenshots, screencast. ~25 MB idle; ~5x less RAM per page than Chrome.                                                                                                                                                                                     |
| 2 `chrome`  | `127.0.0.1:9522`                                                                        | On demand (`fleet-browser up chrome`)                                           | Obscura misrenders the page, a site blocks it, or the maintainer needs pixel-exact before/after evidence. Headless Chromium, persistent profile.                                                                                                                                             |
| 3 `voxl`    | `127.0.0.1:9523`, [voxl](https://github.com/tembo/voxl) viewer `http://127.0.0.1:6913/` | Always on: a user service enabled at boot (`fleet-browser up voxl` restarts it) | A challenge the lower tiers fail. Headed Chromium. The agent itself clicks Cloudflare Turnstile, consent screens and captchas in the voxl viewer; a human is needed only for second factors and sites such as Google that refuse any automated browser. Xvfb display `:9` + headed Chromium. |

The Geonode proxy is an option on any tier, not a tier. At each tier try first without it. If that fails, run
`fleet-browser up <tier> --proxy`: the tier restarts through one [Geonode](https://geonode.com) residential sticky
session (one exit IP until it restarts), and `--direct` switches back. Then go to the next tier. If the `GEONODE_*` settings are gone, the tier goes direct and clears the proxy marker. If the forwarder cannot bind, obscura goes direct and clears the marker, and chrome and voxl fail closed (exit 1). The full order is:
obscura, obscura `--proxy`, chrome, chrome `--proxy`, voxl, voxl `--proxy`. The option needs the `GEONODE_*` settings.

Dia, the owner's Mac browser, is no tier: use it only for a cookie pull (`fleet-browser seed`).

Owner notice: `use-notice.ts` texts the owner through `FLEET_BROWSER_SEND` (default `fm-imessage`, text on stdin) and counts open tabs in each browser, Dia over `ssh` to `DIA_COOKIES_HOST` (default `mac`).
`FLEET_BROWSER_NOTICE_WINDOW_MIN` (default 30) sets the window of one text per agent and browser.
The `chrome-devtools-axi` wrapper in the same directory is one trigger; the omp extension `fm-browser-notice.ts` is the other, for omp's own browser tools ([omp](omp.md)). The agent contract is in the [fleet-browser skill](../blueprint/skills/public/fleet-browser/SKILL.md#owner-notice).

A tier reaches Geonode through `geonode-proxy.py`, a loopback forwarder that adds the credentials
Chrome cannot carry. It reads `GEONODE_GATEWAY`, `GEONODE_USERNAME`, `GEONODE_PASSWORD`, `GEONODE_STICKY_PORT_BASE` and
`GEONODE_STICKY_PORT_MAX` from the environment, else from `~/super.env` (`FLEET_SECRETS_FILE`), and never prints them.

Move down one step only when the step above cannot do the job; move back to
`obscura` for the next task. `fleet-browser-gc.timer` (every 5 min) stops tier
2 after 30 idle minutes (`FLEET_BROWSER_IDLE_MIN`, no CDP client
connected); it never stops tier 3. Tier 3 needs voxl and Xvfb. The ladder builds voxl from the latest release's crate, verified against its published SHA-256, and installs Xvfb from
Ubuntu (`ConditionPathExists=/usr/bin/Xvfb`). Tiers 2 and 3 need a
Chrome/Chromium binary (`FLEET_CHROME_BIN`, Google Chrome, Chromium, or a
Playwright Chromium).

Obscura ships for x86_64 and aarch64; apply installs the latest release for the
host's platform (see [Dependencies](dependencies.md#optional-fleet-browsers)).
A new release never restarts a running tier: apply repoints the `obscura`
symlink, and the tier picks up the new binary at its next idle refresh or
restart, because Obscura restarts only when no lane is connected to it.

Log flood cap: apply writes `/etc/systemd/journald.conf.d/50-fleet-ratelimit.conf`
(`RateLimitIntervalSec=30s`, `RateLimitBurst=1000`) and restarts journald when the
drop-in is new or changed, never at a boot where journald already read it. The cap
is host-wide, counts lines not bytes, and is the only limit on journald intake:
a user unit's own `LogRateLimit*` is ignored, and the `page task error` warning
Obscura logs for a page whose top-level await never resolves is not suppressed
at its source.
See [Bounded general syslog](configuration.md#bounded-general-syslog) for file storage and rotation.

All three tiers share one session. `cookie-sync.ts` keeps a canonical jar at
`~/.fleet-browser/cookies.json` and converges every live tier to it over CDP.
`fleet-browser-sync.timer` runs it every 2 minutes, and
`fleet-browser up chrome|voxl` runs it before returning (`up obscura` returns as
soon as the tier answers, without a converge). So a login made in any tier is
present in every tier within one sync. Cookies are synced; localStorage is
engine-local and is not. Google cookies (google.com, Google's country domains,
youtube.com) are the exception: each stays in the tier that set it. Google
treats one session replayed from several browsers as theft and revokes it, so
a Google sign-in made by hand in the `voxl` tier stays in `voxl`. A Google cookie
that another tier holds with the same value as `voxl` is deleted from that tier.
Obscura ignores cookie deletes over CDP, so `fleet-browser sync` stops
`obscura`, rewrites its session file, and starts it again, only when no lane is
connected to it.

Rule: an agent never launches its own Chrome, headless or not, and never uses a
private `--user-data-dir`. A private profile has none of the fleet's logins and
is outside the sync. Use the tier that is already running, or bring one up with
`fleet-browser up`.

The ladder's `voxl` tier is not the `desktop` profile's operator desktop (XFCE +
TigerVNC, noVNC on `127.0.0.1:6080`, profile `~/.vnc-chrome-profile`, see
[Desktop access](recovery.md#desktop-access)). The desktop is a human
workstation; the `voxl` tier is a fleet browser with a human window into it.

### Testing a tier before using it

Every shell an agent inherits sources `env.sh`, so
`CHROME_DEVTOOLS_AXI_BROWSER_URL` already points at `obscura`:

```bash
fleet-browser env            # prints the exports for the default tier
fleet-browser env chrome     # or: eval "$(fleet-browser env chrome)" to escalate for one task
```

1. Probe the tier's CDP endpoint. This is the same `alive` check `fleet-browser` uses:

   ```bash
   curl -s -m 3 http://127.0.0.1:9222/json/version    # obscura
   curl -s -m 3 http://127.0.0.1:9522/json/version    # chrome
   curl -s -m 3 http://127.0.0.1:9523/json/version    # voxl
   ```

   Healthy: exit 0 and a JSON object with `"Browser"`, `"Protocol-Version": "1.3"`
   and a `"webSocketDebuggerUrl"` on the same port. Anything else (empty output,
   exit 7 or 28, HTML) means the tier is down. Run `fleet-browser up chrome` or
   `fleet-browser up voxl` (waits until the probe answers), or for `obscura` run
   `systemctl --user start fleet-browser-obscura.service`.

2. Check the whole ladder at once. `STATE` is `up`/`down`, `CLIENTS` counts open
   CDP connections, and the `session:` line shows the jar and the last sync:

   ```bash
   fleet-browser status
   ```

3. Confirm the fleet's logins are there. The jar must exist and the sync timer
   must be active:

   ```bash
   ls -l ~/.fleet-browser/cookies.json
   systemctl --user list-timers fleet-browser-sync.timer
   fleet-browser sync           # force a converge now instead of waiting up to 2 min
   ```

   A site still asking for a login on every tier means nobody has signed in yet.
   Bring up `voxl`, sign in through its viewer (`ssh -L 6913:127.0.0.1:6913 <host>`,
   then the `view:` link `fleet-browser up voxl` prints, and enter the password from `~/.fleet-browser/voxl-password`), and the next sync
   carries the session to `obscura` and `chrome`. A Google sign-in stays in `voxl`.
   On a tailnet host, apply publishes voxl to the tailnet (`tailscale serve`, never Funnel)
   when Tailscale runs with HTTPS certificates. Open
   `https://<host>.<tailnet>.ts.net:6913/` and enter the password kept in
   `~/.fleet-browser/voxl-password` (the command never prints it). voxl needs HTTPS or localhost for
   video, which `tailscale serve` provides. The password gates every tailnet
   device that the tailnet policy lets reach that port.

#### The permanent voxl service

`fleet-browser-voxl.service` is enabled at boot. It waits up to two minutes for the
shared cookie jar, so it never joins the cookie sync with nothing to give. Its guard
checks the jar count every 30 seconds; when the count falls more than 5% between two
checks, it writes `voxl guard: shared jar fell from X to Y
cookies` to `~/.fleet-browser/fleet-browser.log` and stops the unit. Restart it with
`fleet-browser up voxl` after you have checked the jar. Apply publishes port 6913 with
`tailscale serve` only when Tailscale runs with HTTPS certificates and the port serves
nothing else.

Rollback: run `systemctl --user disable --now fleet-browser-voxl.service` and
`sudo tailscale serve --https=6913 off`. The old tier's packages (TigerVNC, websockify
and noVNC) stay installed on hosts that had them and stay inactive. This release no longer
ships its unit, so to bring the old tier back, revert the voxl pull request and apply.

### api-anything

[api-anything](https://github.com/goodnight000/api-anything) turns a site into plain HTTP calls: open the site once, call it later with the saved login and no browser.
The `agents` profile installs it (`api-anything` on `PATH`), the MCP server in `~/.omp/agent/mcp.json`, and the skill for omp and Claude Code.
It also keeps `subliminal` in `disabledServers` of that file: that server needs an interactive login, and enabled, every `omp -p` start waits on it.
Its catalog and sessions live in `~/.local/state/crewship/api-anything` (`API_ANYTHING_HOME`).
Sharing is off: `settings.json` is written once with `share: false` and never rewritten, so only reading the public catalog goes off the host.
`API_ANYTHING_BROWSER_ROOTS=[]` stops it from reading any browser profile.
Learning a new site (`api-anything-fleet learn ...`) launches a headless Chromium, the one the fleet uses, with its own profile in the state directory.

The fleet browser supplies the login. Sign in to a site in any tier, then:

```bash
api-anything-fleet login <site|url>            # import the shared jar as the site's saved login
api-anything-fleet call <site> <op> key=value  # on class "auth": renew from the jar once, retry once
```

`api-anything-fleet` (`blueprint/fleet/browsers/api-anything-fleet`) never edits the jar. Installer: `scripts/api_anything.py`.

## Devtools-bridge reaper

Every chrome-devtools-axi session starts a bridge that detaches to init by
design, plus a chrome-devtools-mcp child. Idle bridges pile up and hold
gigabytes, mostly in swap, and no fleet memory guard sees them: they are
neither fleet repo processes nor agent panes.

The split with `chrome-autoprune` (agents profile): it stops idle disposable
bridges and refuses attached ones, which is every bridge an agent starts on a
fleet host because the browser ladder exports `CHROME_DEVTOOLS_AXI_BROWSER_URL`;
this reaper stops only those attached bridges and skips every other one, so a
headed or persistent-profile Chrome is never killed.

`crewship-devtools-bridge-reaper.timer` runs `devtools-bridge-reaper.sh` every
10 minutes. Each run records the CPU ticks of every attached bridge's whole
process tree; a tree that moved, or a session whose `bridge.pid` or
`snapshot-generation` changed, counts as busy, and a bridge seen for the first
time is never reaped on that run. A bridge idle for `REAPER_IDLE_MIN` (60)
minutes gets TERM, then after a 5 s grace KILL for whatever is left of its
exact tree, every pid re-checked by start time. The session's next command
starts a fresh bridge attached to the same ladder browser: only the MCP
connection and page selection are dropped, and the browser keeps its pages and
cookies. The script reads `/proc` in one pass because a per-process version is
too slow on a heavily loaded host. `--dry-run` prints each attached
bridge's idle time and verdict and changes nothing.
`tests/test_devtools_bridge_reaper.py` drives it against a fixture process
tree.

## Worker caps

A heavy lint, test or build run inside an agent's cgroup shares that agent's memory, and one runaway worker can take memory that every other worker and the dashboard need.
Set `crewship.fleet.worker_caps.enabled: true` to install two root-owned launchers that bound both, and a root-owned selftest; it is off by default.
Firstmate finds them on `PATH` (or through `FM_JOB` and `FM_AGENT_SCOPE`) and uses them when they are there: see "Host job queue and worker caps" in Firstmate's `docs/configuration.md`.
Without Firstmate they are still plain commands.

| Installed | What it does | Caps |
| --- | --- | --- |
| `/usr/local/bin/fm-job <lint\|test\|build> [--] <command...>` | Runs the command as a transient `fm-job-<profile>-<key>.service` in `fm-jobs.slice`, two at a time host-wide, with stdin, stdout, stderr and the exit status passed through. Exit 75: refused, nothing ran (queue of 12 full, an equal job already queued or running, or no user manager). A request from inside a job runs in place. Every job is logged to `~/.local/state/fm-job/jobs.tsv`. | Per job: lint 11% of RAM with an address-space limit of 80% of that, 20 minutes; test and build 15% of RAM, 1 hour. No swap. |
| `~/.config/systemd/user/fm-jobs.slice` | All jobs together. | 30% of RAM (both slots at the largest profile), no swap, half the CPUs, 1536 tasks. |
| `/usr/local/bin/fm-agent-scope <task-id> <herdr\|rex> [<status-file>]` | Puts its caller's parent, a worker's pane shell, in its own cgroup before the agent starts: a new `fm-agent-<task>-<pid>.scope` in `fm-agents.slice`, or for a Rex pane the caps written into its own `rex.service/terminal-<block>` cgroup. Exit 1 with the reason, and a `blocked` line in the status file, when it cannot place the shell. | Per worker: an eighth of RAM, swap of a third of that, 1024 tasks, `OOMPolicy=continue`. |
| `~/.config/systemd/user/fm-agents.slice` | All placed workers together. | 60% of RAM, two thirds of swap, 8192 tasks. |
| `/usr/local/bin/fm-job-selftest` | Failure injection through the real launcher with a 128 MiB, 20-second test profile. | Safe on a live host. |

A job or a worker at its own cap loses only its own processes, never the dashboard's or another worker's.
The workers' slice is smaller than eight workers at their own caps on purpose, because most agents sit far below theirs; when all workers together reach it, the kernel ends the largest process in the slice, usually the one that grew, and the dashboard stays outside it.
No per-worker or per-slice `MemoryHigh` is set below `MemoryMax`: in a live test it held a runaway throttled for minutes, which stalls the whole worker, instead of letting the kernel end it.
The lint profile's address-space limit sits below its `MemoryMax`, so ShellCheck stops with its own out-of-memory status, which Firstmate's `fm-lint` retries without `--external-sources`, instead of a `SIGKILL`.
A switch installs the files.
A slice applies only to units placed in it, so nothing starts or restarts.
The Nix modules are `nix/system/worker-caps-system.nix` for the launchers and `nix/home/worker-caps.nix` for the slices.

Check that the guards fire, on the host, as the account:

```bash
fm-job-selftest     # one PASS line per case: output and exit status, memory kill (137), fork cap, deadline (124), duplicate refusal (75), TERM and INT, nested run, stuck lock, two slots
tail ~/.local/state/fm-job/jobs.tsv
```

`tests/test_worker_caps.py` checks the refusals that need no user manager.
The `worker-caps` check in `nix/tests/golden.nix` checks the Nix install, the slice sizes and the off-by-default opt-in.

Rollback: set `enabled: false`, then `sudo rm /usr/local/bin/fm-job /usr/local/bin/fm-job-selftest /usr/local/bin/fm-agent-scope` and `rm ~/.config/systemd/user/fm-jobs.slice ~/.config/systemd/user/fm-agents.slice && systemctl --user daemon-reload`.
On a Nix-managed host, set `fleet.worker_caps.enabled` to false, switch, and run the same `sudo rm` for `/usr/local/bin`.
Firstmate then runs jobs and workers as before; a worker already in an `fm-agent-*.scope` keeps it until it exits.

## Main dead-man switch

`fm-main-dead-man-switch.timer` (profile `firstmate`) runs `~/.local/bin/fm-main-dead-man-switch` every minute.
It texts the owner when the main Firstmate session stalls. The in-session rescue and the pane nudge are the first two guards; this is the last.

It reads three records of the main home and writes none: `state/.wake-queue`, `state/.lock` and `state/.last-watcher-beat`.
It runs no script of that home. Its own files are in `crewship_dead_man_state_dir`.

| Cause            | Trigger                                                                                             |
| ---------------- | --------------------------------------------------------------------------------------------------- |
| `wake-wait`      | The oldest wake in the queue has not moved for `alert_min` minutes. A line is logged at `warn_min`. |
| `watcher-silent` | The session lock process is alive and the beat file is older than `beat_min` minutes.               |

Each incident sends one text, for example `Firstmate alert: the main session is stuck. Cause: a wake waited 34 minutes. 7 wakes wait.`
A wake incident ends when the oldest wake changes or the queue is empty. A watcher incident ends when the beat is fresh again.
A failed send is tried again on the next run, at most 3 times for an incident.

The text goes to the bridge direct send path (`POST /send` with `X-Firstmate: 1`), never through `fm-imessage`.
No front desk model reads it, so a model outage cannot hold it back.
The bridge must expose that path for the sender `main-dead-man`; a bridge that sends every text to the desk for review does not.

| Setting                       | Default | Meaning                                                                                           |
| ----------------------------- | ------- | ------------------------------------------------------------------------------------------------- |
| `crewship_dead_man_mode`      | `dry`   | `dry` logs each decision and sends nothing. `live` sends.                                         |
| `crewship_dead_man_dry_hours` | `24`    | `live` is honored only this long after the first run. Before that the log says `live-held-until`. |
| `crewship_dead_man_warn_min`  | `15`    | Wake wait that logs a warning.                                                                    |
| `crewship_dead_man_alert_min` | `30`    | Wake wait that raises the alarm.                                                                  |
| `crewship_dead_man_beat_min`  | `10`    | Age of the watcher beat that counts as silent.                                                    |

Read `dead-man.log` in the state directory after the dry run: each `would-alert` line must match a real stall.
Then set `crewship_dead_man_mode: live`.
`fm-main-dead-man-switch test-text` sends one fixed test text, once, in either mode.

## Operating

```
systemctl --user status crewship-docker-guard.timer crewship-storage-guard.timer crewship-devtools-bridge-reaper.timer
~/oss-fleet/doctor/docker-guard.sh --dry-run
~/oss-fleet/doctor/storage-guard.sh --dry-run
~/oss-fleet/doctor/devtools-bridge-reaper.sh --dry-run
tail ~/oss-fleet/doctor/docker-guard.log
tail ~/oss-fleet/doctor/devtools-bridge-reaper.log
```

Read the storage guard log from the [storage guard state directory](#storage-guard).
