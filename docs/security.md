# Security and export boundary

This repository is an allowlisted reconstruction recipe, not a copy of a home directory. Keeping the repository private does not make credentials safe to commit.

## Never export

- SSH private keys, GitHub tokens, Tailscale node identity or auth keys.
- OMP, Claude, Codex, or other provider authentication stores.
- Browser profiles, cookies, password stores, desktop login sessions, or VNC passwords.
- Agent transcripts, fleet task history, private project working trees, database files, or Docker volumes.
- `.env` files, Terraform state, runtime sockets, PID files, and caches.

A service unit can carry an inline API credential. Never copy such a unit verbatim. Recreated services must load credentials from a private runtime environment file, never from tracked unit contents.

## On a new host

Authenticate each CLI interactively under the account that will run it. Do not copy an old host's credential database to make a tool appear configured. GitHub repository access, model subscriptions, organization permissions, and tailnet membership are separate prerequisites; installing a binary does not grant them.

Only the following state moves between the operator's own hosts:

- Each Firstmate home's `data/` and `config/`: they move host to host over SSH (`rsync -a`, owner-only), never through Git, a registry, or an image, and only for the cutover and rollback syncs of [Moving the agents to a new host](agent-host-move.md).

Keep local credential files outside the checkout, in owner-only directories with mode `0700`; files should have mode `0600`.
Services should use `EnvironmentFile=` or Docker secrets, except for [iMessage credential loading](imessage.md#enable-it).
Do not put tokens into shell command arguments or public URLs.

The persistent desktop browser uses exactly one profile, `~/.vnc-chrome-profile`. Never clone, trim, archive into Git, or replace it. Log in on the destination device. The browser pruner excludes persistent profiles, attached browsers, and headed browsers.

## Remote access

Keep application and desktop listeners on loopback unless a reviewed deployment explicitly needs another binding.
The [password gateway](gateway.md) is opt-in and off until selected.
When enabled, it provides password access through a Cloudflare Quick Tunnel to the loopback ports.
The gateway opens no port on the host.
SSH port forwarding and Tailscale are the other ways in.
Do not publish a Docker socket or mount the host socket into an agent container; it grants host-level control.

### Laptop setup over SSH

Run `npx crewship init` or `bunx crewship init` on the laptop.
Run the installer and later setup commands on the target server.
The guide uses existing SSH keys from your SSH configuration or agent.
It does not create keys or collect, copy, or store SSH passwords or private keys.
It keeps host-key checks on and agent forwarding off.
Verify a new fingerprint against the provider console before accepting it.
Stop on a changed key; do not bypass the warning.
Approve the named server and install action before the guide connects.
If no usable key exists, use the manual server command from [Install](install.md#install).
Type any sudo password directly in the native terminal; never pass it through an agent or a saved answer.
GitHub and model-provider sign-ins remain manual on the server.

### Other remote access

Loopback is shared by local accounts. The optional desktop therefore requires an operator-created private VNC credential in addition to SSH transport. It never offers unauthenticated RFB access. Its service will not kill another desktop to claim an occupied display.

Tailscale is the private-network option. Its installation, authentication, and SSH authorization are separate steps. Join the tailnet interactively, then use `tailscale set --ssh=true` only if Tailscale SSH is wanted. The tailnet must also authorize the connection in its SSH policy. Do not use `tailscale up --reset` to change one setting on an existing machine.

On hosts that start services (`start_services: true`), `./ship.sh switch` sets the nftables firewall described below. The legacy Ansible path (`CREWSHIP_TAKEOVER_UNDO=1 ./ship.sh launch`) installs and enables a default-deny UFW firewall instead, in a lockout-safe order: it allows every SSH port from `sshd -T` (falling back to `22/tcp`) and, with `profiles.tailscale` enabled, allows `in on tailscale0` and `41641/udp`, verifies those rules are present in `ufw show added`, and only then sets default deny incoming, default allow outgoing, and enables UFW. Verification (`crewship-verify.service` on Nix hosts and `tasks/verify.yml` on Ansible runs) fails when no active host firewall is detected on a host that starts services. Provisioning does not rewrite `sshd` policy, account membership, or credentials. Review those changes separately before applying a new-host profile.

On Nix-managed hosts (`nix/system/edge-system.nix`), the firewall is one boot-persisted nftables ruleset at `/etc/nftables.d/crewship-firewall.nft`, loaded before `network-pre.target` (after `local-fs.target`, `ufw.service`, and `crewship-sshd-reload.service`, with `DefaultDependencies=false` on both units to avoid boot ordering cycles) by `crewship-firewall.service`: default-deny inbound, allowed SSH TCP ports from `crewship.host.sshPorts` (optionally restricted to `tailscale0` with `crewship.lockdown.firewall.sshOnTailnetOnly`), link-local DHCPv6 replies, and `tailscale0` plus `41641/udp` when `profiles.tailscale` is enabled.
Before loading on a switch, and at a boot with no accepted copy, `crewship-firewall.service` checks `sshd -T`, non-loopback live `sshd` listening sockets, and active or enabled `ssh.socket` listeners against `crewship.host.sshPorts` and refuses to load if a live SSH port is missing; each accepted load is persisted to `/var/lib/crewship/firewall-accepted.nft` so the existing rules stay in place and even a subsequent reboot loads the last accepted ruleset, while `crewship-verify.service` treats a mismatch between `/etc/nftables.d/crewship-firewall.nft` and `/var/lib/crewship/firewall-accepted.nft` as a health failure and triggers rollback in `bootstrap.sh`, `takeover.sh`, and `crewship-pull`. Add the missing port to `crewship.host.sshPorts` and switch again; a refused first switch has no earlier generation to roll back to, so add the port and run `blueprint/nix/bootstrap.sh` again. To replace the SSH port without a random refusal from unit reload ordering, do it in three switches: add the new port to `crewship.host.sshPorts` and switch; set `crewship.lockdown.sshd.ports` to the new port and switch; then remove the old port from `crewship.host.sshPorts` and switch.
On a host taken over from Ansible, `crewship-firewall.service` stops UFW's running rules with `/usr/lib/ufw/ufw-init force-stop` only after `table inet crewship_firewall` has loaded. UFW stays enabled in `/etc/ufw/ufw.conf`, so `ufw status` says inactive and `ufw.service` starts UFW at each boot before the Nix firewall stops it again. A host whose generation loses `crewship-firewall.service` without the release below therefore still boots with a firewall. Starting UFW applies `/etc/ufw/sysctl.conf`, which sets `log_martians` to 0, so `crewship-sysctl.service` runs after `ufw.service`. Starting Ubuntu's `apport.service` sets `fs.suid_dumpable` to 2, so `crewship-sysctl.service` also runs after `apport.service`, and an apport package upgrade, which restarts `apport.service`, restarts it too.
`blueprint/maintenance/crewship-firewall-release` starts UFW again when it is enabled and allows in UFW each SSH port of the accepted ruleset and of `sshd -T` that UFW's saved rules do not already name, so the host's own rule for a port stays. It allows a port from anywhere, as the Ansible firewall task does, or only on `tailscale0` when the accepted ruleset took SSH only there. It then applies `/etc/sysctl.d/98-crew-harden-2.conf` again and deletes the table and the accepted copy. When UFW fails to start or to report its status, an allow fails, or the table delete fails, it exits non-zero and keeps the table and the copy. A failure before the last allow also stops UFW again while the table is loaded, because UFW without the moved SSH port would close that port; without the table, UFW keeps running. `crewship-firewall.service` runs it when it stops. system-manager does not run the stop command of a unit that a switch removes, so `bootstrap.sh`, `crewship-pull` and `takeover.sh --undo` also run it after each system activation that leaves no `crewship-firewall.service`, a rollback included. An older `crewship-pull` without this step does not run it when it rolls back: the table then stays loaded until the next boot, and that boot starts UFW.
A 5-minute root timer (`crewship-listen-watch.timer`) checks listening sockets against loopback, DHCP/DHCPv6, configured SSH ports (unless tailnet-only), `crewship.host.tailnetAddress`, and Tailscale ports and logs unexpected public listeners. It skips UDP sockets on the kernel's ephemeral ports (`net.ipv4.ip_local_port_range`, 32768 to 60999 on Ubuntu) other than Tailscale's 41641: client sockets such as NTP polls and cloudflared's QUIC connections get their port there. A UDP service bound to another port in that range, such as WireGuard's 51820, goes unseen.
Hardened OpenSSH daemon settings (`crewship.lockdown.sshd.*`) are written to `/etc/ssh/sshd_config.d/00-crewship-hardening.conf` (sorting before cloud-init drop-ins) and verified with `sshd -t` and effective `sshd -T` checks before reloading `sshd` (and restarting `ssh.socket` on Ubuntu 24.04 when active).

### SSH to a Mac

Agents can reach an operator Mac with `ssh mac`. They use it to open links in the operator's browser and to control Mac apps. This is full control of the Mac as the Mac user: agents can pull things up in front of you, fetch any file, run commands, drive apps, and read and send messages. Turn it on only for a Mac that you accept that for. Crewship configures the host side. You configure the Mac side by hand, one time. Keep the Mac's name, address, and login out of this repository.

#### Host side: what apply does

Set the Mac's address and login in `.local/host.yml` only, never in `blueprint/config/default.yml`:

```yaml
crewship:
  mac_ssh:
    host: <Mac tailnet name or IP>
    user: <Mac login>
```

When `mac_ssh` is not set, apply skips this step. When it is set, apply does three things as the Crewship account:

- It generates `~/.ssh/id_ed25519_mac` with `ssh-keygen` (from `openssh-client`) if the file does not exist. It never replaces an existing key. Do not copy this key to another host; each host gets its own.
- It writes a `Host mac` entry between `crewship Host mac` markers at the top of `~/.ssh/config`, with `IdentitiesOnly yes` and `ConnectTimeout 5`. It does not change other entries.
- It writes a line for the Mac's `~/.ssh/authorized_keys` to `~/.ssh/id_ed25519_mac.authorized_keys` and prints it. The line is restricted with `from="<this host's tailnet IP>"`, so the key works only from this host. If the host is not on the tailnet yet, the line has a placeholder. Join the tailnet and run apply again to get the address.

Apply does not change the Mac.

#### Mac side: one-time setup

1. Install Tailscale on the Mac and on the host, and sign in to the same tailnet on both. Use the Mac's tailnet name or tailnet IP as `mac_ssh.host`.
2. On the Mac, open System Settings > General > Sharing, and turn on Remote Login.
3. Append the line from the host to the Mac's `~/.ssh/authorized_keys`. Copy the output of `cat ~/.ssh/id_ed25519_mac.authorized_keys` on the host. On the Mac, run:

   ```bash
   mkdir -p ~/.ssh && chmod 700 ~/.ssh
   printf '%s\n' '<the line from the host>' >> ~/.ssh/authorized_keys
   chmod 600 ~/.ssh/authorized_keys
   ```

The line holds only a public key. Do not put the private key `~/.ssh/id_ed25519_mac` on the Mac.

##### Optional: browser remote debugging without a prompt

With remote debugging turned on in `chrome://inspect`, a Chromium browser shows an "Allow remote debugging?" prompt for each new CDP connection. Only a person can click it. A browser started with `--remote-debugging-port` serves CDP on 127.0.0.1 with no prompt. Dia, a non-Google Chromium browser, allows the flag on its main profile.

[`tools/dia-debug/dia-debug`](../tools/dia-debug/dia-debug) runs every 15 seconds from a user LaunchAgent. When the browser runs without the flag and started less than 90 seconds ago (from the Dock, a link, login, or a self-update), the script quits it with SIGTERM and opens it again with the flag. SIGTERM is Chromium's graceful quit, so the browser restores the session. The script tries one time per browser process, so it never takes away a window that is in use. `dia-debug --now` relaunches the browser at any age. Another non-Google Chromium browser works after you change `BUNDLE` at the top of the script.

To install, run this on the Mac from a copy of this repository:

```bash
mkdir -p ~/.local/bin ~/Library/LaunchAgents
cp tools/dia-debug/dia-debug ~/.local/bin/
cp tools/dia-debug/local.dia-debug.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.dia-debug.plist
~/.local/bin/dia-debug --now
```

To verify, run `curl -s http://127.0.0.1:9222/json/version` on the Mac. On the host, run `ssh -N -L 19222:127.0.0.1:9222 mac`. Then connect to the `webSocketDebuggerUrl` from `curl -s http://127.0.0.1:19222/json/version`, with port 9222 changed to 19222.

To remove, run this on the Mac, then quit and open the browser again:

```bash
launchctl bootout gui/$(id -u)/local.dia-debug
rm ~/.local/bin/dia-debug ~/Library/LaunchAgents/local.dia-debug.plist
```

Risk: any local process on the Mac can control the signed-in browser without a prompt. The port is bound to 127.0.0.1 only.

##### Optional: Dia cookie sync

After `ssh mac` works, `ship.sh switch` offers this step once, with its own marker `~/.local/share/crewship/dia-cookies-offer-done`, even when the new-host questions are already done. Without a terminal it prints a hint to set `mac_ssh.dia_cookies` in `host.yml`. The answer is off unless you choose it. It needs the debug-port setup above, Python with `websocket` on the Mac, and at least one open tab in each Dia profile to export.

```yaml
crewship:
  mac_ssh:
    host: <Mac tailnet name or IP>
    user: <Mac login>
    dia_cookies: true
```

When `mac_ssh.dia_cookies` is true, apply installs [`tools/dia-cookies/dia-cookies`](../tools/dia-cookies/dia-cookies) to `~/.local/bin`, installs `python3-cryptography`, and enables the user timer `dia-cookies.timer` (every 30 minutes). Apply does not read the Mac. The timer runs `dia-cookies refresh`: it reads each profile's cookies through the debug port and keeps them on this host only. The files are mode 0600, encrypted with a key in `~/.config/dia-cookies/fernet.key`. Crewship never commits or uploads them, and apply and the unit never print cookie values.

`dia-cookies list` shows profiles and ages. `dia-cookies list <profile>` shows cookie names, never values. `dia-cookies get <profile> -o FILE` writes a mode 0600 file, and `-o -` prints values to stdout. A profile with no open tab keeps its previous export and `refresh` exits 3, which the unit accepts; any other failure exits 1 and fails the unit.

`dia-cookies import-fleet <profile> --domain SITE` merges that profile's cookies for the named sites into the fleet browser jar `~/.fleet-browser/cookies.json` and runs `fleet-browser sync`. It needs at least one `--domain`, never copies a whole profile, and leaves out Google hosts.

To remove it, set `dia_cookies` to false, run `systemctl --user disable --now dia-cookies.timer`, and delete `~/.local/share/dia-cookies` and `~/.config/dia-cookies`.

#### Optional: app control

Skip this part if agents only open links. To let an SSH session focus apps and type with `osascript` and System Events, give two permissions to `/usr/libexec/sshd-keygen-wrapper`. Every SSH session on the Mac runs under this program.

1. Open System Settings > Privacy & Security > Accessibility. Click `+`, press Command-Shift-G, type `/usr/libexec/sshd-keygen-wrapper`, and add it. Turn it on.
2. Do the same in Privacy & Security > Full Disk Access.

Screen Recording is a separate permission. Without it, `screencapture` over SSH fails. Add the same program in Privacy & Security > Screen Recording only if agents must take screenshots.

#### Verify

On the host, as the Crewship account:

```bash
ssh mac true && echo ok
```

The first connection asks you to accept the Mac's host key. Compare the fingerprint with the output of `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` on the Mac. To test app control, run `ssh mac "osascript -e 'tell application \"System Events\" to get name of first application process whose frontmost is true'"`. It prints the name of the app in front.

#### Safe use

The person at the Mac uses the same screen and keyboard. Keystrokes go to the app that is in front at that moment.

- Focus an app by its bundle identifier: `ssh mac open -b com.apple.Safari`. Do not rely on `tell application "…" to activate`; it can fail and leave another app in front. To find a bundle identifier, run `osascript -e 'id of app "Safari"'` on the Mac.
- Before each keystroke, read the bundle identifier of the app in front, and stop if it is not the expected app: `ssh mac "osascript -e 'tell application \"System Events\" to get bundle identifier of first application process whose frontmost is true'"`. Typing takes focus away from the person at the Mac, and text can go into the wrong window.
- To open a link, use `ssh mac open '<url>'`. It does not need app control.

#### Host move

A new host gets its own key; never copy `~/.ssh/id_ed25519_mac` from the old host.

1. Run apply on the new host with the same `mac_ssh` values. It generates a new key and writes the new line.
2. Add the new line to the Mac's `~/.ssh/authorized_keys`: at the Mac, as in step 3 of the setup, or from a host that already has access: `ssh mac 'cat >> ~/.ssh/authorized_keys' < new-host.authorized_keys`, where `new-host.authorized_keys` is a copy of the new host's line file. The line is public, so you can copy it with `scp`.
3. Run `ssh mac true` on the new host.
4. At cutover, remove the old host's line from the Mac's `~/.ssh/authorized_keys`. Each line ends with the comment `<user>@<hostname>`, the project name and the word `mac`; the hostname identifies the host. A key made before the Crewship rename carries the earlier project name. Keep the old line until the new host works.

### Reach a Mac without SSH (Rex)

Use Rex to run the Mac's local Aside CLI without SSH or Aside Pro Remote Control.
Crewship installs `rex` on the host in `~/.local/bin/rex`; see [Rex server](rex.md#server) for the optional server block with bounded restarts and a tailnet listener.
Make sure `rex` is on the host shell's `PATH`.
Install [the Rex app for macOS](https://www.superlogical.com/rex/docs/installation) on the Mac.
To use Aside, install its CLI on the Mac and sign in as the macOS user that runs Rex.
Make sure `aside` is on the `PATH` of that user's Rex terminal.
Use a tailnet with [MagicDNS and HTTPS enabled](https://tailscale.com/docs/how-to/set-up-https-certificates).
Tailscale publishes certificate names in a public log, so choose a device name that contains no private details.
Rex gives connected devices shell access as that Mac user, not just access to Aside.
To allow only the Crewship host, restrict access to the Rex node in your Tailscale policy before you enable it.

1. On the host, run `tailscale up` to join the tailnet.
2. On the Mac, open the Rex app. The app starts the Rex server.
   Go to **Settings > Server > Tailscale**.
   Set **Preferred Hostname** to the device name you chose.
   Keep **Limit access to your Tailscale account** on.
   Turn on **Serve over Tailscale** and sign in with the same Tailscale account as on the host.
   Check that **Limit access to your Tailscale account** is still on after a Rex or Mac restart.
   Wait for the HTTPS certificate to be ready, then copy the assigned address from **Settings > Server > Remote Address**.
   The assigned address can differ from the preferred hostname.
   See [Mac Settings](https://www.superlogical.com/rex/docs/reference/mac-settings).
3. On the host, replace the placeholders with the Rex node's DNS name and add it:
   Skip this command if `mac` already points to this Rex node.
   If `mac` belongs to a different host, choose an unused label and use it in the remaining commands.

   ```bash
   rex hosts add mac 'https://<mac-device>.<tailnet>.ts.net'
   ```

4. On the host, create a new session with `rex -S mac new --json`.
   Copy the returned session ID to replace `<session-id>` in each command.
   Run a read-only command to check the connection:

   ```bash
   rex -S mac send -s '<session-id>' 'uname -s'
   rex -S mac send-key -s '<session-id>' enter
   rex -S mac capture -s '<session-id>'
   ```

Run `capture` again if the command has not finished.
The output is `Darwin`.
If you installed Aside, repeat the three commands with `aside --help` in place of `uname -s`.
After you read the output, close only the session you created with `rex -S mac kill '<session-id>'`.

`rex run --wait` reports the exit status, but the terminal output goes away when its block closes.
Use `capture` in the open session to read the output.

### From a Mac to the host

The other direction, from the operator's Mac to the host, is also a manual setup on the Mac. Apply does not change it. Every host gets `mosh` (`mosh-server`) in the base packages.

Add a `Host` alias for the host to `~/.ssh/config` on the Mac. Set `User` to the host's Crewship account, so `ssh <alias>` and `mosh <alias>` log in as that account without `user@`:

```text
Host <alias>
  HostName <host tailnet name or IP>
  User <Crewship account>
```

mosh reads the alias too, because it starts its session over `ssh`.
Run these commands on the Mac:

```bash
ssh <alias>
rex -S ssh://<alias> ls
```

[Rex](rex.md) explains connecting a laptop. Keep the alias, the host's address and the account name out of this repository.

## Test sandbox

A test must never reach the live Herdr or TUIOS session or a host daemon. A no-mistakes test step once ran `tuios kill-session` against the live socket and ended the owner's session. The `agents` profile installs `~/.local/bin/cf-sandbox` (from [`blueprint/maintenance/cf-sandbox`](../blueprint/maintenance/cf-sandbox)) and the `bubblewrap` package, and it runs a command like this:

```bash
cf-sandbox [--no-net] [--bind PATH] [--ro-bind PATH] [--cwd DIR] -- COMMAND [ARG...]
```

Inside the sandbox the command has its own pid, IPC and UTS namespaces, so it cannot signal a host process. `HOME`, `XDG_RUNTIME_DIR` and `/tmp` are private directories under `$TMPDIR` (set `CF_SANDBOX_SCRATCH` to move them); they are removed on exit. The real home and runtime directory hold the live sockets and are not mounted. `/run` is empty, so the Docker socket and the user bus are gone. The variables `HERDR_*`, `TUIOS_*`, `DBUS_SESSION_BUS_ADDRESS`, `SSH_AUTH_SOCK`, `DOCKER_HOST` and `PI_CONFIG_FILES` are dropped. `/usr`, `/etc` and the system libraries are read-only. On a Nix host, the read-only `/nix/store`, `/nix/var/nix/profiles` and the `/run/current-system` link are there too, because `/usr/bin`, `/etc/static`, the system profile and `/usr/local/bin` profile tools point into the store or its profiles; `/nix/var` otherwise stays unmounted because it holds the nix-daemon socket. A Nix FHS environment, such as the one `appimage-run` makes, mounts the host `/etc` at `/.host-etc` and links `/etc` entries such as `ssl/certs` and `zoneinfo` into it, so `/.host-etc` is read-only too. The checkout is read-write, and `cf-sandbox` refuses to start when the checkout is or contains the real home or runtime directory; in a git worktree the shared git directory is read-only. Toolchains in the real home (`.nix-profile`, `.cargo`, `.rustup`, `.local/bin`, `.local/share/uv`, `.local/share/code-factory`, `.omp/puppeteer`, `.bun`, `.nvm`, `.pyenv`) are read-only (the bun package cache target is mounted read-only too), and the `uv`, `sccache` and cargo registry caches are read-write. Nothing else of the disk is mounted, because a read-only bind does not stop a `connect()` to a Unix socket. Add a path with `--bind` (read-write) or `--ro-bind`, or with `CF_SANDBOX_RW` and `CF_SANDBOX_RO` (colon-separated).

The network is shared unless you pass `--no-net`. Abstract Unix sockets belong to the network namespace, so use `--no-net` for a test that needs no network. This repository's own test step leaves the network shared, because one test fetches a release page from the registry. The sandbox gets a `git` identity of its own and no GitHub credentials.

How to use it:

- Workers: run every test, lint or build command that is not a plain read-only check as `cf-sandbox -- <command>`, from inside the worktree. This applies to any test that starts, stops or lists sessions.
- no-mistakes: this repository's [`.no-mistakes.yaml`](../.no-mistakes.yaml) sets `commands.test` to `scripts/test-affected`, which runs pytest under `cf-sandbox --`. On a host without the `agents` profile, such as a NixOS host, `cf-sandbox` is not on `PATH`, and `scripts/test-affected` runs the checkout's `blueprint/maintenance/cf-sandbox`. no-mistakes has no global setting that wraps the test command of another repository (its host-level `repository_overrides.<remote>.commands.<step>` accepts `nice` only), so add the same `cf-sandbox --` prefix to the `commands.test` of each repository you validate on the host.
- Real Herdr work still goes through [`tests/herdr-lab`](../tests/herdr-lab) on a named lab session; the sandbox does not replace it.

[`tests/test_cf_sandbox.py`](../tests/test_cf_sandbox.py) proves the boundary with fake sockets: a client that sends `kill-session` reaches a fake daemon outside the sandbox and none inside it.

## Host hardening

With `profiles.koncreet` on, every apply on a host that starts services (not the container worker image) installs [Koncreet](https://github.com/jimididit/koncreet) as `/usr/local/bin/koncreet` and renders `/etc/koncreet.conf` once, but nothing runs it. Koncreet is optional: when its release lookup, checksum, or download fails, apply prints a warning, skips it, and finishes the rest; a release installed earlier stays in place. It is a first-hour hardening toolkit: a sudo user with SSH keys, sysctl, swap, a journald cap, time sync, a ufw default-deny firewall, fail2ban on SSH, unattended security updates, and finally SSH with password and root login turned off.

Upstream supports Debian 12/13 and Ubuntu 22.04/24.04 only. `blueprint/patches/koncreet/ubuntu-26.04.patch` adds Ubuntu 26.04: it opens the OS gate and doctor, and restores the last fallback Koncreet uses to find your SSH client address for the fail2ban whitelist: 26.04 keeps no utmp, so `who -m` prints nothing, and the patch asks logind instead. The Ubuntu 26.04 change now lives in that patch file, which is the source of truth; upstream is [jimididit/koncreet](https://github.com/jimididit/koncreet). Apply layers the patch on each new release and prints which case it hit: applied; skipped because the release already supports 26.04; or skipped because it no longer applies, in which case Koncreet installs as released and refuses to run on 26.04 until the patch is refreshed. The patch never fails the apply.

`/etc/koncreet.conf` makes the account that ran `./ship.sh switch` the sudo user, installs the SSH keys it logs in with, and keeps SSH open (Koncreet always allows the ports sshd listens on). With the `tailscale` profile it also opens 41641/udp for Tailscale's direct connections. When apply ran as root, or as the Crewship account (which runs the agents and must not gain sudo), no sudo user is set: `user=` and `pubkey_file=` stay commented out until you fill in the operator's login. Apply never overwrites it; edit it there.

Run these commands once, by hand, on the server.
Keep the SSH session open until the last step works.
Crewship's firewall step already allowed SSH (and `tailscale0` plus `41641/udp` when `profiles.tailscale` is on) and enabled UFW, and Koncreet keeps existing UFW rules:

1. `sudo koncreet doctor`
2. `sudo koncreet --dry-run apply -c /etc/koncreet.conf`, and read the plan.
3. `sudo koncreet apply -c /etc/koncreet.conf`
4. Open a new SSH session as that user and run `sudo true`. Only when it works: `sudo koncreet ssh apply`. Test one more new session before you close the first. Not `sudo -v`: once the account is in the `sudo` group, `sudo -v` asks for a password even when sudoers grants it NOPASSWD, and a cloud account has none.

If something goes wrong (from upstream's README):

| Problem                          | Fix                                                                                                                   |
| -------------------------------- | --------------------------------------------------------------------------------------------------------------------- |
| Can't SSH after harden           | `sudo koncreet ssh undo`                                                                                              |
| Locked out by ufw                | Console: `sudo ufw disable`                                                                                           |
| Locked out by Nix nftables       | Console: `sudo nft delete table inet crewship_firewall`, then add the SSH port to `crewship.host.sshPorts` and switch |
| Banned by fail2ban               | `sudo koncreet fail2ban unban YOUR.IP`                                                                                |
| Undo baseline drop-ins           | `sudo koncreet baseline undo` (keeps users/swap/timezone)                                                             |
| Need the new user password       | `cat /root/USER.koncreet-password` (as root - save it before `ssh apply`)                                             |
| Forced password change fails     | `chage -d $(date -I) USER` then reconnect with your key                                                               |
| Too many authentication failures | `ssh -o IdentitiesOnly=yes -i ~/.ssh/your_key user@host`                                                              |

Logs: `/var/log/koncreet.log`. Backups: `*.koncreet.bak`. The provider's console, and `tailscale ssh` where Tailscale SSH is enabled, reach the host when sshd does not.

## Updates

See [Dependencies](dependencies.md) for tool release selection, download verification, and exceptions.
Checksums prove a download is the published artifact; they do not establish that a publisher is trustworthy.
Review added tools and installer behavior before adding them.
Ubuntu security updates remain an operating-system responsibility rather than freezing an entire vulnerable package index forever.

Back up project repositories and application data separately, using encrypted storage and an application-aware restore procedure. A successful environment bootstrap is not evidence that a database backup is recoverable.
