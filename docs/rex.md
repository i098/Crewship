# Rex

[Rex](https://www.superlogical.com/rex/) is a terminal server: its sessions, windows and panes keep running when a client disconnects, and Firstmate can run its workers in Rex tabs (`rex` in Firstmate's `config/backend`).
The repository installer puts the `rex` program in `~/.local/bin/rex` for the default Rex backend ([Dependencies](dependencies.md#latest-releases)).
That alone starts a server only when a `rex` command finds none.
A `crewship.rex` block also installs `rex` and runs the account's Rex server as a user service:

```yaml
crewship:
  rex:
    tailnet: false            # true: also serve Rex on the tailnet
    tailnet_hostname: rex     # the tailnet device name when tailnet is true
```

Apply then does the following, and restarts nothing:

| Step | Detail |
| --- | --- |
| Units | `~/.config/systemd/user/rex.service` and `rex.socket`, with the settings Rex's own package ships. `ExecStart` names `~/.local/bin/rex`, so the unit stays the same when the installer moves the link to a newer release. |
| Socket | `rex.socket` is enabled for the account, so the first `rex` command starts the server and it stays up. When a Rex server already runs, apply only enables the socket; it takes over at the next login or boot. |
| Bounded restarts | `rex.service` stops a crash loop after 5 starts in 15 minutes. The package's own unit (5 starts in 10 seconds with a 5-second restart delay) never stops one. |
| Tailnet | With `tailnet: true`, `rex.service` runs `rex server run --log-format text --tailscale --tailscale-hostname <name>`. |
| Fleet session | `~/.local/bin/rex-fleet` builds a `fleet` session (see below). |

A changed unit, or a newer `rex` release, waits for the next Rex server start, because a restart ends the programs in its terminals.
Apply says so when a unit changed; restart it yourself when no work would be lost: `systemctl --user restart rex.service`.
On a host that already has Rex's apt package, these units in `~/.config/systemd/user` take the place of the package's own user units; remove the package when nothing else uses it, so that only one `rex` stays on the host.

## Tailnet

With `tailnet: true`, Rex serves its API on the tailnet as an embedded Tailscale node of its own.
It does not use the host's `tailscaled`, so the `tailscale` profile is not needed.
The node keeps its state in `~/.local/state/rex/tsnet/`, so it stays on the tailnet across Rex restarts and reboots.
On its first start the node needs a login: `journalctl --user -u rex` shows the login request, and the node joins once a tailnet administrator approves it.
Rex gives each connected device shell access as the account, so restrict who can reach the node in your tailnet policy before you enable it, as [Reach a Mac without SSH](security.md#reach-a-mac-without-ssh-rex) says for the Mac.

## Fleet session

`rex-fleet` creates one Rex session named `fleet` with three tabs:

- `workers`: `herdr session attach default`, the Herdr workspace, where you can open any worker and type to it.
- `status`: one line per Firstmate task, newest first, from `<Firstmate home>/state/*.status` (`FM_HOME`, else the Firstmate checkout under the workspace).
- `server`: disk, memory and load, every 5 seconds.

`rex-fleet` does nothing when the session exists; `rex-fleet --rebuild` kills it and makes it again.
Apply never creates the session.

## Check

```bash
rex version
systemctl --user status rex.socket rex.service
systemctl --user show rex.service -p StartLimitBurst -p StartLimitIntervalUSec -p ExecStart
```

`tests/test_rex.py` checks the units with and without the tailnet, that the installer picks `rex` for the block, and the fleet script against a throwaway root.

## Rollback

Remove the `crewship.rex` block, then:

```bash
systemctl --user disable rex.socket
rm ~/.config/systemd/user/rex.service ~/.config/systemd/user/rex.socket ~/.local/bin/rex-fleet && systemctl --user daemon-reload
```

The running server keeps going until it stops; it does not start again by itself after that.
The `rex` program stays for Firstmate's Rex backend.

Stopping the server ends the programs in its terminals; stop it last, when no work would be lost.
To leave the tailnet, remove the node in the tailnet admin console and delete `~/.local/state/rex/tsnet/`.
