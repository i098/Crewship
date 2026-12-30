# Rex on your laptop and VPS

The Rex app on your laptop connects over SSH to the personal Rex server on your VPS.
Crewship keeps your agents, checkouts and model sign-ins on the VPS.

## Connect

1. Run `npx crewship init` on the laptop. Choose your existing Ubuntu server or size one with the guide.
2. On macOS 15 or later, accept the client install to use [Homebrew](https://formulae.brew.sh/cask/rex-app), or use the [official download](https://www.superlogical.com/rex/docs/installation). An existing app is reused.
3. Pick the guided SSH install or paste the printed installer command into a terminal on your VPS.
4. After setup, choose **Add Remote Host** in Rex. Enter your verified SSH alias or an address such as `ssh://dev@vps.example.org:2222`.
5. Open a terminal there. Run `rex whoami --json` and confirm the personal socket. Complete the [sign-in steps](../SETUP.md#resume-setup) as the Crewship user.

For an existing installation, read [Upgrade to Rex](upgrade-rex.md) first.

## Server

The base setup installs the pinned `rex` binary and the personal server with `rex.socket`.
An optional `rex` block in `.local/host.yml` adds bounded restarts and an optional tailnet listener:

```yaml
crewship:
  rex:
    channel: stable
    tailnet: false          # true starts the embedded tailnet listener with --tailscale
    tailnet_hostname: rex   # DNS label for the tailnet node
```

With the block, apply writes the account's `~/.config/systemd/user/rex.service` and `rex.socket` units and installs `~/.local/bin/rex-fleet`.
`ExecStart` names the `~/.local/bin/rex` link that the repository installer keeps on the newest release, so the unit text stays the same across releases.
The `rex.service` unit limits restarts to 5 starts in 15 minutes, so a crash loop stops instead of running forever.
`crewship.rex` is optional; omit it to keep the base setup without restart limits or a tailnet listener.
`channel` accepts only `stable`, the channel of the pinned release.
Apply starts `rex.socket` only when no Rex server answers; when a server already runs, apply enables the socket without touching it.
Apply never restarts a running Rex server: a changed unit takes effect at the next server start, and the task prints the command to restart it when no terminal work would be lost: `systemctl --user restart rex.service`.

### Tailnet

With `tailnet: true`, `rex.service` runs `rex server run --log-format text --tailscale --tailscale-hostname <name>`.
Rex serves its API on the tailnet as an embedded Tailscale node of its own, so the host `tailscale` profile is not needed.
The node keeps its state in Rex's state directory under `~/.local/state/rex/tsnet/`, so it stays enrolled across Rex restarts and reboots.
On its first start the node needs a login: `journalctl --user -u rex` shows the login request, and the node joins once a tailnet administrator approves it.
Rex gives each connected device shell access as the account, so restrict who can reach the node in your tailnet policy before you enable it, as [Reach a Mac without SSH](security.md#reach-a-mac-without-ssh-rex) says for the Mac.

### Fleet session

`rex-fleet` builds one Rex session named `fleet` with three windows:

- `workers`: `herdr session attach default`, the Herdr workspace, where you can open any worker and type to it.
- `status`: one plain line per Firstmate task, newest first, from `<Firstmate home>/state/*.status`.
- `server`: disk, memory and load.

`rex-fleet` does nothing when the session exists; `rex-fleet --rebuild` kills and recreates it.
Apply installs `rex-fleet` but never creates the session.

### Rollback

Remove the `crewship.rex` block, then remove the custom units and builder if the next apply keeps the base setup:

```bash
systemctl --user disable rex.socket
rm ~/.config/systemd/user/rex.service ~/.config/systemd/user/rex.socket ~/.local/bin/rex-fleet
systemctl --user daemon-reload
```

The running server keeps going until it stops; it does not start again by itself after that.
The `rex` program stays for Firstmate's Rex backend.
Stopping the server ends the programs in its terminals.
To leave the tailnet, remove the node in the tailnet admin console and delete `~/.local/state/rex/tsnet/`.

## Run a crew

In the default workspace on the VPS, run:

```bash
cd ~/Dev/firstmate
exec omp
```

On hosts with the locked-down agent account (`crewship.lockdown.agentUser.enable = true`), start Rex crewmate sessions through the agent launcher instead:

```bash
crewship-agent-session omp
```

The launcher runs omp as the unprivileged `agent` account inside `/srv/agent/work`.
Before each session it copies your omp, no-mistakes, Claude and skill settings into the agent state folder, without session logs, databases, cloned repositories or the Claude login.
Firstmate itself still starts in `~/Dev/firstmate` under your own account, as above, because its inbox, reply and message services keep its live state there.
Sessions reach only localhost, unless the host sends the `agent` account's web traffic through a local proxy (`crewship.lockdown.agentUser.hostWebProxy = true`).
`crewship-agent-session bash` gives an agent-owned shell in the same work folder.

Firstmate runs in the first tab.
Each secondmate gets its own session with its crewmates below it.
Choose **All Tabs** for that order or **Activity** to group tasks by state and see each agent's current step, wait reason and error.
Use the arrow keys and Enter to open an agent.
See [sidebar settings and progress](configuration.md#rex-sidebar) for icon and status settings.

![The whole Rex window on a Mac. On the left, the Activity sidebar groups agents as Blocked, Failed, Working and Done, with a permission wait message, an upstream error, a task at 1/3 with its current step, a build, and a finished task and supervisor. On the right, the full terminal of the selected Design notes agent shows its request, to-do list, file edit and running preview script.](images/rex-sidebar.png)

## Troubleshooting

On the VPS, run `systemctl --user status rex.socket` and `rex --autostart=false whoami --json`.
If the socket is missing, rerun `"$HOME/Crewship/ship.sh" switch`.
If the app cannot connect, verify SSH with the same non-root account, host and port.
Do not forward an SSH agent or expose a public Rex listener.
