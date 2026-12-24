# Migration and recovery

## New-device sequence

1. Start with a supported Ubuntu installation and working SSH/sudo access. `blueprint/cloud-init/user-data.yaml` installs initial OS prerequisites; it does not create credentials, log in to services, or clone this private repository.
2. Install Crewship and complete setup through the [Quick start](../README.md#quick-start).
3. Confirm Herdr's user service and executable agree. Both resolve to the versioned release that the switch installed (see [Latest releases](dependencies.md#latest-releases)).
4. Authenticate agent/provider CLIs under the configured operator account (for omp, see [Sign in](omp.md#sign-in)). Confirm the configured models exist for that account. Recreate per-project approval/trust choices instead of copying a global auto-approval list.
5. If selected, authenticate Tailscale as a new device and review its ACL/SSH policy. Installation alone does not authorize incoming connections.
6. If selected, open the desktop through an SSH tunnel and sign in using the one persistent browser profile. Never transfer a cookie database or copy the old browser directory.
7. Restore project source and data through their own workflows. Only then register projects/work with Firstmate or re-enable autonomous fleet tasks.

Do not point two machines at the same live session, task registry, browser profile, or database directory. A Herdr layout is not a process checkpoint. Shells, agents, and servers restart from their own durable inputs.

## Troubleshooting

```bash
./ship.sh survey    # actionable diagnostics
./ship.sh plan      # preview what a switch would change
```

- **`fleet guards require the docker and firstmate profiles`**: enable both profiles in `.local/host.yml`.
- **Spawn refused by the memory floor**: follow the [memory check guidance](configuration.md#commands).
  To change the floor, edit this repository's `blueprint/config/spawn-memory-floor-mb` and rerun `./ship.sh switch`.
  Every switch rewrites the Firstmate checkout's copy, so an edit made only there is reverted.

### Decision dispatch stops

When the decision queue reaches its attempt limit, it saves a supervisor inbox note for the open decision.
The next queue tick retries a failed wake without spawning another worker.
Existing `stuck` records do not generate new wakes.

Read the current decision with `bin/fm-decision-queue.sh handoff <id>`.
If the decision is no longer open, acknowledge the inbox note without sending a question.
Read the current findings before you use `ask <id>` to send the cause, permitted options, and your recommendation.
Keep lines short. Separate the reason and each numbered option with a blank line.
The bridge sends each paragraph as a separate bubble. Reply to the last bubble.
Use `await <id> --timeout 0` to read a reply to that question.
Use `resolve <id>` only with an explicit, permitted instruction.
A deferral or an unclear reply leaves the decision open.
The handoff does not grant a waiver or change the validation checks.

## Desktop access

The desktop is opt-in, loopback-only, and password-authenticated. After the first switch installs its packages and creates `~/.vnc`, configure the credential as the operator with `tigervncpasswd ~/.vnc/passwd`, set mode `0600`, and rerun apply. Missing or unsafe credentials stop provisioning before listeners are enabled. With the default `novnc_port: 6080`, forward the port from your client:

```bash
ssh -L 6080:127.0.0.1:6080 operator@host
```

Use your actual SSH alias/account, then open `http://127.0.0.1:6080/vnc.html` locally and enter the VNC password. SSH protects transport; VncAuth also protects against other local accounts. Do not open port 6080 to the public internet. `vnc-chrome` uses only the provisioned account's `~/.vnc-chrome-profile`; create logins on that device rather than copying an existing profile.

For a changed display/session configuration, restart VNC explicitly only when the desktop is idle. That terminates every process inside the display. Provisioning reports this requirement rather than silently restarting a working desktop.

## App and fleet state

This repository reconstructs the environment, not a host's live operations:

- Firstmate source and dispatch choices are installed; its private backlog, charter briefs, project registry, session lock, and operational history are not.
- Other agent runtimes on the old host own their own queues, schedules, recovery policy, and outbound authority. Restore their reviewed source and fresh configuration separately; do not automatically resume publishing jobs merely because a device was rebuilt.
- Project-specific services need their own environment files, source revisions, migrations, and data restores. A cache directory containing a running executable is not an installation artifact.
- Docker named volumes are durable data. Back them up with database-aware tools and verify a restore independently. Do not copy `/var/lib/docker` between running daemons or assume an unused volume is disposable.

The included PostgreSQL/Redis Compose services are empty development examples. They do not supply an application's schema or import production data.

## Model/proxy errors

For `thinking`/`redacted_thinking` replay errors, inspect the complete request path. Prefix-bound reasoning can fail even when the opaque thinking fields are unchanged: an intermediary may have rewritten earlier messages, system text, or tool schemas. Preserve request bodies, route affinity, and signer identity; do not strip reasoning as a generic workaround.

The inspected local Headroom/pxpipe fixes, version/hash guards, and offline regressions are in [proxy-fixes](../blueprint/patches/proxy-fixes/README.md). Default fresh Crewship agent configuration does not import machine-specific proxy URLs. Providers can be used directly; installing the optional proxies and their credentials is a separate, deliberate operation.

Never upload a raw failed HTTP request to a public issue or this repository. Such files contain prompts and may include secrets in tool output. Share only sanitized block shapes, lengths, hashes, provider/version information, and error classifications.

## Drift and upgrades

Run `./ship.sh plan` before a switch; it lists the units and files the switch would change. A tool changes version only when the bump-nix-pins job moves its pin. An unmanaged executable at a managed command path is a refusal, not permission to overwrite it. Firstmate refuses dirty or independently advanced checkouts. Preserve that work and decide whether to update the configuration or move to a separate clean checkout.

See [Updating an existing host](omp.md#updating-an-existing-host) for omp preferences and [omp setup](omp.md#what-the-recipe-sets-up) for model override merging.

A second `./ship.sh switch` with no change keeps the same generation.
Runtime application activity, deliberate self-updates, and changed package indexes can create real drift; investigate it rather than weakening the check or forcing a reset.

### Upgrade a host from a 0.4 release

A 0.4 release set up its host with an Ansible playbook.
Its unit files start with `# Ansible managed`.
Releases after 0.4 do not include that playbook, so `./ship.sh switch` stops on such a host and shows a link to this section.

Reinstall the host with the Nix installer on a clean Ubuntu installation. Do these steps in this sequence:

1. Stop each agent session. Make sure that no pipeline run is active.
2. Back up `~/Crewship/.local/`, `~/Crewship/blueprint/skills/private/`, `~/Crewship/blueprint/rules/private/`, and the project data that the [App and fleet state](#app-and-fleet-state) list names.
3. Install a supported Ubuntu release on the host, or on a new host.
4. Run the [curl installer](install.md#install). Then copy the backed-up files back into `~/Crewship` and run `./ship.sh switch` again.
5. Run `./ship.sh survey`. Make sure that `crewship-verify: ok` shows.

If a step of the first switch fails, the switch undoes itself, as [Undo a first switch](agent-host-move.md#undo-a-first-switch) says.
To move the agent homes to the new host, follow [Moving the agents to a new host](agent-host-move.md).

The v0.4.12 tag keeps the old in-place way: its `blueprint/nix/takeover.sh` moved the playbook's files aside and switched the same host to Nix.

A host installed before the Crewship rename (`code-factory`) must first do the rename migration with its 0.4 release.
The v0.4.12 tag has that migration and its full old-to-new table in `blueprint/ansible/tasks/rename.yml`.

The Compose project is now `crewship`, so Compose and the devcontainer use new volume names. The old volumes stay; copy their data by hand if you need it. The containers of the project under the old name keep their ports, so stop them before the first `up` under the new name: run `docker compose ls` to find the old project name, then run `docker compose -p <old project> down`.

## Resource limits and cleanup

Compose caps CPU, memory, swap, and process counts. Native parallel builds still need a concurrency budget suitable for the machine. Do not globally override Firstmate's task-owned build-cache paths with a shared unlimited Rust target directory; that bypasses normal task teardown.

The browser timer only closes eligible idle disposable AXI sessions. It neither prunes caches nor handles a hung bridge by force-killing it. A pending graceful shutdown stays visible for inspection. Source files, dirty worktrees, project data, and persistent browser state are not cleanup targets.

Disable a managed timer without deleting its script or state:

```bash
systemctl --user disable --now chrome-autoprune.timer
```

Keep the host's SSH access path intact while changing networking. In particular, changing one Tailscale preference should use `tailscale set`, not an unreviewed `tailscale up --reset`.
