# Dependencies

Every host tool is packaged in `nix/pkgs/` and pinned by cryptographic hash in `nix/pkgs/pins.json` or `flake.lock`.
A daily workflow (`.github/workflows/bump-nix-pins.yml`) runs `scripts/bump_nix_pins.py` to move each pin to the newest upstream release once that release is at least 3 days (72 hours) old.
The bumper verifies publisher checksums (and Forgejo's OpenPGP release signature) before updating any pin, refuses checksum changes on unchanged versions, and opens a pull request with a GitHub App token (`BUMP_NIX_PINS_APP_ID` / `BUMP_NIX_PINS_APP_PRIVATE_KEY`) so required CI checks run automatically.
`./ship.sh switch` installs the Nix packages. A switch also runs `scripts/provisions.py --nix` for the few tools that no publisher pins (see below).

## CA trust and security minimums

`nix/pkgs/ca-bundle.nix` builds a filtered Mozilla CA bundle from `pkgs.cacert` by inspecting each certificate's real X.509 subject through OpenSSL and removing all four compromised emSign roots (`emSign Root CA - C1`, `emSign Root CA - G1`, `emSign ECC Root CA - C3`, and `emSign ECC Root CA - G3`, plus any other `emSign` or `eMudhra` certificate; [GHSA-6q48-6c7w-9gw2](https://github.com/certifi/python-certifi/security/advisories/GHSA-6q48-6c7w-9gw2)).
The derivation fails the build if any `emSign` or `eMudhra` root remains trusted.
`nix/system/base.nix` installs the filtered bundle at `/etc/crewship/ca-bundle.crt` and exports trust variables in `/etc/profile.d/60-crewship-trust.sh`.
`nix/home/base.nix` sets `trustEnv` for both `home.sessionVariables` and `~/.config/environment.d/60-crewship-trust.conf`, giving login shells and user services one authoritative trust configuration:

- `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, and `PIP_CERT` point to the filtered Nix CA bundle.
- `PIP_USE_DEPRECATED=legacy-certs` disables pip's additive truststore backend.
- `NODE_OPTIONS` appends `--no-use-system-ca --no-use-bundled-ca --use-openssl-ca` without dropping caller flags, so Node uses only the filtered OpenSSL CA bundle.

Node pins enforce security minimums of `22.23.4`, `24.22.1`, and `26.12.1` in their respective major lines (`scripts/provisions.py:require_secure_node`).
`scripts/bump_nix_pins.py` rejects any Node release below those floors or younger than 72 hours.

On Nix hosts, the `crewship-ca-trust` unit in `nix/system/base.nix` disables the four Mozilla emSign entries in `/etc/ca-certificates.conf` and refreshes `/etc/ssl/certs/ca-certificates.crt`.
For the Python environments that `onboard.sh` and `scripts/provisions.py` make (the repository, the pruner and `fdu`), the recipe enforces `pip>=26.2.2` and `certifi>=2026.10.19` when those packages are present without adding them where absent.

## Pinned releases

`nix/pkgs/pins.json` records each external tool's `version`, `published_at`, `url`, and lowercase 64-hex `sha256` (verified by Nix `fetchurl`).
`nix/pkgs/lib/mk-pinned.nix` builds native binary and npm tool derivations from that manifest, unpacking each npm tool's full locked dependency tree from `nix/pkgs/locks/npm/<tool>.json` and wrapping Node-compatible CLIs under pinned `node` with emSign-free CA trust (and `omp` under pinned `bun`).
Releases younger than 72 hours (measured by publication time and, for GitHub assets, `asset.updated_at`; and for branch-tracked git sources, GitHub's server-recorded repository activity `push` / `pr_merge` timestamps whose commit is confirmed still on the branch via `compare/{sha}...{ref}`, skipping commits removed by a later force push) are never promoted.
A branch-tracked pin never moves back: when the newest such commit is an ancestor of the current pin and the pin is still on the branch, the bump keeps the pin.

### Latest releases

Native binary packages in `nix/pkgs/`:

- Core: `bun` ([oven-sh/bun](https://github.com/oven-sh/bun)), `uv` ([astral-sh/uv](https://github.com/astral-sh/uv)), `btop` (`btop-bin`, [aristocratos/btop](https://github.com/aristocratos/btop)), `tuios` ([Gaurav-Gosain/tuios](https://github.com/Gaurav-Gosain/tuios), `checksums.txt`), `sentrux` ([sentrux/sentrux](https://github.com/sentrux/sentrux), bundled with matching `sentrux-grammars` in `$out/share/sentrux/grammars/` and its standard `plugin.toml` and `queries/tags.scm` beside each grammar; while upstream omits `vlang` per `sentrux/sentrux#82`, `nix/pkgs/sentrux.nix` compiles the pinned `vlang/v-analyzer` commit `7801a67d0583371265c2b50258ee3641c14dfdaf` verified by SHA-256 and adds `[grammar]`, `[checksums]`, `dot_is_module_separator = true`, and `directory_is_package = true` when absent), `fallow` ([fallow-rs/fallow](https://github.com/fallow-rs/fallow)), `tla-ts` (`tla` and `tla-ts`, [aidenybai/tla-ts](https://github.com/aidenybai/tla-ts), npm pin with `nix/pkgs/locks/npm/tla-ts.json`), `ratchet` ([itsthecsguy/ratchet](https://github.com/itsthecsguy/ratchet)), `pyrefly` ([pyrefly-org/pyrefly](https://github.com/pyrefly-org/pyrefly), `.sha256`), `blaze` (`blaze-bin`, [indexable-inc/blaze](https://github.com/indexable-inc/blaze), pin-locked to `v0.20261105.4` per issue #1495, built from patched source in `nix/pkgs/blaze-x86_64-linux/` and unified with `blaze-offline` in `nix/pkgs/blaze.nix`; `blaze-offline` is pin-locked to the same `v0.20261105.4` tag in `scripts/bump_nix_pins.py` until the vendored patch set moves), `node` ([nodejs.org](https://nodejs.org/dist/index.json), `SHASUMS256.txt`, wrapped with emSign-free CA trust), `nvim` ([neovim/neovim](https://github.com/neovim/neovim)), and `rex` ([Superlogical stable](https://blob.superlogical.com/api/releases/rex/stable)).
The optional `crewship.rex` block in [Rex server](rex.md#server) uses this same pinned binary with bounded restarts, an optional tailnet listener and `rex-fleet`.
- `agents` profile, native: `gh` ([cli/cli](https://github.com/cli/cli)), `no-mistakes` ([kunchenguid/no-mistakes](https://github.com/kunchenguid/no-mistakes), prerelease channel with 3-day age gate), `treehouse` ([kunchenguid/treehouse](https://github.com/kunchenguid/treehouse)), `gws` ([googleworkspace/cli](https://github.com/googleworkspace/cli), `.sha256`), `rtk` ([rtk-ai/rtk](https://github.com/rtk-ai/rtk), `checksums.txt`), `rtk-hook` (pre-generated Claude Code hook and omp extension built offline from pinned `rtk`), and `omp-as-pi` (`blueprint/config/omp-as-pi/` wrapper and `no-mistakes` pi adapter check).
- `agents` profile, npm: `omp` (`@oh-my-pi/pi-coding-agent`), `chrome-devtools-axi`, `gh-axi`, `lavish-axi`, `quota-axi`, `tasks-axi`, `acpx`, `chrome-devtools-mcp` (wrapping both `chrome-devtools` and `chrome-devtools-mcp`), `forgejo-axi`, `ondine`, `backpass`, `compact-adviser`, and `api-anything` (including its skill merged with `blueprint/config/api-anything-skill.md`).
  The fleet requires at least `quota-axi` `0.1.54` and `tasks-axi` `0.2.6`.
  Each npm pin is verified against the registry's `dist.integrity` (`sha512-...`) and locked with its full transitive dependency tree in `nix/pkgs/locks/npm/<tool>.json`.
- `agents` profile, `omp` marketplace plugins (not pinned): `ponytail` ([DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail)), `i-have-adhd` ([ayghri/i-have-adhd](https://github.com/ayghri/i-have-adhd)), and `caveman` ([JuliusBrussee/caveman](https://github.com/JuliusBrussee/caveman)). Each switch installs them with `scripts/provisions.py --nix --npm` (`nix/home/tools.nix`).
- `agents` profile, `no-mistakes` pi adapter check: `nix/pkgs/omp-as-pi.nix` packages `omp-as-pi` and `omp-as-pi-check-adapter` (`blueprint/config/omp-as-pi/check-adapter.sh`).
  Each switch runs `omp-as-pi-check-adapter` against the pinned `no-mistakes` tag and switches the gate agent to `acp:omp` if a pinned adapter source changed (`nix/home/agents.nix`).
- Optional profiles: `concord`, `slk` (`chat`); `jj` (`jj`); `sccache` and `rustup-init` (`development`, `sgrep`, `fleet_browsers`, `fleet_guards`); `runner-up` (`runner_up`); `signal-cli` (`signal`); `cloudflared` (`gateway` and iMessage cards); and `sgrep` (`nix/pkgs/sgrep.nix`, built with `rustPlatform.buildRustPackage` against `nix/pkgs/locks/sgrep.Cargo.lock` and its pinned `tree-sitter-language-pack` parser bundle under `sgrep.tslp_bundle` in `nix/pkgs/pins.json`, refreshed with `sgrep.Cargo.lock` after the 72-hour gate and `.sha256` sidecar check).

For its release lookups, `scripts/provisions.py` falls back from the GitHub API (60 unauthenticated requests/hour per IP) to `github.com` public release pages on HTTP 403 or 429, and uses `GITHUB_TOKEN` when set.

## Diagrams

The `agents` profile packages [Ondine](https://github.com/wevm/ondine) as `nix/pkgs/ondine.nix`, pinned in `nix/pkgs/pins.json`.
The public [diagram rule](../blueprint/rules/public/ondine-diagrams.md) makes Ondine the default when `profiles.public_skills` is on.
Run `ondine file.md --svg` to write local SVG files instead of sending private diagrams to `ondine.sh`.

## Schedule viewer

[`tools/schedules/package.json`](../tools/schedules/package.json) and the six terminal panes (`tools/usage-tui`, `tools/crewboard-tui`, `tools/browser-tui`, `tools/fleet-health`, `tools/runs-tui`, `tools/lavish-tui`) share `@opentui/core` `0.6.6`.
`nix/pkgs/opentui-deps.nix` fetches every production package from `tools/schedules/bun.lock` by its exact SRI `sha512` hash and builds a single offline `node_modules` tree.
`tests/test_bump_nix_pins.py` verifies `nix/pkgs/opentui-deps.nix` stays in sync with every `tools/*/bun.lock`.
See [Schedule viewer](configuration.md#schedule-viewer) for its controls and inventory limits.

## Repository tooling

`onboard.sh`, `pyproject.toml`, `uv.lock`, `flake.lock`:

- `uv.lock` pins the repository's Python tooling (`jsonschema`, `PyYAML`, `pytest`, `ruff`, `towncrier`) and `cryptography` for the `dia-cookies` tests.
- `flake.lock` pins `nixpkgs` (`nixos-26.11`), `system-manager`, and `home-manager`.
- `nix/system-manager.nix` builds the pinned `system-manager` engine with the fixes in [`blueprint/patches/system-manager`](../blueprint/patches/system-manager/README.md); a `flake.lock` bump that brings a fix upstream drops its patch.

## Instagram Python environments

The listener, poller, reply command, and curator run `instagrapi` in isolated `uv` environments with `certifi>=2026.10.19` and `--no-project`, using the emSign-free CA trust environment.

## vphone-linux

`nix/pkgs/vphone-linux.nix` pins the [vphone-linux](https://github.com/YahiaAngelo/vphone-linux) release archive by tag and SHA-256 in `nix/pkgs/pins.json`.
See the [upstream setup](https://github.com/YahiaAngelo/vphone-linux/blob/main/docs/SETUP.md) for host VM creation steps.

## Neovim and LazyVim

Every host gets pinned `nvim` (`nix/pkgs/nvim.nix`).
The vendored [LazyVim starter](https://github.com/LazyVim/starter) lives in `blueprint/config/nvim/` (upstream commit `803bc181d7c0d6d5eeba9274d9be49b287294d99`) with `lua/plugins/pyrefly.lua` wired to `pyrefly` on `PATH`.

## Agent skills

- `nix/pkgs/kun-skill.nix` pins [kunchenguid/kun](https://github.com/kunchenguid/kun) by commit SHA and archive hash in `nix/pkgs/pins.json`, writing `.crewship-sha` at build time.
- `nix/pkgs/vision-skill.nix` and `nix/pkgs/security-audit-skill.nix` pin [kunchenguid/vision](https://github.com/kunchenguid/vision) and [cloudflare/security-audit-skill](https://github.com/cloudflare/security-audit-skill) the same way, writing `.crewship-source`.
- `nix/pkgs/crewship-skills.nix` packages `blueprint/skills/public`, `blueprint/rules/public`, `blueprint/config/AGENTS.md`, `blueprint/config/api-anything-skill.md`, and `blueprint/config/omp-compact-adviser.ts`.
- `nix/pkgs/api-anything.nix` installs the `api-anything` skill merged with `blueprint/config/api-anything-skill.md`.

## Ubuntu packages

`nix/pkgs/lib/pkg-sets.nix` names the host package sets, as `nixpkgs` packages pinned by `flake.lock`:

- `base` (wired in `nix/system/base.nix`): `curl`, `git`, `gcc`, `gnupg`, `jq`, `gnutar`, `unzip`, `xz`, `zstd`, `procps`, `ripgrep`, `bubblewrap`, `acl`, `python3`, `openssl`, `rsync`, `mosh`, `zoxide`.
- `development` (wired in `nix/system/base.nix`): `pkg-config`, `cmake`, `mold` (the distro keeps kernel, libc, CA store, and `-dev`/`-venv`/GTK packages).
- `docker`: `docker`, `docker-compose`.
- `desktop`: `xfce.xfwm4`, `xfce.xfce4-terminal`, `dbus`, `xorg.xauth`, `xorg.xsetroot`, `dejavu_fonts`, `tigervnc`, `novnc`, `python3Packages.websockify`, `iproute2`.
- `tailscale`: `tailscale`.
- `voxlRuntime`: `xorg.xorgserver`, `xfce.xfwm4`.

## Optional fleet browsers

- `nix/pkgs/obscura.nix` pins the [h4ckf0r0day/obscura](https://github.com/h4ckf0r0day/obscura) release archive (`obscura` and `obscura-worker`) by SHA-256.
- `nix/pkgs/voxl.nix` pins the [tembo/voxl](https://github.com/tembo/voxl) source crate by SHA-256 and builds it with `rustPlatform.buildRustPackage` against `nix/pkgs/locks/voxl.Cargo.lock` and native dependencies (`clang`, `pkg-config`, `x264`, `libyuv`, `libopus`, `libpulseaudio`, `libxcb`, `esbuild`).

## Optional project databases

The `project_databases` profile uses official container images through Docker Compose.
See [Project databases](project-databases.md) for setup, backups, and removal.

## Koncreet

`nix/pkgs/koncreet.nix` pins [jimididit/koncreet](https://github.com/jimididit/koncreet) by SHA-256, checks `blueprint/patches/koncreet/ubuntu-26.04.patch` with `patch --dry-run` before applying it atomically, and records the result in `patch-outcome`.

## Forgejo

`nix/pkgs/forgejo.nix` pins the [Codeberg Forgejo](https://codeberg.org/forgejo/forgejo/releases) Linux binary and its detached `.asc` signature by SHA-256 in `nix/pkgs/pins.json`.
`scripts/bump_nix_pins.py` refreshes `nix/pkgs/keys/forgejo-release-key.asc` from `keys.openpgp.org` by its full primary fingerprint (`EB114F5E6C0DC2BCDD183550A4B61A2DC5923710`) so signing subkey rotations are picked up automatically, and both the bumper and `nix/pkgs/forgejo.nix` verify the signature with `gpgv`, failing on any mismatch.

## Chrome autopruner

`nix/pkgs/chrome-autoprune-python.nix` provides a private Python runtime with `psutil` from `nixpkgs`, verified at build time to provide `psutil >= 6` (`Process.net_connections()`) and wrapped with the emSign-free CA bundle.

## iMessage bridge

`nix/pkgs/imessage-deps.nix` pins `spectrum-ts`, `tz-lookup`, and their full transitive dependency tree in `nix/pkgs/locks/npm/imessage-deps.json` for `apps/imessage`.
`nix/pkgs/fm-imessage.nix` and `nix/pkgs/fm-location.nix` package the bridge CLI helpers.

## Crew board

`nix/pkgs/crewboard.nix`, `nix/pkgs/fm-gh-webhook.nix`, and `nix/pkgs/fm-token-accel.nix` build the three local Rust services (`apps/crewboard`, `apps/fm-gh-webhook`, `apps/fm-token-accel`) with `rustPlatform.buildRustPackage` against their checked-in `Cargo.lock` files.

## Firstmate

`nix/pkgs/firstmate.nix` pins upstream [Firstmate](https://github.com/kunchenguid/firstmate) by commit SHA and archive hash in `nix/pkgs/pins.json` (moved after a 3-day cooldown by `.github/workflows/bump-nix-pins.yml`) and applies the carried patch layer at build time.
The pin is the one base: patches are written, tested and installed on it, and only the pin bump moves it.

### Firstmate patch layer

`blueprint/patches/firstmate/` holds fixes that upstream Firstmate does not have yet.
Apply builds one local commit per patch on top of the Firstmate revision pinned in `nix/pkgs/pins.json`, in file-name order.
Each commit takes its author, date, and message from the patch file, plus a `Crewship-Patch: <file name>` trailer, so an unchanged host gets the same commits again and the apply changes nothing.
`nix/pkgs/firstmate.nix` applies the same patch layer via `scripts/firstmate-patch-layer.sh` at build time.

| Patch                                           | What it does                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| ----------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `0001-watch-wake-on-queued-inbox-note.patch`    | The watcher wakes Firstmate on its next cycle when an inbox note is queued. Without it, the note waits for an unrelated wake, which can take hours.                                                                                                                                                                                                                                                                                                                                                                                                                         |
| `0002-watch-end-idle-wait-for-inbox-note.patch` | The watcher ends its idle wait within about 1 s when an inbox note arrives. See [iMessage routing](imessage.md#what-it-does) for when the bridge creates a note.                                                                                                                                                                                                                                                                                                                                                                                                            |
| `0003-brief-crewboard.patch`                    | Adds the optional [Firstmate board instructions](board.md#firstmate-instructions).                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| `0004-watch-crewboard-event-source.patch`       | Needs 0001 and 0002. With the board on, a message on the board's `fm` topic wakes Firstmate within about 1 s, and an optional doorbell rings a task's pane for a `task/<id>` message ([Wake Firstmate from the board](board.md#wake-firstmate-from-the-board)). `jq` is a runtime need; the host packages already install it.                                                                                                                                                                                                                                               |
| `0005-herdr-pane-life.patch`                    | A Herdr pane closes when its agent exits cleanly, and a pane closed on purpose is never relaunched: not by secondmate liveness, not by the stale wake. A crash leaves the pane as a `dead` husk, and that is still recovered. Pairs with `[session] resume_agents_on_restore = false` in [Herdr](herdr.md).                                                                                                                                                                                                                                                                 |
| `0006-decision-queue.patch`                     | With `config/decision-queue` present, the watcher queues decision records and runs `import` and `dispatch` about once per minute. Up to three workers ask the owner through `fm-imessage`. The queue sends one digest for decisions over the limit. A second mate's `done` line can send a rate-limited progress text. At the attempt limit, the queue uses the [supervisor inbox handoff](recovery.md#decision-dispatch-stops) without sending the raw note. The reply reader uses `jq` and the bridge's `routing.jsonl`.                                                  |
| `0008-spawn-quota-check.patch`                  | A fresh ship or scout spawn reads provider quota headroom before launch and defers with exit 75 when neither the chosen model nor any model of its chain has quota left; the task stays queued. A missing `quota-axi` or an unreadable reading never stops a spawn.                                                                                                                                                                                                                                                                                                         |
| `0009-decision-queue-board-close.patch`         | A record close (the board close) also resolves the decision in the first mate's open-decisions ledger for the same key, with the same effect as `fm-send.sh --resolve-key`: the opening helper gets the close notice and the first mate stops listing a stale decision. When the worker record of the decision is gone, the close writes the resolution to the ledger directly and returns 0; a live worker keeps the `fm-send` path. Stale closes send nothing, a close after a relayed answer is a no-op, and any other send failure returns 1 with the reason on stderr. |
| `0010-approval-merge-follow-through.patch`      | Records a captain-approved GitHub pull request at its reviewed head. The Firstmate heartbeat lists approved pull requests that GitHub still reports as ready and unmerged. The check does not grant merge authority.                                                                                                                                                                                                                                                                                                                                                        |
| `0011-watch-wake-as-steer.patch`                | The primary watch wakes Firstmate with a steering message instead of a follow-up, so an idle session starts a turn for a wake whatever its last context message is.                                                                                                                                                                                                                                                                                                                                                                                                         |
| `0012-watch-signal-new-lines.patch`             | A signal wake fires only for status bytes that the wake drain did not present before. Without it, a line the drain already presented wakes the watcher again on its next cycle, and each such wake costs one supervisor turn.                                                                                                                                                                                                                                                                                                                                               |
| `0013-secondmate-restart-allowlist.patch`       | `fm-secondmate-restart.sh --after-allowlist-change` is a check for a supervision pass. When `enabledModels` of the omp config differs from the value recorded at the last completed pass, it restarts each live second mate once, one at a time, with the existing persist-then-restart pass, and prints one result line per mate. A mate with no live session is reported and not restarted. A failed restart keeps the old value, so the next run retries.                                                                                                                |
| `0014-mate-model-check.patch`                   | Flags a second mate whose live model is outside the omp allowlist or off the model pin of `config/secondmate-harness`. It prints one line per violated rule and exits 1 when it printed any. It only reads; it restarts nothing.                                                                                                                                                                                                                                                                                                                                            |
| `0015-control-relaunch.patch`                   | `fm-control relaunch` writes the launch output to `state/<id>.relaunch.log` and prints its last lines when the launch fails. It refuses before the old agent stops when a spawn lock for the task stays held, and holds a second mate's liveness lock for the whole relaunch, so the watcher cannot respawn the mate it just stopped. A launch that fails after the stop appends a `blocked` line to the task's status file and writes `launch_error` to the relaunch journal.                                                                                              |
| `0016-inbox-doorbell-composer.patch`            | The ring reads the composer again after a delivery attempt and submits a stuck copy of its constant doorbell line once. Whenever it leaves that line in the composer, busy pane included, it stamps `.doorbell-sent`; the watcher then presses Enter once per quiet poll and removes the stamp only after a capture shows the line gone. After 5 such polls (`FM_TASK_INBOX_STUCK_POLLS`) it writes one triage line and wakes Firstmate. A text a person typed is never submitted and never cleared.                                                                        |
| `0017-relaunch-keeps-meta.patch`                | A failed or refused relaunch of a task keeps its prior `state/<id>.meta`: a respawn that fails after it replaced the record puts the old record back, and the `fm-control.sh relaunch` rollback restores its saved copy when none is left. A spawn refused by its spawn lock prints one error line that names the task, the lock holder, and the age of the lock.                                                                                                                                                                                                           |
| `0018-failed-relaunch-relaunchable.patch`       | A second mate whose last relaunch attempt failed stays relaunchable: a missing Herdr pane is read as closed on purpose only when no failed attempt is behind it, and a successful relaunch removes a stale `.secondmate-closed-<id>` marker.                                                                                                                                                                                                                                                                                                                                |
| `0019-status-stamp-malformed.patch`             | `status_stamp_line` puts the current time in a status line whose time tag holds no digits, such as an unfilled `[at=%s]`. Before, it kept the line, so the status file held a line with no time. A tag with digits stays, and the key, correlation tag, and note stay as written.                                                                                                                                                                                                                                                                                           |
| `0020-pending-reply-tokenless-answer.patch`     | While a delivered marked request waits, each new line in the parent status file of the mate that holds no `corr=` token gets one `note` line in that file. It names the task, the pending-reply id, the token, and the first 160 characters of the line. The note never resolves the request and blocks nothing.                                                                                                                                                                                                                                                            |
| `0021-pending-reply-unknown-delivery.patch`     | A record escalated with no delivery proof can now end. Once the request is 30 minutes old and the endpoint of the mate answers a backend probe, the recovery send runs once with the same body; a confirmed send proves delivery. After 6 hours with no delivery marker the record closes with one `resolved [key=pending-reply-<id>]` line whose `via=` names the cause, `delivery-unknown-expired`.                                                                                                                                                                       |
| `0022-session-start-memory-budget.patch`        | The CONTEXT section of `fm-session-start.sh`, on startup and on `--reemit`, counts `data/captain.md`, `data/captain-shared.md`, and `data/learnings.md` against `config/startup-memory-budget` (estimate: bytes / 3, rounded up). The first file that does not fit prints its leading whole lines up to the budget, then one `TRUNCATED` line that names the file to read in full; later files then print only that line. An unreadable setting prints every file in full and says so.                                                                                      |
| `0023-watch-mate-model-check.patch`             | The watcher's check sweep runs `bin/fm-check-mate-model.sh` (patch 0014) and wakes Firstmate with a `check: mate-model:` line. It wakes again only when the output changes; an empty output clears the record, so a finding that comes back wakes again.                                                                                                                                                                                                                                                                                                                    |
| `0024-brief-scratch-folder-rule.patch`          | Ship and scout briefs always carry the scratch-folder rule of `blueprint/config/brief-include.md` once, in the home brief additions section, also when the home has no `config/brief-include.md`. That file is not inheritable config, so second mate homes never had the rule. Secondmate charters do not take it.                                                                                                                                                                                                                                                         |
| `0025-watch-checkpoint-stop-term.patch`         | `bin/fm-watch-checkpoint.sh` stops `bin/fm-watch.sh` with `TERM` instead of `INT` at its checkpoint bound. On Bash 5.2 under contention, `bin/fm-watch.sh` can drop `SIGINT` and run until `timeout` escalates to `SIGKILL` (exit 137); `TERM` uses the watcher's existing native fatal-signal handling and `EXIT` cleanup.                                                                                                                                                                                                                                               |
| `0026-session-start-compact-digest.patch`       | After compaction, `bin/fm-sessionstart-run.sh` uses Python 3 to limit the whole digest to 48 KiB, including a 64-byte allowance for the operational header. This covers full recovery and queued wakes during re-emission. On overflow the notice points to the complete output in a private `state/.compact-digest-*.txt` file. Read the wake queue and final status there before acting. Each overflow removes snapshots older than seven days. Normal startup and `config/startup-memory-budget` are unchanged. |

Carried patches never change a test file Firstmate owns unless the change itself requires it; new tests ship as new files:

| Patch  | Test files it adds (new)                                                                 | Firstmate-owned test files it changes           |
| ------ | ---------------------------------------------------------------------------------------- | ----------------------------------------------- |
| `0001` | `tests/fm-inbox-surface.test.sh`                                                         | -                                               |
| `0002` | `tests/fm-watch-queue-wait.test.sh`                                                      | -                                               |
| `0003` | -                                                                                        | -                                               |
| `0004` | `tests/fm-board-bridge.test.sh`                                                          | -                                               |
| `0005` | `tests/fm-herdr-closed-pane.test.sh`                                                     | -                                               |
| `0006` | `tests/fm-decision-queue.test.sh`                                                        | -                                               |
| `0007` | `tests/fm-pr-poll-webhook.test.sh`                                                       | `tests/fm-pr-check-security.test.sh`            |
| `0008` | -                                                                                        | -                                               |
| `0009` | `tests/fm-decision-queue-parent.test.sh`, `tests/test_firstmate_decision_close_patch.py` | -                                               |
| `0010` | `tests/fm-pr-approval.test.sh`                                                           | -                                               |
| `0011` | `tests/test_firstmate_wake_steer_patch.py`                                               | -                                               |
| `0012` | `tests/fm-watch-signal-new-lines.test.sh`                                                | -                                               |
| `0013` | `tests/test_firstmate_restart_allowlist_patch.py`                                        | -                                               |
| `0014` | `tests/test_firstmate_mate_model_check_patch.py`                                         | -                                               |
| `0015` | `tests/test_firstmate_control_relaunch_patch.py`                                         | -                                               |
| `0016` | `tests/test_firstmate_doorbell_composer_patch.py`                                        | -                                               |
| `0017` | `tests/test_firstmate_relaunch_meta_patch.py`                                            | -                                               |
| `0018` | `tests/test_firstmate_failed_relaunch_patch.py`                                          | -                                               |
| `0019` | `tests/test_firstmate_status_stamp_patch.py`                                             | -                                               |
| `0020` | `tests/test_firstmate_pending_reply_tokenless_patch.py`                                  | -                                               |
| `0021` | `tests/test_firstmate_pending_reply_unknown_delivery_patch.py`                           | -                                               |
| `0022` | -                                                                                        | `tests/fm-session-start.test.sh` (one new test) |
| `0023` | `tests/test_firstmate_mate_model_check_patch.py` (one new test)                          | -                                               |
| `0024` | `tests/test_firstmate_brief_scratch_patch.py`                                            | `tests/fm-brief.test.sh` (the absent-include case) |
| `0025` | -                                                                                        | `tests/fm-watch-checkpoint.test.sh` (signal name updated from `INT` to `TERM`) |
| `0026` | `tests/test_firstmate_session_start_budget_patch.py` (two new tests)                     | -                                               |

Patch 0008 changes only `bin/fm-spawn.sh`, so its coverage lives in this repository: `tests/test_firstmate_patches.py` drives it through `tests/fm-spawn-quota-check.test.sh` against a clone of upstream.

The layer is written and tested against one upstream revision: the pin in `nix/pkgs/pins.json`, which CI clones for the patch tests.
Only the daily pin bump (`.github/workflows/bump-nix-pins.yml`) moves it.
The bump rebases the layer onto the candidate revision with `scripts/firstmate-patch-layer.sh refit`, which applies each patch three-way and rewrites a patch that fits only three-way against the new revision.
The refit layer must then apply as written to the candidate's archive, as the Nix build does.
The bump pull request carries the new pin and the refit patch files together, and its CI runs the patch tests on the new pin.
When a patch conflicts with the candidate, the bump errors and keeps the pin and the patches.
A scheduled workflow (`.github/workflows/firstmate-patch-drift.yml`) checks daily that the layer still fits live `origin/main`, as an early warning before the next bump. It files or updates a bug issue when it stops, and when a run passes again it comments the passing run link on that open issue and closes it.

How apply handles each case:

- Upstream moved: nothing changes on a host until a pin bump merges. Then apply builds the layer again on the new pin.
- Upstream already has a patch's change: apply prints `skipped, upstream already has it: <file>` and makes no commit for it.
- A patch no longer applies to the pin: the play stops and leaves the checkout as it was. The pin bump refuses such a pin, so this happens only with an edited patch file.
- The clone lacks the pinned commit, for example a fork in `firstmate.url`: the play stops and leaves the checkout as it was.
- Local commits: every commit on `main` that is not upstream must carry the `Crewship-Patch` trailer. Apply replaces all of them with the rebuilt layer, so an edited, added, or dropped patch needs no manual step. Apply refuses any commit without the trailer, and a dirty tree or another branch, and never resets, stashes, or cleans. A fork home keeps its own commits and layers on its own HEAD with `--local`; see [Fork homes](../blueprint/patches/firstmate/README.md#fork-homes).

Verification requires `main` to be exactly the pinned revision plus the patch layer.
To update a patch, edit its file in a pull request.
To drop a patch, delete its file, once upstream has it or when it is no longer needed.
On the next apply, each host rebuilds the layer from the files.

## Container images

`Dockerfile` and `compose.yml` build the Ubuntu worker image and optional local services (`postgres:18-bookworm`, `redis:8-alpine`, digest-pinned from `mirror.gcr.io`).

## Assumed on the host

The recipe never installs Ubuntu itself, `sudo`, or user credentials.
See [Working on Crewship itself](../CONTRIBUTING.md#working-on-crewship-itself) for host prerequisites and [Setup](../SETUP.md) for manual sign-in steps.
