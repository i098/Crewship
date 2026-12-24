# Moving the agents to a new host

This moves the agent fleet (Firstmate homes, secondmate homes, crew lanes, the no-mistakes gate) from an existing host to a new one, for example a bigger host for higher concurrency. The old host does not have to be retired: it can keep everything that is not an agent.

Apply opens this runbook as the default checklist for the [new-host questions](configuration.md#new-host-questions). To follow your own checklist instead, set `firstmate.checklist` in `.local/host.yml`.

## What stays on the old host

Services that hold state other hosts share, such as a model relay, a monitoring stack, or a project database, stay where they are unless you move them on purpose. A second copy splits their state. A project moves its own data only as a deliberate project decision, with a database-aware backup and restore ([App and fleet state](recovery.md#app-and-fleet-state)).
Follow [Project databases](project-databases.md) for optional per-project database setup, backups and upgrades.

## Warnings

- **Never push a branch that carries credentials or local-only commits.** Before you push any branch from a home, check it does not carry a commit you know holds credentials: `git merge-base --is-ancestor <commit> <branch>` must exit non-zero. To carry local-only commits to the new host, copy them host to host (`git bundle create` and `scp`), never through a forge.
- **The new host joins the tailnet under its own name.** The old host keeps its tailnet name and its `tailscale serve` and Funnel ports while its services stay. After cutover, links to agent-side pages (desktop, noVNC, dev previews) use the new host's name. Never give the new host the old name: Tailscale renames a duplicate, and links would reach the wrong machine.
- **Never run two copies of one home.** Two watchers on one home's state double-dispatch and fight over its inbox. The old home's agents stop only after the new one is confirmed (see [Cutover](#cutover)).

## 1. Provision the new host

1. Follow the [Working on Crewship itself](../CONTRIBUTING.md#working-on-crewship-itself): `onboard.sh`, then `ship.sh` `dock`, `inspect`, `plan`, `switch`, `survey`. In `.local/host.yml`, enable the same profiles as the old host, plus `fleet_browsers` and `desktop`: the fleet-browser sign-in in [What git does not carry](#2-what-git-does-not-carry) needs the browser ladder, and with `desktop` on the default installs `/usr/bin/google-chrome`, which the fleet-browser finds first.
2. Sign in to omp ([Sign in](omp.md#sign-in)), then rerun `./ship.sh switch` in an interactive terminal.
   Follow [New-host questions](configuration.md#new-host-questions) for the setup requirements and instructions to repeat the questions.
3. Configure credentials on the new host without copying the old host’s key file. See [Security](security.md).
4. Join the tailnet as a new device ([Remote access](security.md#remote-access)).

## 2. What git does not carry

| Item                                                                                             | How it moves                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| ------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| omp, gh and other CLI logins                                                                     | Sign in again on the new host: [Sign in](omp.md#sign-in), `gh auth login`. Never copy a credential store ([Security](security.md)).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Fleet-browser web sessions                                                                       | Sign in again on the new host through the fleet-browser voxl tier: run `~/oss-fleet/browsers/fleet-browser up voxl`, then open the `view:` link it prints over an SSH tunnel (`ssh -L 6913:127.0.0.1:6913 <host>`). `cookie-sync` then shares that session with every tier ([Browser ladder](fleet-guards.md#browser-ladder)). Sign in to Google by hand in the voxl tier; `cookie-sync` keeps Google cookies in that tier only.                                                                                                                                                                                                                               |
| Each home's `.env`                                                                               | Enter it by hand on the new host, in a file with mode `600`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| Project clones with unpushed commits                                                             | List them on the old host with the loop below. Push each branch to its fork, except branches the [Warnings](#warnings) exclude.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| `data/` and `config/` of the main home (`~/Dev/firstmate`)                                       | `rsync -a` over SSH after `./ship.sh switch`, as the first pass of the cutover sync ([On a new host](security.md#on-a-new-host)). Add `--exclude secondmates.md`: `data/secondmates.md` holds each host's own secondmate home paths, and only that host's provisioning writes it. The next apply rewrites the seeded names in `blueprint/config/` from this repository ([Seeded Firstmate and OMP configuration](agents/architecture.md#seeded-firstmate-and-omp-configuration)). Never copy any home's `state/`: its records name host-bound Herdr panes, pids and sockets, so [Cutover](#cutover) step 2 empties it of tasks first.                          |
| Each home's `projects/` clones                                                                   | Never copied: they are private project working trees ([Never export](security.md#never-export)). After the pushes above, clone each repository the main home has under `projects/` from its `origin` into the same path on the new host, before provisioning the secondmate homes (next row).                                                                                                                                                                                                                                                                                                                                                                  |
| `data/` and `config/` of every secondmate home                                                   | Provision each home on the new host with Firstmate's secondmate-provisioning (`bin/fm-home-seed.sh`), using the id and `projects:` from its line in the old host's `data/secondmates.md`. That clones the listed projects and registers the new home in the new main home's `data/secondmates.md`; a leased treehouse slot usually has a different path than on the old host. Clone any other repository the old home has under `projects/` from its `origin`. Then `rsync -a` the old home's `data/` and `config/` into the path the new registry gives for the same id.                                                                                      |
| Each home's untracked `.omp/mcp.json` and `.omp/rules/`                                          | `rsync -a` them with the home's `data/` and `config/` when they hold no credentials. Then rewrite the home path in `.omp/mcp.json` with the `sed` of the crontab row.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| no-mistakes                                                                                      | Apply seeds `~/.no-mistakes/config.yaml` with the gate agent. Merge any other settings from the old host's file by hand, without host-specific paths such as `acpx_path`. Then run `no-mistakes init` in every gated clone on the new host that has no `no-mistakes` remote yet (provisioning initializes the clones it makes). List the gated clones on the old host with `python3 -c "import sqlite3; [print(r[0]) for r in sqlite3.connect('file:$HOME/.no-mistakes/state.sqlite?mode=ro', uri=True).execute('select working_path from repos')]"`, and keep only paths that still exist under a home's `projects/`. Do not copy `state.sqlite` or `repos/`. |
| omp settings (`~/.omp/agent/config.yml`)                                                         | Apply writes `blueprint/config/omp.yml` there only when the file is absent, so the new host starts from the seed. Diff the old host's file against the new one and merge by hand ([Updating an existing host](omp.md#updating-an-existing-host)). Review host-specific keys such as `browser.cdpUrl` before merging them.                                                                                                                                                                                                                                                                                                                                      |
| omp plugins and skill roots                                                                      | See [Dependencies](dependencies.md#latest-releases) for the plugins apply manages. For any other plugin the old host lists in `omp plugin list`, run `omp plugin marketplace add` and `omp plugin install`, then confirm with `omp plugin list` on the new host. `rsync -a` the skill roots `~/.omp/agent/skills`, `~/.omp/agent/managed-skills` and `~/.agents/skills`.                                                                                                                                                                                                                                                                                       |
| systemd user units                                                                               | Apply writes its own. After apply, list what the new host lacks: `comm -23 <(ssh <old host> 'ls ~/.config/systemd/user' \| sort) <(ls ~/.config/systemd/user \| sort)`. Move only agent-side units from that list. Never move units for services that stay on the old host, and never copy a unit or drop-in that holds an inline credential ([Never export](security.md#never-export)).                                                                                                                                                                                                                                                                       |
| User crontab                                                                                     | Crontab entries and the scripts they run often name a home's path. After every sync of a home's `data/` to a host where its path differs, run `sed -i 's#<old path>#<new path>#g'` on those scripts there. [Cutover](#cutover) comments the entries out on the old host at step 1, adds them with the new path on the new host at step 6, and deletes them on the old host at step 8.                                                                                                                                                                                                                                                                          |
| Hand-installed tools in `~/.local/bin`                                                           | After apply, list what the new host lacks: `comm -23 <(ssh <old host> 'ls ~/.local/bin' \| sort) <(ls ~/.local/bin \| sort)`. Reinstall each agent-side tool from its source and skip backups.                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| omp rules, extensions and custom models (`~/.omp/agent/rules/`, `extensions/`, `models.yml`)     | `rsync -a --exclude herdr-omp-agent-state.ts` them from the old host when they hold no credentials. Apply already installed Herdr's own omp extension for the new host's herdr ([Pane state](herdr.md#pane-state)).                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| omp keys and MCP credentials (`~/.omp/agent/*.key`, `mcp.json`) and each home's `state/secrets/` | Never copy them ([Never export](security.md#never-export)). Recreate each on the new host by hand, mode `600`, entering the keys yourself.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| `ssh mac` access to the operator Mac                                                             | Never copy `~/.ssh/id_ed25519_mac`. Apply on the new host generates a new key. Add the new host's line on the Mac, and remove the old host's line at [Cutover](#cutover) step 8 ([Host move](security.md#host-move)).                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| Concord and slk logins (`~/.local/state/concord/`, `~/.local/share/slk/tokens/`)                 | Never copy them. Sign in again on the new host ([Sign in](chat.md#sign-in)). Apply seeds each client's config only when it is absent, so add slk's `[workspaces.*]` blocks again by signing in.                                                                                                                                                                                                                                                                                                                                                                                                                                                                |

```bash
for g in ~/Dev/*/.git ~/Dev/*/projects/*/.git ~/.treehouse/*/*/*/.git ~/.treehouse/*/*/*/projects/*/.git; do
  d=${g%/.git}; c=$(git -C "$d" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) && echo "$c $d"
done | sort -u -k1,1 | while read -r common d; do
  n=$(git -C "$d" log --branches --not --remotes --oneline | wc -l)
  [ "$n" -gt 0 ] && echo "$n unpushed commits: $d"
done
```

## 3. Check the new host matches

CI runs the `agent-gate` check in `tests/container-smoke.sh` for the gate agent, ponytail-review, and tool floors.

| Check                                            | Command on the new host                                                                                                                                                                                                | Pass                                                                                                                                                         |
| ------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| The voxl browser tier finds a Chrome binary      | `test -x /usr/bin/google-chrome`                                                                                                                                                                                       | Exit `0`.                                                                                                                                                    |
| Crew advisor calls skip the server-side fallback | `grep -A2 '^providers:' ~/Dev/firstmate/config/omp-crew-overlay.yml`                                                                                                                                                   | `serverSideFallback: false` under `anthropic:`.                                                                                                              |
| ponytail-review runs                             | `git -C <Crewship checkout> diff HEAD~1 \| ponytail-review --stdin; echo $?`                                                                                                                                           | Exit `0` or `2`, never `1`.                                                                                                                                  |
| no-mistakes gate agent                           | `no-mistakes --version`, `no-mistakes doctor`, `~/.no-mistakes/omp-as-pi/omp-as-pi --omp-as-pi-check`, `jq -r .agents.omp.command ~/.acpx/config.json`, `grep -c '^acp_registry_overrides' ~/.no-mistakes/config.yaml` | The version in `~/.local/share/crewship/resolved.json`, doctor reports `pi` runnable (or `acp:omp` when the apply kept it), `omp-as-pi: ok`, `omp acp`, `0`. |
| AXI tool floors                                  | `quota-axi --version; tasks-axi --version`                                                                                                                                                                             | At least the floors in [Dependencies](dependencies.md#latest-releases).                                                                                      |

## Cutover

1. Pause the fleet: tell each home's Firstmate to dispatch nothing new, and comment out the old host's crontab entries.
2. Quiesce every home. First record the main home's secondmates in `data/host-move-secondmates` (first command below): those that run, and those parked, with each hiatus reason. The move never starts a parked secondmate, not even to quiesce its home: tear its home's tasks down from a shell in that home. Then merge, close or tear down (`bin/fm-teardown.sh`, branch kept) every task. A PR waiting on an outside maintainer is torn down too, and re-adopted on the new host when feedback arrives. Then the second command must print nothing (task records, inbox notes, open pending replies other than those to parked secondmates, queued wakes):

   ```bash
   cd ~/Dev/firstmate/state && { grep -lx kind=secondmate *.meta | xargs -r grep -l '^window=' | xargs -r grep -L '^hiatus=' | sed 's/^/running /; s/\.meta$//'; grep -lx kind=secondmate *.meta | xargs -r grep -H '^hiatus=' | sed 's/^/parked /; s/\.meta:hiatus=/ /'; for f in hiatus/*.meta; do [ -e "$f" ] && echo "parked $(basename "$f" .meta) $(head -1 hiatus/README)"; done; } > ../data/host-move-secondmates
   cd ~/Dev/firstmate && for h in . $(sed -n 's/.*home: \([^;]*\);.*/\1/p' data/secondmates.md); do (cd "$h/state" && grep -L '^kind=secondmate$' *.meta; ls inbox | grep -vx handled; grep -L '^phase=\(resolved\|closed_unacknowledged\)$' pending-replies/* | xargs -r grep -Lx -f <(sed -n 's/^parked \([^ ]*\).*/task_id=\1/p' ~/Dev/firstmate/data/host-move-secondmates); cat .wake-queue) 2>/dev/null | sed "s|^|$h: |"; done
   ```

3. Wait for in-flight no-mistakes runs to finish. On the old host, `python3 -c "import sqlite3; print(sqlite3.connect('file:$HOME/.no-mistakes/state.sqlite?mode=ro', uri=True).execute(\"select count(*) from runs where status='running'\").fetchone()[0])"` must print `0`.
4. Run the final sync of `data/`, `config/` and the untracked `.omp/` files for every home, as in the rows of [What git does not carry](#2-what-git-does-not-carry): without `data/secondmates.md`, each secondmate home into the new path registered for its id, and home paths in crontab scripts and `.omp/mcp.json` rewritten as in the crontab row.
5. In the new main home, confirm `bin/fm-home-seed.sh validate` passes and each `home:` in `data/secondmates.md` holds a `.fm-secondmate-home` file that names its id.
6. Start the agents on the new host: the main home first, then, from the main home, each secondmate listed as `running` in `data/host-move-secondmates` that has no `state/<id>.meta` there yet, with `bin/fm-spawn.sh <id> --secondmate`. A `parked` secondmate stays parked on the new host until the operator restarts it by name. Then add the crontab entries with the new home paths.
7. Confirm each home: its watcher (`bin/fm-watch.sh`) is running, and one steer round trip works (`bin/fm-send.sh` from the main home to each secondmate, which acknowledges it).
8. Only then stop the old homes' agents on the old host and delete the commented crontab entries. Services that stay on the old host keep running.

Rollback: first quiesce the new host's homes as in step 2, stop their agents and remove the new host's crontab entries. Before step 8, uncomment the old host's crontab entries and unpause its homes; nothing else on the old host changed. After step 8, sync `data/`, `config/` and the untracked `.omp/` files back from the new host, the same way in reverse (without `data/secondmates.md`, each secondmate home into its old path for the same id, and the home paths rewritten), then restart the old main home and its `running` secondmates as in step 6, and re-add the crontab entries with the old paths.

## Take over an Ansible host with Nix

This keeps the host and its homes in place: Nix takes over the units and files that Ansible wrote, so no home moves and no second copy of a home starts.
The fleet repository holds the host's config as `hosts/<name>/system.nix` and `hosts/<name>/home.nix`, and its build workflow puts both in the fleet cache.
The one live host (`agents`; `ci`, `agent`, `edge`, and `photon` are role views of it in the fleet repository) was taken over on Dec 9 with `blueprint/nix/takeover.sh`.

1. Wait until the host is idle: no runner-up job container, and no crew agent in a turn (`herdr agent list`).
2. Record the state: `systemctl list-units 'crewship-*' --state=active --no-legend | awk '{print $1}' > /root/units.before`, and for a data disk, `find <data disk> -type f | sort | sha256sum`.
   As root, run `blueprint/nix/bootstrap.sh --flake <fleet>#<name> --user <account> --nix-only` (it adds only Nix), then `blueprint/nix/takeover.sh --flake <fleet>#<name> --user <account> --dry-run > /root/takeover.plan`.
   The dry run disables and moves nothing: it lists each unit it would disable and each file it would move. Give that list to the captain with the request for the host.
3. As root, run `blueprint/nix/takeover.sh --flake <fleet>#<name> --user <account>`.
   It installs Nix with `blueprint/nix/bootstrap.sh --nix-only` and fetches both configs from the cache with `max-jobs 0`, so a cache miss stops it before it changes anything.
   Then it stops and disables each Ansible unit that the system config replaces (a slice such as `runnerup.slice` is only disabled, so its running jobs keep going and get the Nix limits at the reload), moves each Ansible file that a config replaces to `/var/lib/crewship/ansible-backup/` (`etc/` and `home/`), and switches system and home with `bootstrap.sh`.
   Before `crewship-verify`, `bootstrap.sh` restarts `crewship-sysctl` when it is active, so the declared sysctl values are in force even after a hand-run `ufw enable`.
4. Check the host: the same names as in `/root/units.before` are active, the data disk hash is unchanged, and `herdr agent list` shows one copy of each home.
   A new agent session reads its global instructions (`~/.claude/CLAUDE.md`) from links into `/nix/store`, and its skills and rules (`~/.omp/agent/skills/`, `~/.claude/skills/`, `~/.omp/agent/rules/`) from the `crewship-skills-setup` unit (the four pinned skills `kun`, `vision`, `security-audit`, and `api-anything` are linked directly from `/nix/store`, so a private skill with one of those four names does not override them on a Nix host).

The Nix home writes the global instructions only when `agent_instructions` is `true` in the host's config.
The public skills and rules follow `public_skills`; with no key, they stay current on a host that already has them.
Private skills and rules always install.
With `instructions_mode: append`, it writes the Crewship block only: text that you added outside the block stays in the backup, so put it in a rule file.

Undo: as root, run `blueprint/nix/takeover.sh --flake <fleet>#<name> --user <account> --undo`. It runs `system-manager deactivate`, starts UFW again if the Nix firewall stopped it, puts the home paths moved aside to `~/.local/state/crewship/pre-nix-backup` back as the account in place of the Nix home's links, and then runs `blueprint/nix/ansible-restore.sh`, which moves each file in `/var/lib/crewship/ansible-backup/` back to its path (so directories keep their owner) and enables each Ansible unit that the takeover disabled.

### What a Nix switch keeps running

The home switch has no `sd-switch`: its first run stopped every active user unit while the account's login sessions closed.
Instead, each home activation manages only the unit files of the home generation (`nix/home/crew.nix`); its own `default.target.wants`, `timers.target.wants` and `sockets.target.wants` folders say which units it enables.
It first stops managed units that left the generation or are no longer enabled, and only then reloads the user manager (`systemctl --user daemon-reload`), because a reload first makes systemd fail a removed timer instead of stopping it.
Then it starts enabled sockets (`rex.socket`), whose service starts on the first connection, and then starts enabled timers and new oneshot setup units together (so `After=`/`Wants=` ordering holds), and restarts enabled oneshot and long-running services whose unit text or `X-Restart-Triggers` changed.
The flake exports what every host gets as `lib.hostContract` (`nix/host-contract.nix`): the Rex unit files, the `sockets.target.wants/rex.socket` link and the `manageUserUnits` activation step that starts them.
A fleet repository checks its hosts with `hostContract.problems`, and the `host-contract` flake check fails when a Crewship home stops meeting it.
It never restarts `crewship-vnc.service`, which would end the review desktop session, or `fm-imessage.service`: after the units step, it rolls out the iMessage bridge with `imessage-deploy.ts` when a staged build differs.
A stopped timer stops before its service, so a running usage export or token report, also one started by hand, ends and does not start again.
Before it starts a timer that requires a check unit (the token suggestions receipt check), it runs the check again when the timer is stopped or the check changed; a refused check keeps the timer stopped and does not fail the switch.
Unchanged running services, login sessions, and the account's other units (such as `no-mistakes-daemon-*`, or units another home-manager profile links from `/nix/store`) stay up untouched, also when another tool puts a unit file under the name of a removed unit.
Each start, restart and stop waits for its systemd job, and a failed job fails the switch.
The step keeps a record of the units that may run (`~/.local/state/crewship/managed-user-units.json`).
After a failed switch the record also holds the units that the switch started, so the next switch runs the failed units again, and a rollback stops the new units and restarts the changed ones.
With `start_services: false`, or when the account has no user bus, the switch writes the units and their links and makes no systemd call.
It adds the units of the new generation to the record and keeps the record of the units that run now.
So the next switch with service management on stops the units that left and restarts the changed ones, also when a restart of the user manager already started the new units from their links.
A unit that changed while service management was off restarts at that switch also when the switch brings back its earlier text, because a restart of the user manager can have started the staged text.
The step is skipped in a dry run.
Running agent sessions and login sessions stay up, with two exceptions.
`nix/home/ci.nix` stops and disables the legacy user-level CI units (`forgejo.service`, `forgejo-dump.timer`, and `runner-up*`) after Home Manager's link-collision check and before `linkGeneration` when the native Nix system CI units take over; this step is skipped when the account has no user bus, and in a dry run.
The `retireDispatcher` step in `nix/home/crew.nix` stops the retired Cloudflare dispatcher (`cf-runner-dispatch.service`) when the account has a user bus, and deletes its unit and files.
The account has lingering on, so its user units run without a login.

### Automatic pull

`crewship-pull` switches a host to the `release` commit of the fleet repository. The fleet config runs it from a timer; each tick does this:

1. Fetch `release` with the host's read-only deploy key. Stop when the host already handled that commit, healthy or not: a bad commit costs one rollback, never a loop.
2. Wait until the host is idle: no container, no crew agent in a turn, and io pressure (`full avg60`) at most 40. After `CREWSHIP_PULL_MAX_WAIT` seconds (default 21600) it switches anyway.
3. Switch system with `max-jobs 0` (a cache miss fails the switch) and the home with `NIX_CONFIG='max-jobs = 1'` and `-b crewship-bak` (backing up pre-existing Ansible shell profiles).
   The home needs one local job because home-manager builds some files that no cache serves, and its activation's `nix-env` builds the user environment.
   `NIX_CONFIG` reaches that `nix-env`, which reads `max-jobs = 0` from `nix.conf` otherwise.
   A changed `/etc/nix/nix.conf` restarts `nix-daemon`.
4. After `CREWSHIP_PULL_SETTLE` seconds (default 20), check `system-manager.target`, its units, and `systemctl start crewship-verify.service` (which fails if any expected unit, disk, or firewall check fails, including a refused firewall ruleset). Any failed unit or verification check rolls back both generations.
   Before the verification, it restarts `crewship-sysctl` to load the declared sysctl files again.
   A hand-run `ufw enable` loads `/etc/ufw/sysctl.conf`, which sets `log_martians` to 0, and without this every later pull rolls back until a reboot.

Hosts only read the fleet repository; its workflows are the only writers.
Set the fleet with `CREWSHIP_PULL_FLEET` and `CREWSHIP_PULL_HOST`, and the deploy key with `GIT_SSH_COMMAND`.
The unit keeps its state in `/var/lib/crewship-pull` (the handled commit in `rev`).
Read the result with `journalctl -u crewship-pull`: `healthy`, `wait: <reason>`, or `rolled back`.

### Roll back

A failed pull or `blueprint/nix/bootstrap.sh` switch (including a failed `crewship-verify.service`) rolls back by itself. It returns the system profile and the home to the generations from before the run, activates them, starts UFW again with the SSH ports allowed when the older system has no Nix firewall, restores any backed-up old paths from `~/.local/state/crewship/pre-nix-backup` as the account, and exits 1, so the unit shows failed.
The home goes back through `crewship-home-rollback` in the failed generation, with the failed and the old generation as arguments.
The script names the failed generation as current, so the activation of the old generation sets the home profile back and removes the links of the failed generation.
When the old generation has no `crewship-home-rollback` of its own, its activation only starts timers. The script then stops the units that the failed switch started and restarts the units that it changed. With service management off, it only keeps them in the record.
A pull runs the `crewship-pull` of the system generation from before it. A copy older than `crewship-home-rollback` runs the old home's `activate` and leaves those units as they are, so make the first switch to these generations with `blueprint/nix/bootstrap.sh`.
To go back by hand after a good switch, as root first keep the path of the Nix `nft` with `nft_bin=$(readlink -f /run/system-manager/sw/bin/nft)`, because the older generation may not have it. Then run `nix-env -p /nix/var/nix/profiles/system-manager-profiles/system-manager --rollback`, `/nix/var/nix/profiles/system-manager-profiles/system-manager/bin/activate` and `CREWSHIP_NFT_BIN="$nft_bin" blueprint/maintenance/crewship-firewall-release --if-unmanaged`, which starts UFW again when that generation has no Nix firewall. As the account, run `G=$(readlink -f ~/.local/state/nix/profiles/home-manager); NIX_CONFIG='max-jobs = 1' "$G/crewship-home-rollback" "$G" <old generation>`, because the old generation's `nix-env` builds the user environment again when the store no longer has it.
The pull does not retry a commit it handled, so push a fixed commit to `release` to move on.
To leave Nix and go back to Ansible, use the undo step above.

#### Undo a first switch

A host's first switch has no generation from before it, so `bootstrap.sh` cannot roll back.
It runs `blueprint/nix/first-switch-undo.sh --user <account>` instead when a step of that switch or its verification fails.
Before that switch it copies `/etc/passwd`, `group`, `shadow` and `gshadow` to `/var/lib/crewship/first-switch/`.
It also lists the paths in the account's home, except `~/.cache`, `~/Dev` and the Nix and Crewship state folders, and notes which of `/etc/crewship` and `/var/lib/crewship` are new.
It also starts the `crewship-first-switch-undo` timer, which runs the same undo after 30 minutes (`CREWSHIP_FIRST_SWITCH_UNDO_AFTER`) when the run dies first, such as when the SSH session that ran it is cut.
When the verification passes, it stops the timer and deletes the copies.
The undo does these steps in order:

1. When the account had no home generation before the switch, it removes the new home's links into `/nix/store` and puts back the files that `-b crewship-bak` moved aside (`blueprint/maintenance/crewship-home-first-undo`). Then it removes `home-manager-path`, the home profile and each path that is not on the list, such as `~/.cargo/config.toml` and `~/.nix-profile`, and puts back the paths from `~/.local/state/crewship/pre-nix-backup`.
2. It runs the system profile's `deactivate`. This removes the managed `/etc` files, puts back each `.system-manager-backup` file (such as `/etc/nix/nix.conf`) and stops the managed units. Then it removes the profile.
3. It copies back the four account files, because `deactivate` locks every account that the config declared.
4. After a takeover, it runs `blueprint/nix/ansible-restore.sh`: each file in `/var/lib/crewship/ansible-backup/` goes back to its path, and each Ansible unit that `takeover.sh` disabled is enabled again. A rerun of `takeover.sh` then starts clean.
5. It reloads systemd, restarts `nix-daemon` and removes each new folder that is empty.

### Nix store checks inside an appimage-run worker

On a host where the Infinitary worker runs under `appimage-run`, every crew shell runs inside the worker's bubblewrap sandbox (nixpkgs `build-fhsenv-bubblewrap`).
That sandbox mounts a tmpfs over the system glibc's `etc/` and adds the links `ld.so.conf` and `ld.so.cache`, so the sandbox shows two files that the store path does not hold.
The store on disk stays intact, and builds are not affected, because the Nix daemon reads the real store.
A Nix client hashes the path itself, so inside the sandbox it hashes the changed view:

- `nix store verify` and `nix-store --verify-path` report `was modified`.
- `nix-store --export` stops with `hash of path ... has changed`, so a closure export that holds this glibc fails.
- `nix copy` to a file cache (`file://`) exits 0, but the cache holds the changed bytes and fails its own verify.

Do not run `nix-store --repair-path` for this: it writes the same bytes again, and the sandbox view stays the same.
Run the client in the user service manager instead, which is outside the sandbox, and verify every copy destination:

```bash
p=/nix/store/<hash>-glibc-<version>   # or any closure that holds it
systemd-run --user --pipe --wait --collect --quiet -- nix store verify --no-trust "$p"
systemd-run --user --pipe --wait --collect --quiet -- nix-store --export $(nix-store -qR "$p") > closure.export
systemd-run --user --pipe --wait --collect --quiet -- nix copy --to "file://$PWD/cache" "$p"
systemd-run --user --pipe --wait --collect --quiet -- nix store verify --no-trust --store "file://$PWD/cache" "$p"
```

`--pipe` passes standard input and output through, so a redirect such as `> closure.export` works, and the unit returns the command's exit code.
Give absolute paths, as `$PWD` does above, because the unit does not start in the current folder.
To see whether a shell is inside the sandbox, list the `etc/` folder of the glibc path that the error names: `ld.so.conf` there means the sandbox view.

### Host module options

`nix/system/host.nix` exposes five option groups beside `crewship.config`:

- `crewship.host` (`uid`, `group`, `architecture`, `distribution`, `distributionVersion`, `allowUnsupportedOs`, `dataMount`, `userSudo`, `manageProfilePath`, `sshPorts`, `tailnetAddress`, `tailnetHost`): typed host values that replace live-host Ansible probes and feed build-time assertions.
- `crewship.lockdown` (`privateHomeAndTokens` for mode `0700` on home and token directories, `sysctl` for `fs.suid_dumpable = 0` and `log_martians = 1`, `tmpMounts` for hardened `/tmp` and `/var/tmp` mounts, `firewall` for the boot-persisted nftables ruleset and 5-minute listener watch, and `sshd` for SCR-581 fix 11 OpenSSH hardening).
- `crewship.rustRamDisk` (`enable`, `mountPoint`, `size`, `minMemory`, `uid`): capped tmpfs mount, hourly prune timer, and conditional Cargo `target-dir` wiring for hosts with at least 240 GiB of RAM.
- `crewship.blaze` (`enable`, `home`, `uid`, `group`, `minMemory`): prebuilt Blaze `0.20261105.4` with its pinned `nightly-2026-10-27` Rust toolchain and standard-library source archive (enabled by default on `x86_64` hosts), a 16 GiB `ConditionMemory=>=240G` RAM-backed XFS (`reflink=1`) cache at `~/.cache/blaze` with `gc.json`, an offline boot-time toolchain seed service (`infinitary-blaze-seed.service`), and an hourly `blaze cache gc` prune timer (`infinitary-blaze-prune.timer`).
- `crewship.ported`: Ansible task files already ported to native Nix; `nix/render.py` skips their own tasks while still walking unported nested imports.

### Rust RAM disk

On hosts with at least 240 GiB of RAM (matching 256 GB machines where Linux reports ~247 GiB `MemTotal`), `nix/system/rust-ram-disk.nix` mounts a 24 GiB `tmpfs` at `/var/cache/infinitary-rust-build` (`mode=0700`, `nosuid,nodev`, `nr_inodes=2M`) and enables an hourly `infinitary-rust-prune.timer`.
The mount, prune service, and prune timer all carry `ConditionMemory=>=240G`, so smaller hosts skip them cleanly and keep Rust builds on disk.
`infinitary-rust-prune` removes untouched `incremental/` entries after 6 hours, untouched deep build files after 24 hours, and oldest artifacts from 80% down to 60% of the cap, logging each run under syslog tag `infinitary-rust-prune`.

`crewship.rustRamDisk.uid` sets the numeric UID that owns the mount and runs the prune service; it defaults to `crewship.host.uid`.
When crew sessions run under a separate worker account instead of the Crewship account, set `crewship.rustRamDisk.uid` to that worker's UID in the fleet config (and remove any pre-existing hand-made `/etc/fstab` entry or `/etc/systemd/system/infinitary-rust-prune.{service,timer}` files before switching so `system-manager` owns the units).
Home Manager manages only the Crewship account's `~/.cargo/config.toml`: it writes `target-dir = "/var/cache/infinitary-rust-build/target"` while the account can write the mounted tmpfs and removes that managed line otherwise (leaving any user-chosen `target-dir` untouched), so a separate worker account named by the `uid` override needs its own `target-dir` line.
Set `crewship.rustRamDisk.enable = false` to opt out on a host.

### Temporary directory hardening

`nix/system/tmp-hardening.nix` mounts `/tmp` as tmpfs with `nosuid,nodev,noexec`, bind-mounts `/var/tmp` with `nosuid,nodev,noexec`, and sets `fs.suid_dumpable = 0` on NixOS hosts through `boot.kernel.sysctl`.
The module is standalone, so standalone NixOS hosts can import the file directly; Crewship Nix hosts import it from `base.nix`.

`crewship.lockdown.tmpMounts.tmpNoexec` defaults to `true` and is set to `false` on the `agents` profile, because the app sandbox binds its home from `/tmp/cf-sandbox.*` and a bind mount inherits `noexec`.
With `tmpNoexec = false` the module leaves the host `/tmp` mount alone and still hardens `/var/tmp`.
Set `crewship.lockdown.tmpMounts.enable = false` to opt out on a host.

On the `agents` profile, `nix/system/agents-system.nix` also enables `tmp-inode-guard.service`, its 30-minute `tmp-inode-guard.timer`, `/usr/local/sbin/tmp-inode-guard`, and `/usr/local/share/tmp-inode-guard/UNDO`.
When `/tmp` inode use reaches 60% (`crewship.tmpInodeGuard.thresholdPercent`), the guard removes stale, unopened throwaway test entries older than 12 hours (`crewship.tmpInodeGuard.ageMinutes = 720`).
Set `crewship.tmpInodeGuard.enable = false` and switch to disable and remove the Nix-managed guard.
### Blaze and RAM store

`nix/pkgs/blaze-offline.nix` packages prebuilt Blaze `0.20261105.4` (`blaze` and `blaze-engine` for `x86_64-unknown-linux-gnu`) alongside its pinned `nightly-2026-10-27` Rust toolchain (`rustc`, `cargo`, `rust-std`, `rust-std-wasm32-wasip1`, `multirust-channel-manifest.toml`, and rustup component metadata) and standard-library source archive (`share/blaze/library`), because newer Blaze releases (`0.20261202.1` through `0.20261208.0`) do not ship a working `x86_64-unknown-linux-gnu` execution release yet (`indexable-inc/blaze#3407`, `#3588`).
`nix/system/blaze.nix` adds `blaze-offline` to `environment.systemPackages` on `x86_64` hosts so every account (including separate worker accounts) resolves `blaze` on `PATH` via `/run/system-manager/sw/bin/blaze`; the wrapper defaults `CARGO_TARGET_DIR` to a per-checkout directory under `${BLAZE_HOME:-${XDG_CACHE_HOME:-$HOME/.cache}/blaze}/build/<name>-<sha256[:32]>` so Blaze's `FICLONE` links stay on the XFS cache even when `~/.cargo/config.toml` sets a `tmpfs` `target-dir`, parallel worktrees stay isolated, and `blaze cache gc` collects them.
Home Manager updates `~/.local/bin/blaze` to point at `/run/system-manager/sw/bin/blaze` when `crewship.blaze.enable` is true and `runner_up.build_gate` does not own the shim, preventing any older administrator-only `blaze-bin` pin from shadowing it.

Because Blaze `0.20261105.4` requires `FICLONE` reflinks on `~/.cache/blaze` (which bare `tmpfs` does not support), hosts with at least 240 GiB of RAM mount a 17 GiB `tmpfs` at `/run/infinitary-blaze-ram` (`ConditionMemory=>=240G`), and `infinitary-blaze-ram-xfs.service` formats a 16 GiB sparse XFS (`reflink=1,crc=1`) image inside it, loopback-mounts it at `${crewship.blaze.home}/.cache/blaze` (`mode=0700`, owned by `${crewship.blaze.uid}:${crewship.blaze.group}`), and writes `gc.json` sized to the 16 GiB volume (`comfortable_gib=4`, `floor_gib=2`, `share_percent=80`) so the collector does not run at full pressure on a healthy cache.
The helper (`blueprint/maintenance/infinitary-blaze-ram-xfs`) runs as root on a path the account controls, so it never follows an account symlink as root: the account creates `~/.cache/blaze` and writes `gc.json` with its own rights, root mounts only on the opened directory when the account owns it, `mkfs.xfs` sets the volume's owner and mode, and the unmount acts only on the mount it made.
Smaller hosts skip both units cleanly and keep `~/.cache/blaze` on disk.
`infinitary-blaze-seed.service` runs as `${crewship.blaze.uid}` after the RAM XFS mount to symlink the pinned `nightly-2026-10-27-x86_64-unknown-linux-gnu` toolchain into `${crewship.blaze.home}/.blaze/toolchains/` and verify `blaze toolchain --json` offline without internet access.
`infinitary-blaze-prune.timer` runs `blaze cache gc` hourly as `${crewship.blaze.uid}` to keep the RAM cache bounded.

When crew sessions run under a separate worker account (such as `infworker`, uid `987`, home `/var/lib/infinitary-worker`), set `crewship.blaze.home`, `crewship.blaze.uid`, and `crewship.blaze.group` in the fleet config.
Set `crewship.blaze.enable = false` to opt out on a host; `aarch64` hosts default it to `false`.

Update path: `blaze-offline` is a pinned Nix package in `nix/pkgs/blaze-offline.nix` distributed to hosts via Crewship's Nix binary cache and `crewship-pull`.
Its release archive and standard-library archive are pinned in `nix/pkgs/pins.json` under `blaze-offline`.
The `blaze` lane of `.github/workflows/bump-nix-pins.yml` moves that pin daily to the newest Blaze release (prereleases included) that ships an `x86_64-unknown-linux-gnu` archive, is at least 72 hours old, and whose `SHA256SUMS` line matches GitHub's digest; it opens its own pull request on `chore/bump-blaze`.
Releases from `0.20261222.0` on publish no standard-library archive and drop `blaze cache gc` and the `toolchain` command, and on Linux they do not run C build scripts, so such a bump fails evaluation with a message until the package and `nix/system/blaze.nix` are ported to that layout.
