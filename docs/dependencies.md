# Dependencies

Every host tool is packaged in `nix/pkgs/` and pinned by cryptographic hash in `nix/pkgs/pins.json` or `flake.lock`.
A daily workflow (`.github/workflows/bump-nix-pins.yml`) runs `scripts/bump_nix_pins.py` to move each pin to the newest upstream release once that release is at least 3 days (72 hours) old.
The bumper verifies publisher checksums before updating any pin and opens a pull request so CI builds and tests the new release before merge.
During the transition from Ansible to Nix, legacy `./ship.sh launch` still runs `scripts/provisions.py` and existing `blueprint/ansible/tasks/` files until the area modules switch their units to the Nix packages.

## CA trust and security minimums

`nix/pkgs/ca-bundle.nix` builds a filtered Mozilla CA bundle from `pkgs.cacert` and removes all four compromised emSign roots (`emSign Root CA - C1`, `emSign Root CA - G1`, `emSign ECC Root CA - C3`, and `emSign ECC Root CA - G3`, plus any other `emSign` or `eMudhra` certificate; [GHSA-6q48-6c7w-9gw2](https://github.com/certifi/python-certifi/security/advisories/GHSA-6q48-6c7w-9gw2)).
The derivation runs Python's `ssl` module at build time and fails the build if any `emSign` or `eMudhra` root remains trusted.
`nix/system/base.nix` installs the filtered bundle at `/etc/crewship/ca-bundle.crt` and exports trust variables in `/etc/profile.d/60-crewship-trust.sh`.
`nix/home/crew.nix` sets the same variables in both `home.sessionVariables` and `systemd.user.sessionVariables`:

- `SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, and `PIP_CERT` point to the filtered Nix CA bundle.
- `PIP_USE_DEPRECATED=legacy-certs` disables pip's additive truststore backend.
- `NODE_OPTIONS` sets `--no-use-system-ca --no-use-bundled-ca --use-openssl-ca` so Node uses only the filtered OpenSSL CA bundle.

Node pins enforce security minimums of `22.23.4`, `24.22.1`, and `26.12.1` in their respective major lines (`scripts/provisions.py:require_secure_node`).
`scripts/bump_nix_pins.py` rejects any Node release below those floors or younger than 72 hours.
Legacy Ansible hosts keep the equivalent `preflight.yml` emSign distrust and `ca-certificates` checks until switched to full Nix.

## Pinned releases

`nix/pkgs/pins.json` records each external tool's `version`, `published_at`, `url`, and lowercase 64-hex `sha256` (verified by Nix `fetchurl`).
`nix/pkgs/lib/mk-pinned.nix` builds the native binary and npm tool derivations from that manifest.
Releases younger than 72 hours are never promoted by `scripts/bump_nix_pins.py`.

### Latest releases

Native binary packages in `nix/pkgs/`:

- Core: `bun` ([oven-sh/bun](https://github.com/oven-sh/bun)), `uv` ([astral-sh/uv](https://github.com/astral-sh/uv)), `btop` (`btop-bin`, [aristocratos/btop](https://github.com/aristocratos/btop)), `tuios` ([Gaurav-Gosain/tuios](https://github.com/Gaurav-Gosain/tuios), `checksums.txt`), `sentrux` ([sentrux/sentrux](https://github.com/sentrux/sentrux), bundled with matching `sentrux-grammars` in `$out/share/sentrux/grammars/`), `fallow` ([fallow-rs/fallow](https://github.com/fallow-rs/fallow)), `pyrefly` ([pyrefly-org/pyrefly](https://github.com/pyrefly-org/pyrefly), `.sha256`), `blaze` (`blaze-bin`, [indexable-inc/blaze](https://github.com/indexable-inc/blaze), pin-locked to `v0.20261105.4` per issue #1495), `node` ([nodejs.org](https://nodejs.org/dist/index.json), `SHASUMS256.txt`, wrapped with emSign-free CA trust), `nvim` ([neovim/neovim](https://github.com/neovim/neovim)), and `rex` ([Superlogical stable](https://blob.superlogical.com/api/releases/rex/stable)).
- `agents` profile, native: `gh` ([cli/cli](https://github.com/cli/cli)), `no-mistakes` ([kunchenguid/no-mistakes](https://github.com/kunchenguid/no-mistakes), prerelease channel with 3-day age gate), `treehouse` ([kunchenguid/treehouse](https://github.com/kunchenguid/treehouse)), `gws` ([googleworkspace/cli](https://github.com/googleworkspace/cli), `.sha256`), `rtk` ([rtk-ai/rtk](https://github.com/rtk-ai/rtk), `checksums.txt`), and `rtk-hook` (pre-generated Claude Code hook and omp extension built offline from pinned `rtk`).
- `agents` profile, npm: `omp` (`@oh-my-pi/pi-coding-agent`), `chrome-devtools-axi`, `gh-axi`, `lavish-axi`, `quota-axi`, `tasks-axi`, `acpx`, `chrome-devtools-mcp`, `forgejo-axi`, `ondine`, `backpass`, `compact-adviser`, and `api-anything` (including its skill merged with `blueprint/config/api-anything-skill.md`).
  Each npm pin is verified against the registry's `dist.integrity` (`sha512-...`) and recorded with its tarball `sha256` and publication timestamp.
- Optional profiles: `concord`, `slk` (`chat`); `jj` (`jj`); `sccache` and `rustup-init` (`development`, `sgrep`, `fleet_browsers`, `fleet_guards`); `runner-up` (`runner_up`); `signal-cli` (`signal`); `cloudflared` (`gateway` and iMessage cards); and `sgrep` (`nix/pkgs/sgrep.nix`, built with `rustPlatform.buildRustPackage` against `nix/pkgs/locks/sgrep.Cargo.lock`).

## Diagrams

The `agents` profile packages [Ondine](https://github.com/wevm/ondine) as `nix/pkgs/ondine.nix`, pinned in `nix/pkgs/pins.json`.
The public [diagram rule](../blueprint/rules/public/ondine-diagrams.md) makes Ondine the default when `profiles.public_skills` is on.
Run `ondine file.md --svg` to write local SVG files instead of sending private diagrams to `ondine.sh`.

## Schedule viewer

[`tools/schedules/package.json`](../tools/schedules/package.json) and the six terminal panes (`tools/usage-tui`, `tools/crewboard-tui`, `tools/browser-tui`, `tools/fleet-health`, `tools/runs-tui`, `tools/lavish-tui`) share `@opentui/core` `0.6.6`.
`nix/pkgs/opentui-deps.nix` fetches every production package from `tools/schedules/bun.lock` by its exact SRI `sha512` hash and builds a single offline `node_modules` tree.
See [Schedule viewer](configuration.md#schedule-viewer) for its controls and inventory limits.

## Cloudflare runner Worker

[`blueprint/containers/cf-runner/package.json`](../blueprint/containers/cf-runner/package.json) pins `@cloudflare/containers` and Wrangler, and [`package-lock.json`](../blueprint/containers/cf-runner/package-lock.json) pins the rest of their dependency tree.
The deploy uploads what these packages build, so it [installs the lockfile](cloudflare-runner.md#deploying-and-changing-it) and not the newest releases.

## Repository tooling

`onboard.sh`, `pyproject.toml`, `uv.lock`, `flake.lock`:

- `uv.lock` pins the repository's Python development and Ansible tooling (`ansible-core`, `jsonschema`, `PyYAML`, `pytest`, `ruff`).
- `flake.lock` pins `nixpkgs` (`nixos-26.11`), `system-manager`, and `home-manager`.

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
- `nix/pkgs/crewship-skills.nix` packages `blueprint/skills/public`, `blueprint/rules/public`, `blueprint/config/AGENTS.md`, `blueprint/config/api-anything-skill.md`, and `blueprint/config/omp-compact-adviser.ts`.
- `nix/pkgs/api-anything.nix` installs the `api-anything` skill merged with `blueprint/config/api-anything-skill.md`.

## Ubuntu packages

`nix/pkgs/lib/pkg-sets.nix` maps the `blueprint/ansible/group_vars/all/packages.yml`, `docker.yml`, `tailscale.yml`, and `fleet-browsers.yml` package sets to `nixpkgs` packages pinned by `flake.lock`, wired in `nix/system/base.nix`:

- `base`: `curl`, `git`, `gcc`, `gnupg`, `jq`, `gnutar`, `unzip`, `xz`, `zstd`, `procps`, `ripgrep`, `bubblewrap`, `acl`, `python3`, `openssl`, `rsync`, `mosh`, `zoxide`, `gtk3`.
- `headlessBrowser`: `libXcomposite`, `libXdamage`, `libXfixes`, `libXrandr`, `alsa-lib`, `atk`, `at-spi2-atk`, `at-spi2-core`, `mesa`, `nss`, `nspr`, `libxkbcommon`, `dejavu_fonts`.
- `chat`: `libGL`, `pipewire`, `libva`.
- `development`: `gcc`, `gnumake`, `pkg-config`, `openssl.dev`, `python3`, `cmake`, `mold`.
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

`nix/pkgs/koncreet.nix` pins [jimididit/koncreet](https://github.com/jimididit/koncreet) by SHA-256 and applies `blueprint/patches/koncreet/ubuntu-26.04.patch` at build time.

## Forgejo

`nix/pkgs/forgejo.nix` pins the [Codeberg Forgejo](https://codeberg.org/forgejo/forgejo/releases) Linux binary and its detached `.asc` signature by SHA-256 in `nix/pkgs/pins.json`.
Both `scripts/bump_nix_pins.py` (at pin-bump time) and `nix/pkgs/forgejo.nix` (at Nix build time) verify the signature offline with `gpgv` against the pinned release key in `nix/pkgs/keys/forgejo-release-key.asc` (`EB114F5E6C0DC2BCDD183550A4B61A2DC5923710`), failing on any mismatch.

## Chrome autopruner

`nix/pkgs/chrome-autoprune-python.nix` provides a private Python runtime with `psutil` from `nixpkgs`, verified at build time to provide `psutil >= 6` (`Process.net_connections()`) and wrapped with the emSign-free CA bundle.

## iMessage bridge

`nix/pkgs/imessage-deps.nix` pins `spectrum-ts` and `tz-lookup` by tarball SHA-256 in `nix/pkgs/pins.json` for `apps/imessage`.
`nix/pkgs/fm-imessage.nix` and `nix/pkgs/fm-location.nix` package the bridge CLI helpers.

## Crew board

`nix/pkgs/crewboard.nix`, `nix/pkgs/fm-gh-webhook.nix`, and `nix/pkgs/fm-token-accel.nix` build the three local Rust services (`apps/crewboard`, `apps/fm-gh-webhook`, `apps/fm-token-accel`) with `rustPlatform.buildRustPackage` against their checked-in `Cargo.lock` files.

## Firstmate

During the transition, `blueprint/ansible/tasks/firstmate.yml` clones `crewship.firstmate.url` and layers `blueprint/patches/firstmate/` on top of `origin/main` (falling back to `blueprint/patches/firstmate/verified-revision`).
A daily workflow (`.github/workflows/firstmate-patch-drift.yml`) checks that the patch layer still applies to live upstream `main`.
See `blueprint/patches/firstmate/README.md` for patch details and fork homes.

## Container images

`Dockerfile` and `compose.yml` build the Ubuntu worker image and optional local services (`postgres:18-bookworm`, `redis:8-alpine`, digest-pinned from `mirror.gcr.io`).
Part 7 of the Nix migration switches the worker image and fresh installers to Nix.

## Assumed on the host

The recipe never installs Ubuntu itself, `sudo`, or user credentials.
See [Working on Crewship itself](../CONTRIBUTING.md#working-on-crewship-itself) for host prerequisites and [Setup](../SETUP.md) for manual sign-in steps.
