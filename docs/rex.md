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

## Run a crew

In the default workspace on the VPS, run:

```bash
cd ~/Dev/firstmate
exec omp
```

Firstmate runs in the first tab.
Each secondmate gets its own session with its crewmates below it.
Choose **All Tabs** for that order or **Activity** to group tasks by state.
For a live two-line view, run `rex-crew` in another tab on the VPS.
Use the arrow keys and Enter to open an agent.
See [sidebar settings and progress](configuration.md#rex-sidebar) for icon settings and the split-pane command.

## Troubleshooting

On the VPS, run `systemctl --user status rex.socket` and `rex --autostart=false whoami --json`.
If the socket is missing, rerun `"$HOME/Crewship/ship.sh" launch`.
If the app cannot connect, verify SSH with the same non-root account, host and port.
Do not forward an SSH agent or expose a public Rex listener.
