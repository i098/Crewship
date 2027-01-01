# Configuration

`.local/host.yml` is the single source of truth for one host. It is gitignored and owner-only (`0600`).

## Commands

| New name                     | Old name                     | What it does                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| ---------------------------- | ---------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `./onboard.sh`               | `./bootstrap.sh`             | Installs the repository tooling: the latest uv, then the locked Python environment. Changes nothing else on the host. |
| `./ship.sh dock`             |                              | Copies `blueprint/config/default.yml` to `.local/host.yml` with your user, home, and `~/Dev` workspace filled in. Never overwrites an existing file. On a terminal it shows one checklist of the opt-in features. Options: `--user`, `--home`, `--container`, and `--with NAMES`, which turns on the named opt-ins instead of asking (`--with none` for none). See [Profiles](#profiles) and the [crew board](board.md) for the choices. A choice brings what it needs: `docker` for `fleet_guards` and `project_databases`, `development` for `board`. |
| `./ship.sh inspect`          |                              | Does the one-time config rewrite below if needed, then checks the config against `blueprint/schemas/crewship.schema.json` and the cross-field rules below.                                                                                                                                                                                                                                                                                                                                                                                              |
| `./ship.sh plan`             |                              | Writes the [host flake](install.md#host-flake), builds it without a switch, and lists the units and files that would change against the running generation. Also performs the one-time config rewrite below. |
| `./ship.sh switch`           |                              | Does the one-time config rewrite below if needed, writes the host flake to `.local/host-flake/`, installs Nix on the first run, switches the host with `blueprint/nix/bootstrap.sh`, then runs `crewship-verify`. Asks for the sudo password when passwordless sudo is not available. On a host with no systemd (the container image) it switches the home only. Then follows the [new-host question rules](#new-host-questions). |
| `./ship.sh survey`           |                              | Checks expected tools and `gh` authentication, plus Firstmate memory as described below. Changes nothing except for the one-time config rewrite below.                                                                                                                                                                                                                                                                                                                                                                                                  |
| `./ship.sh setup`            |                              | Checks setup readiness; see the details below. Does not install or sign in.                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `crewship schedules`         |                              | Opens a read-only terminal view of local cron entries, systemd timers, and registered Firstmate checks.                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `scripts/ship.py`            |                              | The Python program behind `ship.sh`.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `scripts/provisions.py`      | `scripts/install_tools.py`   | Installs the public tools into the user-owned Crewship prefix.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |

`inspect`, `plan`, `switch`, and `survey` read `--config <path>` if you pass one, otherwise `.local/host.yml`. If `.local/host.yml` does not exist, `inspect`, `plan`, and `survey` fall back to `blueprint/config/default.yml` (user `coder`); `switch` refuses to run.

Run `"$HOME/Crewship/ship.sh" setup` from any directory after installation.
It reports three status lines: software, sign-ins, and fleet readiness, plus a Firstmate memory result when enabled.
It uses the same tool checks as `survey`.
With the `agents` profile enabled, it also checks GitHub authentication and requires a non-empty model list from `omp models --json`.
With the `firstmate` profile enabled, it checks the installed entry point, the new-host question marker, the Rex user socket, and available RAM.
The service check does not depend on `start_services`, which controls provisioning actions only.
Without the `firstmate` profile, the fleet line reports that Firstmate is not enabled.
Run it as `crewship.user`; another account gets unchecked states and a command to switch accounts.
It exits with status 1 while a required check is missing or fails, and status 0 when all required checks pass.
It does not start Firstmate, prove [worker capacity](capacity.md), or send a model request.
Run each printed recovery command, then repeat `setup`.
Recovery commands for `ship.sh` use absolute paths and preserve the selected config.
If only the terminal service is stopped, the recovery command starts its user unit without another apply.
A memory failure does not hide recovery commands for other pending setup steps.
`setup` accepts `--config <path>`; otherwise it reads `.local/host.yml` under the Crewship installation.
It requires an existing host config instead of using the default example.
Like the other config readers, it performs the one-time rewrite below when needed.

With the `firstmate` profile on, `switch`, `survey`, and `setup` also check available RAM against the worker spawn floor.
All three commands read `MemAvailable` from `/proc/meminfo`, not total RAM or swap.
They use [`blueprint/config/spawn-memory-floor-mb`](../blueprint/config/spawn-memory-floor-mb); see [Capacity](capacity.md#load-estimate) for sizing.
`switch` checks after the switch succeeds and before the [new-host questions](#new-host-questions).
Below the floor, or when available RAM cannot be read, all three commands return a failure status.
`switch` does not open the questions when this check fails.
The installed software stays in place.
When RAM is below the floor, free memory or add RAM, then run the command again.
If the read fails, check that `/proc/meminfo` is readable and contains a valid `MemAvailable` value.
Correct that problem, then run the command again.
A passed memory check does not prove authentication or network access.

The next config read rewrites an old root key to `crewship` and prints one notice.
It keeps the original bytes in `<config>.bak` beside the config.
The rewritten YAML does not keep comments; the backup keeps them.
Both files have owner-only permissions (`0600`).
The second read changes neither file.
The rewrite keeps unknown keys and values; schema validation still rejects unsupported keys.
If both root names or an existing backup are present, the command stops without changing the config.
Keep an existing backup and move it aside before you try the rewrite again.
Host paths, unit names, and the compose image name do not change in this step.

## Schedule viewer

Run `crewship schedules` in a terminal after installing Crewship.
The viewer uses OpenTUI's native TypeScript API on Bun and a Python standard-library collector.
It never runs a job, writes a schedule, starts a service, or sends a model request.
Times show in the zone of the shared location, or the home zone, as [Time zone follow](imessage.md#time-zone-follow) describes.
Press `r` to refresh; the viewer does not poll while open.

Run `crewship schedules` in a Rex tab on the server.
The command is installed under `~/.local/bin`.
Opening the viewer leaves the other tabs alone.

Use arrows or `j`/`k` to select a row, and Enter to open or close its details.
Press `/` to enter search; press Enter or Escape to leave search entry.
Outside search entry, press `s` to cycle sources, `o` to cycle owners, and Escape to clear all filters.
Use Page Up and Page Down to scroll details.
Press `J` to read the selected service's last 40 journal lines, and `q` to quit.
Press `p` to show or hide raw systemd properties.
Each source command has an eight-second timeout; the collector process has a 75-second limit.
Narrow terminals show the job name and result first.
Failed jobs appear first; other jobs follow their next run time.
Results use red for failure, yellow for running, green for success, and dim text for unknown or skipped results.
The time and result columns show unknown values as `-`; owner labels keep `Unknown`.

The installation records its Firstmate home in `~/.config/crewship/schedules.json`.
`FM_HOME` or `--home DIR` overrides that home.
The viewer reads that home's `data/secondmates.md`; `--registry FILE` selects another registry.
Only registered home paths with matching `.fm-secondmate-home` metadata establish second-mate ownership.
The viewer resolves relative components and symbolic links before it compares home paths or matches ownership evidence.
Worker ownership stays Unknown without proof.
Checks come from `state/*.check.sh` in the selected home and every validated registry home.
The viewer reads only check names, paths, and file modes; it never reads script contents or trust files.
Each check shows the default five-minute watcher interval.
Checks use the same validated home ownership; unmatched homes remain Unknown.
Unresolved command expansions do not establish ownership; literal unit, working-directory, and listed-check paths remain valid evidence.

The inventory covers the current login's crontab and user timers, plus system cron and system timers.
It does not scan other logins, remote hosts, containers, unloaded timer files, or the child scripts under `/etc/cron.*`.
Cron history and results stay Unknown.
The Last column means the timer's last trigger, not service completion.
Details keep service start, exit, result, exit code, and success policy separate.
A nonzero exit can be successful under systemd's policy.
An `ExecCondition` skip appears as `Skipped`, not as a failure or missing history.
Read errors remain visible as rows; failed refreshes retain previous rows marked STALE.
Unreadable home identity metadata keeps cached checks stale without reading that home's state directory.
Home identity mismatches discard cached checks.
Registry removals discard cached checks from homes other than the selected home.
Control and format characters appear as visible code-point escapes in terminal filters and errors.
Purpose labels come from service descriptions, explicit `# Purpose:` comments, or known maintenance names.
Other labels use the script name for recognized interpreters, or the executable name.
For a leading `cd DIR && command`, the viewer uses DIR as working-directory evidence and resolves relative executable or script paths.
Other wrappers keep their executable names; the viewer does not inspect their child commands.

### Terminal panes

Open a tab in Rex and run the command for the view you need.
These tools are installed on the server. Setup does not open extra tabs.

| Command                 | View                                      |
| ----------------------- | ----------------------------------------- |
| `crewship schedules`    | Cron entries, timers and Firstmate checks |
| `usage-tui`             | Token usage                               |
| `crewboard-tui`         | Topics and messages                       |
| `crewboard-tui --queue` | Decision queues                           |
| `browser-tui`           | Browser sessions                          |
| `crewboard-tui --desk`  | iMessage front desk                       |
| `fleet-health-tui`      | Installed and latest versions             |
| `runs-tui`              | Validation runs                           |
| `lavish-tui`            | Board sessions                            |

## The host config

An excerpt with the defaults `./ship.sh dock` writes. The full document is [`blueprint/config/default.yml`](../blueprint/config/default.yml).
See [Model usage metadata](usage.md#installation) for the optional `crewship.usage` configuration.
See [Private token-saving suggestions](usage.md#optional-reader-installation) for the optional `crewship.token_suggestions` configuration.

```yaml
crewship:
  user: coder
  home: /home/coder
  workspace: /home/coder/Dev
  start_services: true
  enable_linger: true
  data_dir: auto # See Data disk below for path requirements and storage behavior
  profiles:
    agents: true # Chrome autoprune, AXI tools, browser defaults
    development: false # Rust, build tools
    sgrep: false # Semantic code search; builds with Rust
    firstmate: true # Firstmate clone + dispatch settings
    docker: false # Docker engine (group membership opt-in separately)
    tailscale: false # Daemon only; authenticate separately
    desktop: false # XFCE + TigerVNC + noVNC
    fleet_guards: false # Docker guard, reapers, storage guard and browser ladder
    project_databases: false # Optional per-project dev databases, helper and env seeder
    jj: false # Jujutsu (jj) for agents, colocated with git
    fdu: false # fdu, a fast gitignore-aware du for large worktrees
    vphone: false # vphone-linux checkout, a virtual iPhone for app tests
    # public_skills: true # Optional, set only in .local/host.yml: the public skills and rules; absent keeps them on a host that has them (omp.md#skills)
    # agent_instructions: true # Optional, set only in .local/host.yml: the global agent instructions; absent keeps them on a host that has them (omp.md#global-instructions)
    fleet_browsers: false # Browser ladder (obscura tier on 127.0.0.1:9222)
    chat: false # Concord (Discord) and slk (Slack) terminal clients
    gateway: false # Password gateway + Cloudflare Quick Tunnel
    forgejo: false # Self-hosted Forgejo on 127.0.0.1:20250 (tailnet HTTPS with Tailscale)
  gateway:
    allow_hours: 24 # How long an address stays allowed after the password
  fleet:
    # max_trees: 32      # Treehouse worktree cap; default scales with the host, see Worktree cap
    docker_guard:
      stopped_hours: 24 # Remove a stopped container this long after it exits
  infinitary:
    account: "" # The account Infinitary runs as for install and update; empty uses `user`
  firstmate:
    url: https://github.com/kunchenguid/firstmate.git
    backend: rex # New Firstmate checkouts only
    # checklist:          # Optional; set only in .local/host.yml
    #   repo: owner/private-repo
    #   path: checklist.md
  # mac_ssh:              # Optional; set only in .local/host.yml. See security.md#ssh-to-a-mac
  #   host: <Mac tailnet name or IP>
  #   user: <Mac login>
  #   dia_cookies: true    # Optional; Dia cookie sync. See security.md#optional-dia-cookie-sync
  # skills:               # Optional, off when absent (removing it removes the skills and rules an earlier fill added); set only in .local/host.yml. See omp.md#skills
  #   private_source: git@github.com:owner/private-skills.git   # or an absolute local path
  #   private_ref: main   # Optional git branch, tag or commit; the default is the remote HEAD
  # imessage:             # Optional, off when absent; set only in .local/host.yml. See imessage.md
  #   owner: "+<country code><number>"
  #   owner_name: the owner          # the default; how the desk prompt names him
  #   # desk_provider, desk_model, desk_reasoning: optional; see imessage.md#enable-it
  #   desk_v2: false                 # the default; true selects the V2 front desk
  #   desk_session: true             # the default; with desk_v2 the desk is one long omp session; false keeps the one-shot V2 loop
  #   rex_alerts: false            # the default; true texts you when a Rex agent is done, blocked or idle
  #   supervisor_model: ""           # the default; see imessage.md#what-it-does for identity routing
  #   transports: [photon]           # the default; in order, e.g. [photon, bluebubbles] with the block below
  #   bluebubbles:
  #     relays:                      # in failover order
  #       - url: http://<relay>:1234
  #         password_env: BLUEBUBBLES_PASSWORD   # the default; a variable name in the service environment
  #     webhook_listen: <agent host address>:8766
  #   cards:                         # Optional: app cards; see imessage.md#cards
  #     url: https://cards.example.com   # the public hostname of the named card tunnel
  #     port: 8767                       # the default; the card-only loopback port
  #     tunnel_token_env: CARDS_TUNNEL_TOKEN   # the default; a variable name in the service environment
  #   web:                           # Optional: the web chat; see imessage.md#web-chat
  #     host: <hostname>   # the hostname that `tailscale serve` or the access gateway publishes the page under
  #     port: 8768                       # the default; the web chat loopback port
  # github_board:         # Optional, off when absent; set only in .local/host.yml. See github-board.md
  #   repo: owner/board
  #   project: 3
  # board:                # Optional, off when absent; set only in .local/host.yml. See board.md
  #   history: 256        # the defaults
  #   cap_mb: 64
  #   max_msg_kb: 64
  # runner_up:            # Optional; one fresh container per GitHub Actions job behind caps. See runner-up.md
  #   repos:
  #     - { repo: owner/name, slots: 2, labels: [my-label] }
  # rex:                  # Optional; bounded restarts, an optional tailnet listener and rex-fleet. See rex.md#server
  #   channel: stable
  #   tailnet: false
  #   tailnet_hostname: rex
  # signal:              # Optional; save secrets sent to Signal's Note to Self. See ../apps/signal/README.md
  #   account: "+<country code><number>"   # the account signal-cli is linked to
  #   secrets_file: /home/you/crewship-signal.env    # the default is ~/.config/crewship-signal.env
```

See [iMessage credentials](imessage.md#enable-it) for how the bridge and card tunnel read credentials from the service environment.
Keep iMessage off by omitting `imessage`; omit `imessage.cards` to keep only the card tunnel off.

`inspect` also enforces these rules:

- `user` is not `root`, and `workspace` is inside `home`.
- `firstmate` and `browser_prune.enabled` need `agents`.
- `fleet_guards` needs `docker` and `firstmate`. Obscura is always its latest release. An older `.local/host.yml` that still sets `browsers.obscura_version` or `browsers.obscura_sha256` keeps working: both keys are deprecated, ignored, and reported in one warning on stderr. No edit is required.
- `project_databases` needs `docker` and `firstmate`, but does not need `fleet_guards`. The old name `shared_postgres` still works as an alias and prints a note to rename it.
- `runner_up` needs `docker` and `runner_up.repos`.
  Each entry needs a pool label that GitHub does not reserve.
  Use a separate label for [Docker-in-Docker places](runner-up.md#docker-in-a-job).
  Use unique `runner_up.machines` names other than `local`.
- `imessage` needs `firstmate`, and `imessage.owner` is a phone number in E.164 form (`+` and digits). `bluebubbles` in `transports` needs the `bluebubbles` block.
- `github_board` needs `firstmate`, `github_board.repo` is `owner/name`, and `github_board.project` is a Project number.
- `board` needs `firstmate` and `development`.
- `rex` accepts only `channel: stable` and a lowercase DNS label for `tailnet_hostname`.

The Nix Firstmate package (`nix/pkgs/firstmate.nix`) pins upstream Firstmate to a commit SHA and archive hash in `nix/pkgs/pins.json` and applies the [Firstmate patch layer](dependencies.md#firstmate-patch-layer) at build time.
The daily pin-bump workflow moves that commit pin once a GitHub repository activity entry (`push` or `pr_merge`) on `main` is at least 3 days (72 hours) old, is confirmed still reachable on `main` via GitHub's compare API (skipping commits removed by a later force push), and the carried patch layer can be rebased onto it (`scripts/firstmate-patch-layer.sh refit`); the same pull request carries any refit patch files. If no eligible entry exists or a patch conflicts, the bump errors and keeps the previous pin and patches.
When the pin is already newer than that entry and still on `main`, such as a commit a reviewed pull request pinned with the patch layer refit to it, the bump keeps the pin.
An upstream push does not reach a host until the pin bump moves the pin.
`firstmate.url` in `.local/host.yml` sets the `origin` remote of a new Firstmate checkout.
The URL applies to a fresh checkout; verification fails when an existing checkout's `origin` is a different URL, and provisioning never changes it for you.
To switch an existing checkout, run `git -C <workspace>/firstmate remote set-url origin <url>` and `git -C <workspace>/firstmate fetch origin`, reconcile any local commits on `main` with `origin/main` by hand, then run `./ship.sh switch`.

### Firstmate backend

New setups use `firstmate.backend: rex`, including the guided checklist.
Crewship installs the [Rex Linux binary](https://www.superlogical.com/rex/docs/linux/installation) on the selected VPS.
With services enabled it installs the personal server under the target user, enables `rex.socket` and checks the local Unix endpoint.
Account settings control lingering. Service-disabled builds install the binary without starting a server.
The Rex path skips Herdr, its dashboard tabs, pane pruner, stall nudge and stuck-composer integration.
Firstmate opens each task in a tab on the local Rex server.
See [Firstmate's Rex guide](https://github.com/kunchenguid/firstmate/blob/main/docs/rex-backend.md) for current limitations.
Set `firstmate.backend` in `.local/host.yml` before the apply that creates the checkout.
[Upgrades](upgrade-rex.md) migrate existing Herdr homes, including empty and missing backend files.
Other supported explicit choices stay in place and require their own installation.
Explicit Firstmate `--backend` and `FM_BACKEND` choices still take precedence.

### Rex sidebar

On the Mac, put the toolbar on the left or right in **Settings > Interface > Toolbar**.
Under **Customize tabs**, set **Show tab icons** to zero to hide repeated app icons.
Keep **Settings > Notifications > Program Activity > Show activity in tabs** on.
To avoid shifting titles, open **Done**, **Blocked** and **Error** individually under Program Activity and turn off **Show activity in tabs** in each.
Leave **Working** on for the native progress indicator.
These Mac-wide settings also hide the blocked message in the tab, but leave the system notification, Dock and sound controls independent.
Use **All Tabs** to keep the Firstmate tree in spawn order.
Press **⌘.** to switch between All Tabs and Activity, or click the eye in the sidebar.
Activity groups tasks by state and shows the session and elapsed time below the title.
Blocked tasks can show the prompt that needs an answer.
See [Rex Mac settings](https://www.superlogical.com/rex/docs/reference/mac-settings) and [Program Status Protocol](https://www.superlogical.com/rex/docs/build/program-status).

Crewship installs the sidebar extension with the agents profile.
Start a new interactive omp session after applying it.
Crewship sets `terminal.programStatus: false` in `blueprint/config/omp.yml` for new hosts so omp does not write its own root record.
On an existing host, run `omp config set terminal.programStatus false` once, then start a new interactive omp session.
The extension writes the root OSC 7501 record itself because Rex shows the most recently written record and omp's root record can hide a working child record.
It sends the record through omp's terminal writer, because omp redirects standard output to its log while its screen is up.
Rex drops a working or blocked record when omp marks a new prompt, so the extension checks every five seconds and sends a dropped record again.
Rex draws the native activity badge and the second line in Activity from that record.
Crewship updates the titles of single-pane tabs.

- Launch Firstmate in Rex from its home to get the `Firstmate` root tab.
  [Firstmate](https://github.com/kunchenguid/firstmate/blob/main/docs/rex-backend.md) places each local secondmate in its own Rex session, with its workers below it.
  Rex displays a separate session heading for each home.
- Firstmate and secondmates have unprefixed titles.
  A secondmate such as `api · 2/4 active · 1 waiting` counts other omp terminals reporting status in its session.
- An indented worker shows its topic, an action icon and progress.
  The icon follows the latest omp tool, such as search, edit, test or Git.
  A blocked worker gets a question mark.
  A count such as `3/5` means three of five checklist steps completed across the current omp plan.
  Abandoned steps do not count.
  Without a checklist, a worker shows a percentage only when the program reports one.
  Rex labels do not query GitHub or count issues, PRs or changed lines.
  Native titles append `✓` for a finished turn, `!` when input is needed and `×` for a failed run.

The extension leaves custom tab names, session names and block labels alone.
On normal shutdown it restores the original automatic or Firstmate tab name if the extension still owns it.

#### Status reports

The Activity line shows the current checklist step, tool action, supervisor summary, wait reason with its kind, or error reason.
Working rows include an integer progress from 0 to 100 when a checklist or percentage is known.
The extension also writes private per-block reports in `$XDG_RUNTIME_DIR/crewship/rex` or `~/.cache/crewship/rex` when the runtime directory is unset.
`rex-crew --agents` reads these reports for local integrations such as iMessage and `crewship-pull`.
Reports include display titles and step text, never terminal captures or raw tool arguments.
The extension updates reports every five seconds and removes them on normal exit.
Readers ignore reports older than 20 seconds.

### Firstmate dispatch defaults

The `firstmate` profile copies `blueprint/config/crew-dispatch.json` to `<workspace>/firstmate/config/crew-dispatch.json`.
Firstmate selects Haiku 5.5 or Luna for mechanical work and Mercury 3 for simple coding.
Sonnet 5.5 handles ordinary engineering; Opus 5.5 handles hard work.
Sonnet 5.5 is the default; Sol 6.1 takes ordinary work only when the Anthropic quota is exhausted.
Mercury 3 and Opus use `effort: high`; other tiers leave effort to the spawning home.
Astra (GPT-6) is never a worker choice.
Fable is not a spawn choice; see [Default config](default-config.md) for the automatic fallback chain.
Provider credentials are not included in the dispatch file.

`./ship.sh switch` seeds each Firstmate settings file only when it is missing, so your edits stay.
Edit `<workspace>/firstmate/config/crew-dispatch.json` to change a model or effort.
To skip Firstmate provisioning entirely, set `crewship.profiles.firstmate: false` in `.local/host.yml`.

## New-host questions

After a successful `./ship.sh switch` with the `firstmate` profile on, once omp has a provider login, Crewship starts omp in the Firstmate checkout with an opening prompt. Firstmate then asks the move decisions for this host one question at a time: which secondmate homes, services, tools, and unpushed work to bring over.

- The [memory check](#commands) must pass before the questions start.
- The questions follow `firstmate.checklist` when it is set and `gh` can read it: `repo` is a GitHub repository (it can be private) and `path` is the checklist file in it. Set it only in `.local/host.yml`, never in `blueprint/config/default.yml`. Otherwise they follow [Agent host move](agent-host-move.md).
- When `.local/host.yml` has no `github_board` block, a question asks whether to turn on the [GitHub board](github-board.md). The answer is off unless you choose it.
- With the `development` profile on and no `board` block in `.local/host.yml`, one more question asks whether to turn on the [crew board](board.md). The answer is off unless you choose it.
- When `mac_ssh` is set without `mac_ssh.dia_cookies`, `ship.sh switch` offers the [Dia cookie sync](security.md#optional-dia-cookie-sync) once, after the questions above and even when they were already asked. Its own marker is `dia-cookies-offer-done`. Without a terminal it prints a hint instead. The answer is off unless you choose it.
- When `project_databases` is off or omitted, a question offers the [per-project dev databases](project-databases.md).
  The prompt names the resolved config path and does not enable the profile without your choice.
- They are asked once per host.
  When the omp session exits successfully, `./ship.sh switch` writes the marker `~/.local/share/crewship/new-host-questions-done`.
  While the marker exists, later switches skip the questions and print its path.
  If omp exits non-zero, the switch writes no marker and prints a recovery command.
  To ask again, delete the marker and run the printed recovery command interactively.
- The questions need an interactive terminal, run as `crewship.user`.
  When stdin is not a TTY, `CI` is set, or another account runs the switch, it skips the questions without writing the marker.
  It prints an absolute recovery command that preserves the selected config.
- They need an omp provider login.
  Apply checks with `omp models --json`; when it lists no models or fails, apply skips the questions without writing the marker.
  It prints instructions to [sign in with `/login`](omp.md#sign-in), then run the recovery command interactively.
  On a new host the first apply installs omp, so sign in after it and then rerun apply.

The recipe refuses to overwrite a conflicting unmanaged command or an independently advanced Firstmate checkout. See [Drift and upgrades](recovery.md#drift-and-upgrades).

## Profiles

| Profile              | Default                                                           | What it installs                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| -------------------- | ----------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `agents`             | on                                                                | omp, AXI tools, gh, no-mistakes, treehouse, gws (Google Workspace CLI; [sign-in](google-workspace.md) is manual), acpx; safe omp presentation and model-role settings (see [omp configuration](omp.md)); omp as the [no-mistakes pipeline agent](omp.md#no-mistakes-pipeline-agent); first-write acpx config; the pattern-kill guard omp extension; the [spawned Opus effort cap](#spawned-opus-effort-cap); the opt-in [gluttony](omp.md#gluttony-mode) omp extension; the opt-in [thin main chat](omp.md#thin-main-chat) guard; `~/.local/bin/ponytail-review`; the [`cf-sandbox`](security.md#test-sandbox) test wrapper and `bubblewrap`; browser env defaults; Chrome autoprune timer. |
| `public_skills`      | off; absent keeps them on a host that has them                    | The skills and rules that ship with Crewship, in `~/.omp/agent/skills/`, `~/.claude/skills/` and `~/.omp/agent/rules/`. `false` or absent on a new host installs none of them; `true` installs and updates them; turning it off later deletes nothing. See [Skills](omp.md#skills). Private skills always install, as do the upstream skills.                                                                                                                                                                                                                                                                                     |
| `agent_instructions` | off; absent keeps them on a host that has them                    | The [global instructions](omp.md#global-instructions): `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`, and `~/.omp/agent/AGENTS.md` as one import line. `instructions_mode` (`skip`, `overwrite` or `append`, default `append`) says what happens to a file that exists. The installer checklist asks it when one does.                                                                                                                                                                                                                                                                                                              |
| `development`        | off                                                               | Rust toolchain (stable), build essentials.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| `sgrep`              | off                                                               | Semantic code and document search. Select `--with sgrep` on a new host, or set `profiles.sgrep: true` and apply on an existing host. Disabling it leaves installed files untouched. See [Dependencies](dependencies.md#latest-releases) for its Rust build and model downloads.                                                                                                                                                                                                                                                                                                                                                   |
| `firstmate`          | on                                                                | Firstmate clone tracking upstream `main`, with [seeded configuration](agents/architecture.md#seeded-firstmate-and-omp-configuration) and [backend selection](#firstmate-backend).                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `docker`             | off                                                               | Docker engine and Compose v2, with daemon defaults `init` (reaps orphaned children) and `live-restore`. Group membership is opt-in through the Nix option `crewship.ci.dockerGroupUsers`.                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `fleet_guards`       | off                                                               | Docker guard, dev-server reaper, devtools-bridge reaper, storage guard and browser ladder. See [Fleet guards](fleet-guards.md).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   |
| `project_databases`  | off                                                               | One [dev database container per project](project-databases.md), in the engine the project's compose file names, with a helper and a worktree environment seeder.                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| `jj`                 | off                                                               | The latest [Jujutsu](jj.md) (`jj`), verified against its release digest, for use colocated with git. Installs no repository change.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               |
| `fdu`                | off                                                               | The latest [fdu](https://github.com/jlevy/fdu) (MIT), a fast gitignore-aware `du` for worktrees with 100 GB or more, installed with `uv tool install --no-build fdu` into `~/.local/bin`. It uses the PyPI wheel, so it needs no Rust toolchain, and nothing is pinned: each apply moves it to the newest release. It needs the `uv` that the installer always provides.                                                                                                                                                                                                                                                          |
| `vphone`             | off                                                               | A checkout of the latest [vphone-linux](https://github.com/YahiaAngelo/vphone-linux) release, a virtual iPhone for app tests. Not for container images. See [vphone-linux](dependencies.md#vphone-linux).                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `fleet_browsers`     | off                                                               | The [browser ladder](fleet-guards.md#browser-ladder): the always-on Obscura CDP tier on `127.0.0.1:9222`, the on-demand `chrome` tier and the permanent `voxl` service (port 6913, published with `tailscale serve`) with the `voxl` tier's Xvfb packages and a voxl build (the profile also installs the Rust toolchain), the cookie sync and gc timers, and the ladder environment in shell profiles and the Herdr unit. `fleet_guards` provisions the same ladder, so a `fleet_guards` host needs no change. Needs no other profile; the ladder needs `iproute2` (`ss`) from the base image, which only `desktop` installs.    |
| `chat`               | off                                                               | The latest [Concord](https://github.com/chojs23/concord) (Discord) and [slk](https://github.com/gammons/slk) (Slack) terminal clients, their shared libraries, and a first-write config for each. Logins stay manual. See [Chat clients](chat.md).                                                                                                                                                                                                                                                                                                                                                                                |
| `gateway`            | off                                                               | The [password gateway](gateway.md) and the latest `cloudflared`: one password opens the host's loopback web pages over a Cloudflare Quick Tunnel. `crewship.gateway.allow_hours` (default 24) sets how long an address stays allowed. Select `--with gateway` on a new host. On an existing host, set `profiles.gateway: true` in `.local/host.yml` and run `./ship.sh switch`.                                                                                                                                                                                                                                                   |
| `koncreet`           | off for a new host; an older host config without the key keeps it | The [Koncreet](security.md#host-hardening) host hardening toolkit, installed as root and never run. See [Host hardening](security.md#host-hardening).                                                                                                                                                                                                                                                                                                                                                                                                                                                                             |
| `forgejo`            | off                                                               | [Self-hosted Forgejo](forgejo.md): the latest release on `127.0.0.1:20250` with SQLite, published to the tailnet over HTTPS when Tailscale runs with HTTPS certificates, an admin account with a generated password, a nightly `forgejo dump`, and an opt-in push of feature branches to GitHub. With `agents`, also the no-mistakes Forgejo base URL and token; `forgejo-axi` comes with every `agents` host.                                                                                                                                                                                                                    |
| `tailscale`          | off                                                               | Tailscale daemon only, an option beside the gateway. Authentication is manual; see [Security](security.md#remote-access).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `desktop`            | off                                                               | Loopback-only XFCE + TigerVNC + noVNC operator desktop on `127.0.0.1:6080`, and the Google Chrome apt package. Needs an operator-created VNC password; see [Desktop access](recovery.md#desktop-access).                                                                                                                                                                                                                                                                                                                                                                                                                          |

Crewship installs Rex on every server and in worker images. See [Dependencies](dependencies.md).

See [Project databases](project-databases.md) for existing-host management and safe removal.

### Spawned Opus effort cap

The `agents` profile caps Opus 5.5 at `high` effort in Firstmate-spawned omp sessions and no-mistakes `pi` gates.
Other models and lower effort levels remain unchanged.
The extension requires both `FM_OMP_HARNESS=omp` and `OMP_SKIP_SETUP=1`, so primary sessions remain unchanged.
It caps request-level and message-level provider effort after `auto` resolves, including effort changes during a session.
The status line can still show the requested level.
The gate wrapper caps explicit `xhigh`, `max`, and `auto` requests, including model suffixes, and selects `high` when effort is absent.
The `acp:omp` fallback does not use the wrapper.

Set `FM_OPUS_EFFORT_UNCAPPED=1` in the spawned omp process environment to disable the cap for that process.
For no-mistakes gates, set this variable in the daemon environment before starting the daemon.
A shell export does not change an existing daemon or tmux pane.
Wait until no pipeline runs remain before restarting the daemon.
Crewship installs both guards on every apply; it does not restart the daemon.

### Omp model defaults

New `agents` hosts receive the restricted `enabledModels` list from the [shipped omp configuration](../blueprint/config/omp.yml).
The list includes Anthropic models, GPT models through `openai` and `openai-codex`, and Mercury 3 through Inception.
Edit `enabledModels` in `~/.omp/agent/config.yml` to change this list, or remove the key to use omp's full model list.
Apply preserves existing model choices in this file; see [omp configuration](omp.md#what-the-recipe-sets-up) for the status-line exceptions.

The Inception provider uses `https://api.inceptionlabs.ai/v1` and reads `INCEPTION_API_KEY` from the omp process environment.
Set that variable before starting omp; Crewship never installs its value.
Without the variable, Mercury requests cannot authenticate; other providers remain available.
Edit the `inception` provider in `~/.omp/agent/models.yml` to override its endpoint, credential command, or model list.
Apply seeds Inception only when no `models.yml`, `models.yaml`, or `models.json` file exists.
Existing model files keep their Inception settings unchanged, including missing fields or a removed provider.
Apply still merges the shipped Codex context-window overrides; those keys replace existing values without changing other model settings.
Disable `profiles.agents` to skip agent configuration on a new host.

## Worktree cap

Treehouse refuses a new worktree once `max_trees` slots are in use, and its built-in cap is 16.
On a large host that cap, not CPU, limits how many crewmates run.
Apply writes `max_trees` to `~/.config/treehouse/config.toml` with the default `max(16, min(2 x cores, GiB of RAM))`.
For example, 4 cores and 8 GiB keep 16; 32 cores and 128 GiB give 64.
Set `fleet.max_trees` to use another value; apply replaces the `max_trees` in that file with it.
Without `fleet.max_trees`, apply never replaces a `max_trees` already in that file.
This works with or without `data_dir`.
The limit on the number of Firstmate homes is a Firstmate setting; Crewship does not write it.

## Data disk

Set `data_dir` to an existing absolute path on a mounted data disk.
The default `auto` picks the largest mounted ext4, xfs, or btrfs disk of 100 GiB or more outside `/`, `/boot`, `/snap`, `/usr`, `/var`, `/home`, `/media`, `/run`, `/tmp`, and `/etc`.
It applies only to a fresh account: an account that already has `~/.treehouse` keeps the legacy layout, so Docker data and existing pools never move, unless the managed bulk defaults already name a data disk.
Once named, that disk stays: a later apply keeps it even when a larger disk appears, and fails when it is no longer mounted.
Set `""` to keep the legacy storage layout; it writes no bulk data-location defaults (the [Worktree cap](#worktree-cap) is still written).
Without a qualifying disk, `auto` behaves like `""`.
Clearing `data_dir` removes the managed Bash block and user-manager file.
Apply and preview tolerate a missing `.bashrc`.
Native tool keys and existing data remain unchanged.
Apply refuses a missing path or a path on the root mount before it creates bulk directories.
Keep the underlying, unmounted mountpoint root-owned and non-writable by the account.
This prevents native tools from creating replacement directories on the system disk after an unmount.
Temporary build output requires execution permission on the data mount.
See [Storage guard](fleet-guards.md#storage-guard) for guard state placement and mount requirements.

| New bulk data                                                 | Location with `data_dir` set                                                                                                                                                                                                                                                                                            | Default setting                                                                     |
| ------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| Docker images, containers and volumes                         | `<data_dir>/docker`                                                                                                                                                                                                                                                                                                     | `data-root` in the Nix store config (`docker` profile)                              |
| Treehouse pools                                               | `<data_dir>/.treehouse`                                                                                                                                                                                                                                                                                                 | User Treehouse TOML `root`                                                          |
| npm, pip, Bun, uv, pnpm packages                              | `<data_dir>/cache/<tool>`                                                                                                                                                                                                                                                                                               | Native user configuration                                                           |
| Go build cache and modules                                    | `<data_dir>/cache/go-build`, `<data_dir>/cache/go-mod`                                                                                                                                                                                                                                                                  | Native Go environment file                                                          |
| Rust compile cache (`development` profile)                    | `<data_dir>/cache/sccache`, 20 GB cap                                                                                                                                                                                                                                                                                   | `RUSTC_WRAPPER=sccache`, `SCCACHE_DIR`, `SCCACHE_CACHE_SIZE`, `CARGO_INCREMENTAL=0` |
| Cargo config (`development` profile)                          | `~/.cargo/config.toml`, created once, never replaced                                                                                                                                                                                                                                                                    | sccache wrapper, `mold` linker, `[env] SCCACHE_DIR` on the data disk                |
| Deno cache                                                    | `<data_dir>/cache/deno`                                                                                                                                                                                                                                                                                                 | `DENO_DIR`                                                                          |
| Bun transpiler cache                                          | `<data_dir>/cache/bun-transpiler`                                                                                                                                                                                                                                                                                       | `BUN_RUNTIME_TRANSPILER_CACHE_PATH`                                                 |
| Temporary files, including new installer Cargo install builds | `<data_dir>/tmp`                                                                                                                                                                                                                                                                                                        | `TMPDIR`, `TMP`, `TEMP`                                                             |
| Blaze stores (ra-jit cache, shared store)                     | Caps set on every host: `~/.cache/ra-jit/store` with `BLAZE_CACHE_MAX=20G` (read by blaze 0.20261027.0, whose default limit is 32 GiB) and `~/.blaze/store` with `BLAZE_STORE_MAX_GB=12` (the 12 GiB budget of `blaze gc`, read from v0.20261127.0); the pinned v0.20261105.4 has no `gc` command and reads neither key | `BLAZE_CACHE_MAX=20G`, `BLAZE_STORE_MAX_GB=12`                                      |
| Downloads                                                     | `<data_dir>/downloads`                                                                                                                                                                                                                                                                                                  | XDG `user-dirs.dirs`                                                                |
| General syslog                                                | `<data_dir>/host-logs/rsyslog/syslog`                                                                                                                                                                                                                                                                                   | [Bounded general syslog](#bounded-general-syslog)                                   |

Native configuration works without shell initialization.
Apply adds missing keys and preserves existing keys, comments, credentials, modes, and symbolic links.
Updates through symbolic links to the same file accumulate before the write.
An unavailable symbolic-link target blocks writes through that link.
New per-account pool, cache, download, and temporary directories use mode `0700`.
Apply preserves the modes of existing directories.
Existing native paths remain explicit choices, including paths written by an earlier apply.
Change those keys explicitly when changing disks.
Pip cache settings in any supported configuration file prevent a new default.
The spellings `cache_dir`, `cache-dir`, and `--cache-dir` identify the same pip option.
Read-only pip probes skip files that pip cannot open.
The pnpm 10 user rc receives a missing store default.
When pnpm is available, its native configuration command also sets a missing global store default, including pnpm 11 YAML.
Install an absent pnpm and apply again to configure its version-specific store.
pnpm 11 ignores an old `.npmrc` store path; configure that version's native YAML setting instead.
Unsupported TOML table layouts fail without replacing the file.
Alternate configuration roots and explicit configuration files remain operator choices.

The inherited defaults enter `~/.profile`, interactive `~/.bashrc`, and `~/.config/environment.d/60-crewship-bulk.conf`.
The blaze caps use the same three places: `~/.profile`, interactive `~/.bashrc`, and `~/.config/environment.d/60-crewship-blaze.conf`.
Crewship writes them on every host, also without `data_dir`.
An existing, non-empty environment variable wins in a new shell or installer process.
A changed file notifies the existing user-manager reload, which runs before service starts when `start_services` is true.
Apply does not import shell values or restart a service for this file.
Rex and no-mistakes inherit these defaults from the user manager on their next start.
Explicit service environment settings can override these defaults.
Native package cache settings do not become service environment overrides.
Global `XDG_CACHE_HOME`, `CARGO_HOME`, and `RUSTUP_HOME` do not change.

### Bounded general syslog

Apply changes only the general file action in the distribution `/etc/rsyslog.d/50-default.conf`.
Native rsyslog rotates the file at 128 MiB plus one message batch.
The native rotation helper accepts no argument or its exact configured file path.
It retains eight archives and one active file, approximately 1.125 GiB plus message batches.
Authentication, kernel, mail, journal, audit rules and other operator settings remain unchanged.
Only `/var/log/syslog` leaves the distribution rsyslog logrotate list, after validated logger activation succeeds.
Existing `/var/log/syslog` files, links and archives remain intact; apply neither copies nor truncates them.
Archive old files manually only after you confirm that no writer holds them.

The data directory must already exist at a canonical path on a separate mounted filesystem.
Apply rejects the system filesystem, symlinks in the configured path and unsafe existing log paths.
The logger receives stop requests from the identified mount without automatically mounting it again through socket activation.
Its startup and rotation helper reject an absent mount before they can write.
The log directory uses `syslog:adm` ownership and `2750` access.
Files use `0640` when the distribution's global `$FileCreateMode 0640` setting remains in place.
Native recreation on rsyslog 8.2312.0 uses that global setting, not the action's `fileCreateMode`.
The setgid directory bit keeps group `adm` on files that native rotation recreates, even when the logger's primary group differs.
The distribution `syslog` account needs search access through the data directory and its parents.
Keep these parent directories under trusted ownership; apply does not change their access policy.

The host must have distribution rsyslog and logrotate installed.
The rsyslog build must accept `omfile` size-limit rotation; configuration validation fails for unsupported versions.
Apply validates the complete configuration, including operator templates in other files.
If validation fails, apply restores the original rules before it changes rotation ownership or restarts the logger.
Apply activates the validated configuration inside the logging tasks, before unrelated provisioning tasks can fail.
It records checksums for the helper, mount dependency, local AppArmor policy and general action only after a successful restart.
An unchanged service-enabled apply retries deferred or failed activation.
Every service-enabled apply also starts a stopped or failed logger before rotation cleanup, without restarting a healthy unchanged logger.
Apply clears failed logger and socket activation limits before it starts or restarts rsyslog.
Custom general actions without the Crewship marker require operator reconciliation before apply.
An empty `data_dir` leaves logging unchanged, including an earlier data-drive configuration.
Removing or changing that configuration requires a planned log migration, not a silent fallback.

Where the distribution rsyslog AppArmor profile exists, apply adds only the required local paths and actual helper executables.
The profile must include `local/usr.sbin.rsyslogd`; other profile forms require operator reconciliation.
Apply keeps existing local rules; the distribution service hook reloads the profile at startup and safely handles disabled AppArmor.
Custom service units must retain that distribution hook.
With `start_services: false`, apply writes files and validates syntax but does not reload policy, reload systemd or start rsyslog.
Old rotation ownership remains until a service-enabled apply completes activation.
Check mode writes nothing.

The focused tests run helper safety checks in the normal suite.
Set `CREWSHIP_SYSLOG_CONTAINER=1` only inside a disposable root container to run the provisioning and native rotation checks.
These checks need rsyslog, logrotate, systemd tools, a tmpfs mount at `/mnt/data`, and mount permission in the container namespace.
They apply the logging task twice and require the second apply to report `changed=0`.
The activation regression also requires systemd inside the container.
It checks deferred starts, failed activation, recovery before an unrelated task failure, and unchanged recovery of stopped or rate-limited loggers.
Native checks use a copied distribution binary to avoid the host's executable AppArmor attachment.
The native rotation check verifies file ownership, modes and active/archive reads with only `adm` group access.
The checks validate profile syntax, but a separate systemd VM must verify kernel policy enforcement and service mount-loss behavior.

### Moving an existing Docker data root

Apply sets the new `data-root` but copies nothing, so Docker starts with an empty root and pulls images again. Apply refuses the switch while a container runs, because `live-restore` cannot carry containers to a new root. To keep the images, volumes and stopped containers, move the root by hand before apply:

1. Make sure that `sudo docker ps -q` prints nothing. Do not stop containers that other work needs.
2. `sudo systemctl stop docker.socket docker.service`
3. `sudo rsync -aHAX /var/lib/docker/ <data_dir>/docker/`
4. Set `crewship.data_dir` to the new data directory and run `./ship.sh switch`.
5. `sudo systemctl start docker.service`, then make sure that `sudo docker info -f '{{.DockerRootDir}}'` and `sudo docker images` show the new root and the images.
6. Remove `/var/lib/docker` only after that check.

### Compatibility limits

Apply moves or deletes no existing pools, caches, source trees, global installations, credentials, or Downloads files.
Old Treehouse pools remain at their old root.
Use an explicit old root or a worktree path when operating on an old pool.
Native defaults select future pools; they do not update every repository.
Daemon-owned worktrees for unmapped repositories can still use that daemon's existing fallback.
Crewship does not change Firstmate's launcher or the shared daemon.

Treehouse places new pools under `<root>/.treehouse`.
`--root`, `TREEHOUSE_ROOT`, project `treehouse.toml`, and `~/.config/treehouse/config.toml` can select the root.
Treehouse looks up a pool under the same root, so a changed root does not find the pools that exist now.
Change it only for a project whose pool has no live worktree.
See [Cleanup pool roots](fleet-guards.md#cleanup-pool-roots) for the roots that fleet cleanup discovers and its limits.

Bun, pnpm, and uv caches share the configured disk with future default Treehouse pools.
Hardlinks require the same filesystem; explicit pool or cache paths can break that alignment and cause copies.
Previously installed packages and caches remain in place; a new store can start cold.
Command flags, project settings, explicit environment variables, and browser download preferences can override defaults.
Missing tools create no output until installed.
Go uses its native default environment file unless `GOENV` or another configuration root selects a different file.

New Cargo install scratch builds from the installer use the configured temporary directory.
Except for the RAM-backed Cargo `target-dir` set on Nix-managed hosts with at least 240 GiB of RAM (see [Rust RAM disk](agent-host-move.md#rust-ram-disk)), Crewship does not own an arbitrary project's Cargo output policy or an existing Cargo wrapper.
Existing `target/` directories, explicit `CARGO_TARGET_DIR`, a user-configured `target-dir`, and the crew board's explicit build directory remain unchanged.
This change does not provide a general per-project Rust output wrapper.
Running processes keep their inherited paths until a new process receives new settings.

## Infinitary update right

With `profiles.agents` on, Crewship writes `/etc/sudoers.d/91-<account>-infinitary-update` (mode `0440`, root-owned, validated with `visudo`).
The account is `infinitary.account`, or `user` when `infinitary.account` is empty.
The rule lets that account run these commands as root without a password, and nothing else:

| Command | What it does |
|---|---|
| `/opt/infinitary/resources/updater/infinitary-update` with `check`, `stable <version>` or `alpha <version>` | Infinitary's own updater: installs a published newer version from its release source after a SHA-256 check |
| `crewship-infinitary-first-install <version>`, in the Nix store | The same install for a computer that has no `/opt/infinitary` yet |

No entry allows a shell, because `sudo` accepts any arguments for a command that is listed without arguments.
Infinitary itself still asks for one: `sudo -n true` to look, then `sudo -n -- /bin/sh -c <stage script>` with a package that it sends.
`/usr/local/bin/sudo` (`blueprint/maintenance/update-rights/sudo.sh`) comes before `/usr/bin/sudo` in the default `PATH` and answers those steps without a root shell.
It checks the package that was sent, reads its version, and gives only that version to the allowed command, which downloads the published package again.
It passes every other command, and each command of an account that already has full `sudo`, to `/usr/bin/sudo` unchanged.
For an account that has only this rule, `sudo -n true` therefore means that Infinitary can install, not that the account can run other root commands.
Two limits follow: Infinitary cannot install a version that is not published, and it cannot go back to an older version.
Remove `/usr/local/bin/sudo` when Infinitary uses its own updater over SSH.

On Nix hosts, Crewship owns the `/etc` entry with `replaceExisting`, so a switch replaces a hand-added file at the same path.

Verification runs `blueprint/maintenance/update-rights/check.sh` as the Infinitary account.
The script runs the look and starts the install step without a package on Ubuntu 24.04 and 26.04, or the AppImage cache and work-folder checks on other Linux systems.
Verification fails when the script does not print `ok`.
The check runs from `crewship-verify`.

## Nix CI and lockdown options

When managing a host with Nix (`nix/system/host.nix`, `nix/system/ci.nix`), the CI area exposes typed options alongside `crewship.config`:

- `crewship.lockdown.ciJitRunners` (default `true`): run runner-up coordinators under per-repository `ci-*` nologin users with no sudo.
- `crewship.lockdown.serviceSandbox` (default `true`): run CI services (`svc-forgejo`, `runner-up-*`) under dedicated system users inside a shared systemd sandbox block.
- `crewship.lockdown.encryptedCredentialsDir` (default `/etc/credstore.encrypted`): root-only directory for `systemd-creds` encrypted credentials.
- CI jobs run in containers without a `uv` `exclude-newer` delay so locked installs (`uv sync --locked`) work unchanged.
- `crewship.ci.dockerGroupUsers` (default `[]`): explicit opt-in accounts added to the `docker` group.
- `crewship.ci.dockerDaemonSettings` (default `{}`): extra keys in the managed Docker configuration (for example `sysbox-runc` runtime or cgroup driver settings). The managed `dockerd` reads the Nix store file with `--config-file` and leaves the host’s `/etc/docker/daemon.json` alone. Do not repeat `data-root` or `storage-driver` as service flags. `dockerd --validate` rejects a duplicate even when the values match. Validation does not check restarts: see [Moby #54493](https://github.com/moby/moby/issues/54493) for a mount reference count problem when using the containerd snapshotter.
- `crewship.ci.runnerUpOverrides` (default `{}`): per-repository config transform functions keyed by instance slug.
- `crewship.ci.runnerUpKnownHosts` (default `""`): SSH public host keys written to `/etc/crewship/runner-up/known_hosts`; required whenever `runner_up.machines` is configured.
- `crewship.ci.forgejoPort` (`20250`), `crewship.ci.forgejoRootUrl`, `crewship.ci.forgejoDumpKeep` (`7`), `crewship.ci.forgejoTailscaleServe` (`false`), and `crewship.ci.forgejoGithubPushCred` (`null`).

## Nix agent-area options and setup units

Hosts managed through `flake.nix` (`nix/system/agents-system.nix` and `nix/home/agents.nix`) configure the agent area natively:

- `crewship.lockdown.agentUser.enable` (default `true`): creates the dedicated unprivileged `agent` system account (home `/srv/agent`, no `sudo`, `admin`, `wheel`, `docker`, or `lxd` group membership), creates its mode-`0700` work folder (`crewship.lockdown.agentUser.workDir`, default `/srv/agent/work`), and installs the `crewship-agent-session` wrapper. The wrapper invokes `sudo systemd-run` as `agent` inside `workDir` with each command resolved to its pinned harness in `/nix/store` and `PATH` set to those harnesses, writable harness state under `<workDir>/.agent-home`, read-only `/srv/agent/.npmrc` and `/srv/agent/.config/uv/uv.toml`, `NoNewPrivileges=yes`, `ProtectSystem=strict`, `ProtectHome=tmpfs`, `BindPaths=<workDir>`, and `PrivateTmp=yes`, plus `ReadWritePaths=-<mount point>` when `crewship.rustRamDisk.enable` is on, so Cargo can write its `target-dir` on the Rust build tmpfs (the `-` skips a host where that tmpfs is not mounted). Before starting the sandbox it copies the crew account's `.omp` (without session logs and state), `.no-mistakes` (without `state.sqlite`, `repos/`, logs and worktrees), `.claude` (without `.credentials.json`, project session logs and history), `.agents`, `.local/share/crewship` and `.local/bin` into the agent-owned state folder as `agent`; by default (`firstmateIdmap = false`), Firstmate stays on the crew account, because its inbox, reply and message services write its live state in `<workspace>/firstmate`; `<agent state>/.local/bin` is on the session `PATH` after the pinned harnesses. By default the unit also sets `IPAddressDeny=any` and `IPAddressAllow=localhost`. `crewship.lockdown.agentUser.hostWebProxy` (default `false`) drops that filter on a host whose nftables rules redirect the `agent` UID's web traffic to a local proxy, because systemd's address filter runs before that redirect.
- `crewship.lockdown.agentUser.firstmateIdmap` (default `false`) and `crewship.lockdown.agentUser.shareProjects` (default `true`): opt-in ID-mapped bind mounts that share Firstmate's live data folders (`state`, `config`, `data`, and `projects` when `shareProjects` is true) between the `agent` account (pinned to `999:986`) and the crew account. Backing directories live under root-owned `0755` `/srv/crew-worktrees/agent-firstmate` with `0700 agent:agent` subdirectories, mounted onto `<workspace>/firstmate/<dir>` with `bind,nosuid,nodev,noexec,noatime,nosymfollow,X-mount.idmap=u:999:<uid>:1 g:986:<gid>:1` (staged under `multi-user.target` when `start_services` is `false`). `crewship-agent-session` binds the shared backing folders read-write alongside a read-only Firstmate store root without `.git/` or `desk-scripts/` onto root-owned `0755` `/srv/firstmate` (outside `workDir`). An `UNDO` file is written to `/usr/local/share/crewship-firstmate-idmap/UNDO`.
- `crewship.lockdown.packageGuards.enable` (default `true`): writes `/etc/crewship/agent-npmrc` (`ignore-scripts=true`, `min-release-age=3`) and `/etc/crewship/agent-uv.toml` (`exclude-newer = "3 days"`) and links them into `/srv/agent/.npmrc` and `/srv/agent/.config/uv/uv.toml`. The `uv` delay covers only the `agent` account, not `/etc/uv/uv.toml`: CI jobs and the crew account get no delay, so their locked `uv` installs keep working.
- First-write-only agent configs (`.omp/agent/config.yml`, `.omp/agent/lsp.json`, `.no-mistakes/config.yaml`, `.acpx/config.json`, `.config/concord/config.toml`, `.config/slk/config.toml`, and Firstmate dispatch settings) are seeded by `ConditionPathExists`- or per-file-guarded user oneshot units so existing operator files are never overwritten.
- `nix/home/crew.nix` activates user sockets, timers, oneshot setup units, `X-Restart-Triggers` service restarts, and removed-unit stops without `sd-switch`.
- When `runner_up.build_gate` and `runner_up.blaze_xfs_mount` are set, host setup checks `IORING_REGISTER_PBUF_RING` via `blueprint/maintenance/blaze-uring-check` before activation (refusing kernels with Ubuntu 6.8's inverted reserved-field check with instructions to install `linux-image-generic-hwe-24.04`), and `blaze-pinned.service` installs Blaze's pinned Rust toolchain via `ExecStartPre` (`blaze-bin toolchain`, `TimeoutStartSec=300`) before running `bin/blaze-bin serve` with `restartIfChanged = false` so Nix switches never interrupt in-flight builds.
