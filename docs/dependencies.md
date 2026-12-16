# Dependencies

Everything the recipe installs, grouped by source.
Each `./ship.sh launch` resolves the newest tool releases once, then installs those releases.
Re-running apply upgrades an existing host.
The installer verifies downloads against publisher checksums and refuses releases without them.
Optional Koncreet failures produce a warning instead.
See [Latest releases](#latest-releases) and [Neovim and LazyVim](#neovim-and-lazyvim) for source builds and Git downloads without publisher checksums, and [Agent skills](#agent-skills) for the kun skill.
Neovim downloads its plugins on first start, not during apply.
The installer records resolved releases in `~/.local/share/crewship/resolved.json` for the container smoke checks.
`blueprint/ansible/tasks/verify.yml` also checks that Rex and omp run the resolved releases.
`./ship.sh chart` installs none of this.

### CA trust and security minimums

`launch` first disables the four Mozilla emSign entries in `/etc/ca-certificates.conf`.
If those entries change, it rebuilds the system CA store without the initial inspection.
Otherwise, it inspects the existing store and rebuilds only if that inspection fails.
It checks the CA bundle and hashed certificate directories before Ansible's first network lookup.
It then refreshes signed APT metadata, upgrades `ca-certificates` to the latest available package, and checks trust again.
The disabled roots are emSign Root CA - C1 and G1, and emSign ECC Root CA - C3 and G3.
An interrupted rebuild is retried when the effective trust store is still unsafe, even if all four configuration entries already match.
The [certifi advisory](https://github.com/certifi/python-certifi/security/advisories/GHSA-6q48-6c7w-9gw2) states: “Certifi 2026.10.18 removes root certificates from "emSign" from the root store.”
`chart` checks the existing trust store without upgrading packages.
If that check fails, update the system trust store before requesting a release preview.
The earlier bootstrap downloads require an already trusted system CA store.

Node still follows the newest release, with minimum versions of 22.23.4, 24.22.1, and 26.12.1 in their respective major lines.
The installer rejects older or unsupported releases.
It checks extracted executables before promotion and installed executables before linking them onto PATH.
A rejected archive leaves no installed artifact, so a corrected release can be retried.
Newer major lines remain eligible.

The recipe also directs new shell and user-service processes to the filtered system CA store.
It writes `.profile`, `.bashrc`, and `~/.config/environment.d/60-crewship-trust.conf`.
`SSL_CERT_FILE`, `REQUESTS_CA_BUNDLE`, and `PIP_CERT` select `/etc/ssl/certs/ca-certificates.crt`.
`NODE_OPTIONS` appends `--no-use-system-ca --no-use-bundled-ca --use-openssl-ca` to disable conflicting selectors and preserve unrelated Node flags.
Unlike `--use-system-ca`, this option replaces Node's bundled trust instead of adding system trust to it.
`PIP_USE_DEPRECATED=legacy-certs` disables pip's additive truststore backend, so `PIP_CERT` does not retain pip's vendored roots.
The version floors alone do not remove all compromised roots from published runtime bundles.
These settings do not modify installed CA bundles or add unused Python packages.

The default recipe does not add Python's `pip` or `certifi` packages when they are absent.
The repository lock excludes both packages, and uv creates the pruner and tool environments without pip seeds.
Adding unused packages would add another trust store without serving a runtime need.
The repository, pruner, and fdu environments require `pip>=26.2.2` and `certifi>=2026.10.19` when those packages are present.
After creating or updating the repository, pruner, and fdu environments, the recipe uses uv with system certificates to enforce these floors.
See [Instagram Python environments](#instagram-python-environments) for the isolated Instagram commands.
`onboard.sh` handles the repository environment selected by uv, including `UV_PROJECT_ENVIRONMENT`.
When uv is available, `ship.sh` does not run this repository-environment updater.
The updater uses uv, not the environment's pip.
The fdu installer selects the newest available releases even when `UV_RESOLUTION` requests older versions.
`uv pip` is a uv command, not a Python pip installation.
The optional desktop packages bring Ubuntu's `python3-certifi` through `websockify` and `requests`.
Ubuntu patches that certifi to use `/etc/ssl/certs/ca-certificates.crt`, so its trust update comes from `ca-certificates`.
The recipe does not replace distribution Python packages with PyPI packages.

For separately managed Python environments, select filtered system trust as described above before further pip downloads.
Then update any installed certifi and pip packages to the minimum versions above before updating Node.
Environments created outside Crewship remain outside this recipe.
The [certifi advisory](https://github.com/certifi/python-certifi/security/advisories/GHSA-6q48-6c7w-9gw2), [pip release notes](https://pip.pypa.io/en/stable/news/#v26-2-2), and [Node advisory](https://nodejs.org/en/blog/vulnerability/october-2026-security-releases) describe the fixes.
The sources do not prescribe a combined update order.

## Diagrams

The `agents` profile installs the latest published [Ondine](https://github.com/wevm/ondine) release from the npm registry.
It uses the existing bun installer with versioned prefixes, registry integrity checks, and command links.
No new profile or schema setting is needed.
The public [diagram rule](../blueprint/rules/public/ondine-diagrams.md) makes Ondine the default when `profiles.public_skills` is on.

Run `ondine diagram.mmd` to render compatible Mermaid source as `diagram.svg`, then link the SVG from Markdown.
The documentation uses Ondine's GitHub image blocks with light and dark variants.
Each `<!-- ondine:... -->` marker preserves the original source without data loss, with an added `accTitle` that describes the flow.
The public service at `ondine.sh` renders the source encoded in each image URL.
Do not send private diagrams to this service.
Use `ondine file.md --svg` to write local SVG files instead.

To edit a documentation diagram, run `ondine file.md --restore`, edit the restored fence, then run `ondine file.md`.
Run `ondine file.md --check` to check the result without writing files.

## Schedule viewer

[`tools/schedules/package.json`](../tools/schedules/package.json) declares the OpenTUI dependency.
[`tools/schedules/bun.lock`](../tools/schedules/bun.lock) records the exact versions, including native platform packages.
This is Crewship's own application dependency, so the lockfile stays checked in.
The existing Bun tool runs its native TypeScript API.
Provisioning installs production dependencies with `--frozen-lockfile --ignore-scripts`.
The read-only collector uses Python's standard library.
See [Schedule viewer](configuration.md#schedule-viewer) for its controls and inventory limits.

## Cloudflare runner Worker

[`blueprint/containers/cf-runner/package.json`](../blueprint/containers/cf-runner/package.json) pins `@cloudflare/containers` and Wrangler, and [`package-lock.json`](../blueprint/containers/cf-runner/package-lock.json) pins the rest of their dependency tree.
The deploy uploads what these packages build, so it [installs the lockfile](cloudflare-runner.md#deploying-and-changing-it) and not the newest releases.

## Repository tooling

`onboard.sh`, `pyproject.toml`, `uv.lock`

- The latest uv (below), then `uv sync --locked`: ansible-core 2.21.4, jsonschema 4.26.0, PyYAML 6.0.3. `uv.lock` is this repository's own development environment, so it stays locked.
- See [pyproject.toml](../pyproject.toml) for the dev dependency group.

## Instagram Python environments

The listener, poller, reply command, and curator run instagrapi in isolated uv environments with `certifi>=2026.10.19`.
Isolation prevents older pip or certifi packages in the base interpreter from entering these environments.
The commands also use `--no-project` so the current project's dependencies cannot add an older pip.
uv does not seed pip here, so no pip copy needs an update.
See [CA trust and security minimums](#ca-trust-and-security-minimums) for host trust setup before dependency downloads.
Already-running listeners keep their existing environment until restarted; this change applies to their next launch.

## Latest releases

`scripts/provisions.py`. Native tools are linked into `~/.local/bin`; the npm-registry tools are each installed with `bun add -g` (bun's global directory pointed at `~/.local/share/crewship/<tool>/<version>`, so `~/.bun` stays untouched; bun checks the registry integrity) and linked from there. Superseded versions stay on disk.
For `gh` and `gh-axi`, these links select [managed wrappers](omp.md#github-write-guard) instead of the upstream executables.
The installer resolves at most four independent release sources at once.
Tools from the same GitHub repository share one release lookup per apply.
Each npm metadata request has a 10-second socket timeout.
If `/latest` times out or returns HTTP 5xx, the installer tries the full package document once and reads `dist-tags.latest`.
Both requests use the same timeout, without extra retries or a cache.
Final lookup errors include the URL and attempt count, including incomplete reads, invalid npm JSON, and missing npm metadata fields.
The installer downloads and extracts at most four native assets at once.
Every native installation must pass verification before registry setup starts.
The installer runs at most four independent registry installations at once.
Plugin setup starts only after those installations succeed.
Bun output stays in one labeled block per package, including command failures.

- Always: bun ([oven-sh/bun](https://github.com/oven-sh/bun/releases/latest), the x64 `baseline` build), uv ([astral-sh/uv](https://github.com/astral-sh/uv/releases/latest)), btop ([aristocratos/btop](https://github.com/aristocratos/btop/releases/latest), the static musl build, linked as `btop-bin`; `btop` is the launcher in [btop](herdr.md#btop)), tuios ([Gaurav-Gosain/tuios](https://github.com/Gaurav-Gosain/tuios/releases/latest), verified against the release's `checksums.txt`, installed for the `machine-tuios` launcher in [maintenance/machine-tuios.sh](../blueprint/maintenance/machine-tuios.sh)), sentrux ([sentrux/sentrux](https://github.com/sentrux/sentrux/releases/latest), the binary plus the same release's `grammars-<platform>.tar.gz`, whose grammars are linked into `~/.sentrux/plugins/<language>/grammars/` so sentrux never downloads them itself, unverified, on first run), fallow ([fallow-rs/fallow](https://github.com/fallow-rs/fallow/releases/latest), the static musl binary `fallow-linux-<arch>-musl`, for the [quality gate](omp.md#quality-gate)), verified against the GitHub release-asset digest.
- [sgrep](https://github.com/context-dot-dev/sgrep) provides local search by meaning for code and documents.
  See the [`sgrep` profile](configuration.md#profiles) to enable it.
  Apply builds the latest default branch with `cargo install --git https://github.com/context-dot-dev/sgrep --locked`.
  Cargo verifies crates against the upstream `Cargo.lock`; upstream publishes no checksum for the source build.
  It uses the base ripgrep package and requires the [upstream Rust version](https://github.com/context-dot-dev/sgrep/blob/HEAD/Cargo.toml).
  Apply warms the code and text models; a failed warmup warns without failing the apply.
  Without this profile, apply skips the sgrep build and model downloads.
- Always: Pyrefly ([pyrefly-org/pyrefly](https://github.com/pyrefly-org/pyrefly/releases/latest)), the static musl build for x86_64 or arm64, verified against the release's `<asset>.sha256` file.
- Always: [Blaze](https://github.com/indexable-inc/blaze/releases), pinned by `crewship_blaze_version` (and packaged in `nix/pkgs/blaze.nix` as prebuilt `0.20261105.4` with its pinned `nightly-2026-10-27` Rust toolchain and standard-library source archive for Nix-managed `x86_64` hosts until upstream ships a newer `x86_64-unknown-linux-gnu` release under `indexable-inc/blaze#3407`).
  Apply checks the Linux archive against its published `.sha256` file.
  If the release has no archive for the host, apply warns and skips Blaze.
- Always: node, the newest stable release (pre-releases are skipped) in the [nodejs.org index](https://nodejs.org/dist/index.json) (not the LTS line), verified against that release's `SHASUMS256.txt`. node and its npm stay for `npx crewship`, which needs npm, and for the chrome-devtools-axi bridge, which runs under node; no tool of the host is installed with npm.
- Always: Neovim ([neovim/neovim](https://github.com/neovim/neovim/releases/latest)), verified against the GitHub release-asset digest.
  The installer keeps the complete `nvim-linux-<arch>` tree and links `~/.local/bin/nvim` to its executable.
- The installer always installs the Linux CLI and server from [Superlogical's stable release](https://blob.superlogical.com/api/releases/rex/stable) and verifies the archive against its published SHA-256.
- `agents` profile, native: gh ([cli/cli](https://github.com/cli/cli/releases/latest)), treehouse ([kunchenguid/treehouse](https://github.com/kunchenguid/treehouse/releases/latest)), verified against the GitHub release-asset digest.
- `agents` profile, native: gws, the Google Workspace CLI ([googleworkspace/cli](https://github.com/googleworkspace/cli/releases/latest), the static musl build), verified against the `<asset>.sha256` file the release publishes. Signing in Google accounts is manual: see [Google Workspace CLI](google-workspace.md).
- `agents` profile, native: rtk ([rtk-ai/rtk](https://github.com/rtk-ai/rtk/releases/latest), the plain edition: the musl build for x86_64, the gnu build for arm64), verified against the line for its asset in the `checksums.txt` the release publishes. Apply then runs `rtk init -g --hook-only --auto-patch` and `rtk init -g --agent omp`, which add the command-rewrite hook to `~/.claude/settings.json` and the extension `~/.omp/agent/extensions/rtk.ts`. Each command reports no change when its hook is already present. `rtk gain` shows the tokens saved.
- `agents` profile, no-mistakes ([kunchenguid/no-mistakes](https://github.com/kunchenguid/no-mistakes/releases)): the one tool that tracks the prerelease channel. Each apply resolves the newest non-draft release, betas included (not only the latest stable one), and verifies it against the GitHub release-asset digest.
- `agents` profile, bun: omp (`@oh-my-pi/pi-coding-agent`), chrome-devtools-axi, gh-axi, lavish-axi, quota-axi, tasks-axi, forgejo-axi (the no-mistakes Forgejo provider; see [no-mistakes](forgejo.md#no-mistakes)), [backpass](https://github.com/kunchenguid/backpass) (proposes evidence-backed edits to AGENTS.md and CLAUDE.md from real sessions; runs through acpx and lavish-axi), [api-anything](https://github.com/goodnight000/api-anything) (site operations over plain HTTP; see [api-anything](fleet-guards.md#api-anything)), acpx (runs `omp acp`; see [no-mistakes pipeline agent](omp.md#no-mistakes-pipeline-agent)), and chrome-devtools-mcp (the MCP build chrome-devtools-axi launches through `CHROME_DEVTOOLS_AXI_MCP_PATH`, which points at `~/.local/bin/chrome-devtools-mcp`, the command the installer links from the package `bin` field and re-points at each release, so a new release never changes the Rex server or the `.profile` block and never restarts `herdr.service`). The fleet requires at least quota-axi 0.1.54 and tasks-axi 0.2.6. Shells and user units have `~/.bun/bin` on `PATH`, after `~/.local/bin`, for tools you add yourself with `bun add -g`.
  See [Diagrams](#diagrams) for the Ondine entry.
- `agents` profile, no-mistakes pi adapter check: every apply downloads four pi adapter source files of the no-mistakes release it installs from `raw.githubusercontent.com` (each fetch gives up after 30 seconds) and compares them with the sha256 pins in `blueprint/config/omp-as-pi/check-adapter.sh`. A source that differs from its pin, or is gone from the tag (HTTP 404), switches the gate agent to `acp:omp`; a network error, a timeout or any other HTTP status leaves the agent setting as it is and prints a warning; neither fails the apply (see [no-mistakes pipeline agent](omp.md#no-mistakes-pipeline-agent)).
- Retired: codex and pnpm are no longer installed (bun is the single package manager and runner; omp is the pi agent). An apply on a host that still has them removes the `codex`, `pnpm` and `pnpx` links in `~/.local/bin` that point into the old `~/.local/share/crewship/npm` prefix and changes `defaultAgent` in `~/.acpx/config.json` from `codex` to `omp` when it is still `codex`. The old prefix stays on disk, like every superseded install, so shells and AXI bridges started before the upgrade keep their files; delete it by hand when nothing uses it. Commands of the same name installed any other way are left alone.
- `agents` profile, omp plugins: ponytail ([DietrichGebert/ponytail](https://github.com/DietrichGebert/ponytail)), i-have-adhd ([ayghri/i-have-adhd](https://github.com/ayghri/i-have-adhd)) and caveman ([JuliusBrussee/caveman](https://github.com/JuliusBrussee/caveman)) from their GitHub marketplaces.
  Apply fetches each new marketplace once, refreshes existing marketplaces, and installs missing plugins.
  For the default version-2 plugin registry, apply reads installed IDs directly from `~/.omp/plugins/installed_plugins.json`.
  It uses `omp plugin list --json` for custom paths, profiles, supported dotenv files, and missing, unreadable, or unsupported registries.
  The dotenv check covers the target home's `.env`, `.env.local`, mode-specific files, `.omp/.env`, and `.omp/agent/.env`.
  If no marketplace plugins were installed before apply, it skips `omp plugin upgrade`.
  Otherwise, it runs that command after installation.
  These plugins have no publisher checksums and track each author's default branch.
  They load as agent instructions and hooks.
- `chat` profile: concord ([chojs23/concord](https://github.com/chojs23/concord/releases/latest), `concord-<arch>-unknown-linux-gnu.tar.xz`) and slk ([gammons/slk](https://github.com/gammons/slk/releases/latest), `slk_<version>_linux_<arch>.tar.gz`), verified against the GitHub release-asset digest. See [Chat clients](chat.md).
- `sgrep`, `development`, `fleet_browsers` or `fleet_guards` profile: sccache ([mozilla/sccache](https://github.com/mozilla/sccache/releases/latest), the static musl build), verified against the `<asset>.sha256` file the release publishes.
- `sgrep`, `development`, `fleet_browsers` or `fleet_guards` profile: rustup-init, the version in rustup's [stable release](https://static.rust-lang.org/rustup/release-stable.toml), verified against the published `.sha256`.
  It installs the Rust `stable` toolchain with rustfmt and clippy.
  Each selected apply updates the toolchain to the newest stable release.
- `jj` profile: jj ([jj-vcs/jj](https://github.com/jj-vcs/jj/releases/latest), the static musl build), verified against the GitHub release-asset digest. See [Jujutsu](jj.md).
- `runner_up` block: runner-up ([kunchenguid/runner-up](https://github.com/kunchenguid/runner-up/releases/latest), `runner-up-v<version>-linux-<arch>.tar.gz`), verified against the GitHub release-asset digest. Its job image is the CI pool's. See [runner-up](runner-up.md).
- `signal` block: signal-cli ([AsamK/signal-cli](https://github.com/AsamK/signal-cli/releases/latest), `signal-cli-<version>-Linux-native.tar.gz`, Linux x86_64 only), verified against the GitHub release-asset digest. See [Signal bridge](../apps/signal/README.md).
- `gateway` profile: cloudflared ([cloudflare/cloudflared](https://github.com/cloudflare/cloudflared/releases/latest), `cloudflared-linux-<arch>`), verified against the GitHub release-asset digest. See [Web pages from anywhere](gateway.md).

The GitHub API allows 60 unauthenticated requests per hour per IP.
Shared IPs, such as CI runners, can reach this limit.
When the API answers HTTP 403 or 429, the lookup prints a message and reads the same release from github.com's public pages instead.
Those pages have no request budget: the `releases/latest` redirect gives the tag (the release Atom feed, for no-mistakes), and the release's asset list shows each asset's SHA-256 digest.
If the prerelease API list is empty or contains only drafts, the lookup also uses the Atom feed and public asset pages.
Only the tools a run installs are resolved, so an unused source cannot fail the run.
The lookups use `GITHUB_TOKEN` from the environment that runs `./ship.sh launch` or `./onboard.sh`, if set.
The token goes to the GitHub API only.
Container builds take the token as the optional BuildKit secret `github_token` (`docker build --secret id=github_token,env=GITHUB_TOKEN ...`).
The token never enters the image.

## vphone-linux

`vphone` profile.
[vphone-linux](https://github.com/YahiaAngelo/vphone-linux) runs a virtual iPhone on Linux with QEMU, so agents test iOS apps on the host and need no Mac or iOS Simulator.
Apply clones the latest release tag into `~/.local/share/crewship/vphone-linux` and moves a clean checkout to each newer tag, with its submodules.
A checkout with local changes, such as your build, stays on its tag, and apply prints a warning.
The releases publish no assets and no checksums, so git checks the tag's objects.
Apply builds nothing and starts no VM.
It needs an x86_64 host with a Vulkan GPU, 16 GB RAM, about 100 GB of disk and sudo.
Run `./setup/setup.sh`, then `./setup/create-vm.sh`, in the checkout.
See the [upstream setup](https://github.com/YahiaAngelo/vphone-linux/blob/main/docs/SETUP.md) for the steps.

## Neovim and LazyVim

Every host gets Neovim.
Apply copies the vendored [LazyVim starter](https://github.com/LazyVim/starter) from `blueprint/config/nvim/` when `~/.config/nvim` is missing or an empty real directory.
Apply leaves nonempty directories, files, and symlinks unchanged, including dangling symlinks.
Apply also leaves directories unchanged when it cannot complete the directory scan.
It never merges files or installs plugins during apply.

Run `nvim` to start the editor.
The first start needs network access: the starter downloads lazy.nvim, LazyVim, and their plugins.
Plugin downloads use the upstream Git repositories, not the Crewship checksum installer.
LazyVim manages later plugin updates.
The added `lua/plugins/pyrefly.lua` uses the Pyrefly executable from PATH with `mason = false`, so Mason does not install another copy.
See the Pyrefly entry under [Latest releases](#latest-releases) for its installation.
Use a Python project with `pyrefly.toml` to select its project root.

The runtime starter files and Apache-2.0 license come from commit `803bc181d7c0d6d5eeba9274d9be49b287294d99`.
The unused example plugin and upstream development files are not included.
The Pyrefly configuration is the only added runtime file.

## Agent skills

`blueprint/ansible/tasks/agents.yml`, `agents` profile.

- kun ([kunchenguid/kun](https://github.com/kunchenguid/kun)): apply resolves the default-branch commit with `git ls-remote` and installs that commit with `npx --yes skills add kunchenguid/kun#<sha> -g -a codex -a claude-code --json -y`.
  The repository publishes no releases and no checksums, so the commit SHA is the pin.
  Apply writes it to `~/.agents/skills/kun/.crewship-sha`, and a matching marker skips the install.
  `--json` makes the CLI exit non-zero when any agent install fails, so a failed install never writes the marker.
  The task sets `DISABLE_TELEMETRY=1` and `DO_NOT_TRACK=1`, so the skills CLI sends no telemetry.
  See [Global instructions](omp.md#global-instructions) for the line that points agents at it.

## Ubuntu packages

`blueprint/ansible/group_vars/all/packages.yml`, `blueprint/ansible/tasks/packages.yml`. Distribution versions, not pinned.

- Base: ca-certificates, curl, git, gcc, libc6-dev, gnupg, jq, tar, unzip, xz-utils, zstd, procps, acl, python3, python3-venv, openssl, rsync, ripgrep, libgtk-3-0t64 (the sentrux binary links GTK 3 even for its CLI), mosh (`mosh-server` for `mosh <host>`), zoxide (`z` and `zi` in interactive Bash only; agent and omp shells do not load it).
  gcc and libc6-dev let LazyVim compile Treesitter parsers even when the `development` profile is disabled.
- Headless browser libraries, every apply, without recommends: libxcomposite1, libxdamage1, libxfixes3, libxrandr2, libasound2t64, libatk1.0-0t64, libatk-bridge2.0-0t64, libatspi2.0-0t64, libgbm1, libnss3, libnspr4, libxkbcommon0, fonts-dejavu-core. The chrome-headless-shell that omp's browser tool and puppeteer download needs the libraries to start and a font to draw text.
- `chat`, without recommends: libegl1, libpipewire-0.3-0t64, libva2, libva-drm2 (the Concord binary links them).
- `development`: build-essential, pkg-config, libssl-dev, python3-dev, cmake.
- `docker`: docker.io, docker-compose-v2 (Ubuntu's packages, never Docker CE).
- `desktop`: xfce4, xfce4-terminal, dbus-x11, xauth, x11-xserver-utils, fonts-dejavu-core, tigervnc-standalone-server, tigervnc-common, tigervnc-tools, novnc, websockify, iproute2.
- `tailscale`: `tailscale` from pkgs.tailscale.com, stable track. `crewship_tailscale_version` pins it; empty by default.
- Google Chrome: `google-chrome-stable` from dl.google.com (`blueprint/ansible/tasks/browser.yml`). Installed when `crewship_chrome_install` is `true`, or `auto` (the default) with the `desktop` profile. `crewship_chrome_version` pins it; empty by default.

## Optional fleet browsers

- `fleet_browsers` or `fleet_guards` profile: Obscura, the latest [h4ckf0r0day/obscura release](https://github.com/h4ckf0r0day/obscura/releases/latest) for the host's platform, verified against the GitHub release-asset digest (`blueprint/ansible/tasks/fleet-browsers.yml`). Each release extracts into its own `~/oss-fleet/browsers/obscura-<version>/`. The `voxl` tier's [tembo/voxl](https://github.com/tembo/voxl) release, which publishes only a source crate: the crate is verified against the GitHub release-asset digest, then built with `cargo build --release --locked` by the Rust toolchain that the installer adds for this profile, into its own `~/oss-fleet/browsers/voxl-<version>/`. The `voxl` tier's Ubuntu packages: xvfb, xfwm4, and the build needs clang, pkg-config, libx264-dev, libyuv-dev, libopus-dev, libpulse-dev, libxcb1-dev, esbuild.

## Optional project databases

The database profile uses the official database image of each project and the Docker Compose plugin.
See [Project databases](project-databases.md) for setup, backups and removal.

## Koncreet

See the [`koncreet` profile](configuration.md#profiles) for selection and existing-host defaults; installation also requires `start_services: true`.

- [Koncreet](https://github.com/jimididit/koncreet), the latest release's `koncreet.tar.gz`, verified against the GitHub release-asset digest (`blueprint/ansible/tasks/koncreet.yml`). It installs as root into `/usr/local/lib/crewship/koncreet/<version>-<patch hash>/` with `/usr/local/bin/koncreet` linked to it, and `blueprint/patches/koncreet/ubuntu-26.04.patch` is layered on top. It is optional: when its lookup, checksum, or download fails, apply warns and skips it. Apply never runs it; [Host hardening](security.md#host-hardening) has the manual run.

## Forgejo

`profiles.forgejo` (opt-in, [Self-hosted Forgejo](forgejo.md)).

- [Forgejo](https://codeberg.org/forgejo/forgejo/releases), the newest non-draft, non-prerelease release on Codeberg, `forgejo-<version>-linux-<arch>`. The binary is verified against the `.sha256` file that the release publishes, and its `.asc` signature must come from the Forgejo release key (`crewship_forgejo_key_fingerprint`), fetched from keys.openpgp.org (`blueprint/ansible/tasks/forgejo.yml`). Each release installs into `~/.local/share/crewship/forgejo/<version>/`.

## Chrome autopruner

`agents` profile with `browser_prune.enabled`.

- psutil, the latest PyPI release, installed into a private venv with `uv pip install --require-hashes` against the SHA-256 digests PyPI publishes for that release (`blueprint/ansible/tasks/browser_prune.yml`).

## iMessage bridge

`crewship.imessage` set ([iMessage bridge](imessage.md)).

- spectrum-ts, the npm registry's latest release, installed with `bun add --exact` into `~/.local/share/crewship/imessage` (`blueprint/ansible/tasks/imessage.yml`). bun is a core tool.
- The stuck-watch mate bump and every desk task to a mate need an `fm-send.sh` that accepts `--fire-and-forget <id>`; without it every mate bump and mate task fails.

## Crew board

`crewship.board` set ([Crew board](board.md)).

- crewboard, built from `apps/crewboard/` in this repository with `cargo build --release --locked` by the Rust toolchain of the `development` profile (`blueprint/ansible/tasks/board.yml`). Its crates are the versions in `apps/crewboard/Cargo.lock`, verified by cargo against the checksums in that file.

## Firstmate

`firstmate` profile.

- `git clone` of `crewship.firstmate.url` (upstream `https://github.com/kunchenguid/firstmate.git` by default), tracking `origin/main`, never pinned. Every apply fetches `origin/main` and puts `main` at that revision plus the patch layer below; when the layer no longer applies to it, apply puts `main` at the verified revision instead (`blueprint/ansible/tasks/firstmate.yml`).

### Firstmate patch layer

`blueprint/patches/firstmate/` holds fixes that upstream Firstmate does not have yet. Apply builds one local commit per patch on top of `origin/main` (or the verified revision, when the layer no longer applies to it), in file-name order. Each commit takes its author, date, and message from the patch file, plus a `Crewship-Patch: <file name>` trailer, so an unchanged host gets the same commits again and the apply changes nothing.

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
| `0016-inbox-doorbell-composer.patch`            | The ring reads the composer again after a delivery attempt and submits a stuck copy of its constant doorbell line once; the watcher runs the same check when no message is pending. A text a person typed is never submitted and never cleared.                                                                                                                                                                                                                                                                                                                             |
| `0017-relaunch-keeps-meta.patch`                | A failed or refused relaunch of a task keeps its prior `state/<id>.meta`: a respawn that fails after it replaced the record puts the old record back, and the `fm-control.sh relaunch` rollback restores its saved copy when none is left. A spawn refused by its spawn lock prints one error line that names the task, the lock holder, and the age of the lock.                                                                                                                                                                                                           |
| `0018-failed-relaunch-relaunchable.patch`       | A second mate whose last relaunch attempt failed stays relaunchable: a missing Herdr pane is read as closed on purpose only when no failed attempt is behind it, and a successful relaunch removes a stale `.secondmate-closed-<id>` marker.                                                                                                                                                                                                                                                                                                                                |
| `0019-status-stamp-malformed.patch`             | `status_stamp_line` puts the current time in a status line whose time tag holds no digits, such as an unfilled `[at=%s]`. Before, it kept the line, so the status file held a line with no time. A tag with digits stays, and the key, correlation tag, and note stay as written.                                                                                                                                                                                                                                                                                           |
| `0020-pending-reply-tokenless-answer.patch`     | While a delivered marked request waits, each new line in the parent status file of the mate that holds no `corr=` token gets one `note` line in that file. It names the task, the pending-reply id, the token, and the first 160 characters of the line. The note never resolves the request and blocks nothing.                                                                                                                                                                                                                                                            |
| `0021-pending-reply-unknown-delivery.patch`     | A record escalated with no delivery proof can now end. Once the request is 30 minutes old and the endpoint of the mate answers a backend probe, the recovery send runs once with the same body; a confirmed send proves delivery. After 6 hours with no delivery marker the record closes with one `resolved [key=pending-reply-<id>]` line whose `via=` names the cause, `delivery-unknown-expired`.                                                                                                                                                                       |
| `0022-session-start-memory-budget.patch`        | The CONTEXT section of `fm-session-start.sh`, on startup and on `--reemit`, counts `data/captain.md`, `data/captain-shared.md`, and `data/learnings.md` against `config/startup-memory-budget` (estimate: bytes / 3, rounded up). The first file that does not fit prints its leading whole lines up to the budget, then one `TRUNCATED` line that names the file to read in full; later files then print only that line. An unreadable setting prints every file in full and says so.                                                                                      |

Carried patches never change a test file Firstmate owns unless the change itself
requires it; new tests ship as new files:

| Patch  | Test files it adds (new)                                                                 | Firstmate-owned test files it changes           |
| ------ | ---------------------------------------------------------------------------------------- | ----------------------------------------------- |
| `0001` | `tests/fm-inbox-surface.test.sh`                                                         | —                                               |
| `0002` | `tests/fm-watch-queue-wait.test.sh`                                                      | —                                               |
| `0003` | —                                                                                        | —                                               |
| `0004` | `tests/fm-board-bridge.test.sh`                                                          | —                                               |
| `0005` | `tests/fm-herdr-closed-pane.test.sh`                                                     | —                                               |
| `0006` | `tests/fm-decision-queue.test.sh`                                                        | —                                               |
| `0007` | `tests/fm-pr-poll-webhook.test.sh`                                                       | `tests/fm-pr-check-security.test.sh`            |
| `0008` | —                                                                                        | —                                               |
| `0009` | `tests/fm-decision-queue-parent.test.sh`, `tests/test_firstmate_decision_close_patch.py` | —                                               |
| `0010` | `tests/fm-pr-approval.test.sh`                                                           | —                                               |
| `0011` | `tests/test_firstmate_wake_steer_patch.py`                                               | —                                               |
| `0012` | `tests/fm-watch-signal-new-lines.test.sh`                                                | —                                               |
| `0013` | `tests/test_firstmate_restart_allowlist_patch.py`                                        | —                                               |
| `0014` | `tests/test_firstmate_mate_model_check_patch.py`                                         | —                                               |
| `0015` | `tests/test_firstmate_control_relaunch_patch.py`                                         | —                                               |
| `0016` | `tests/test_firstmate_doorbell_composer_patch.py`                                        | —                                               |
| `0017` | `tests/test_firstmate_relaunch_meta_patch.py`                                            | —                                               |
| `0018` | `tests/test_firstmate_failed_relaunch_patch.py`                                          | —                                               |
| `0019` | `tests/test_firstmate_status_stamp_patch.py`                                             | —                                               |
| `0020` | `tests/test_firstmate_pending_reply_tokenless_patch.py`                                  | —                                               |
| `0021` | `tests/test_firstmate_pending_reply_unknown_delivery_patch.py`                           | —                                               |
| `0022` | —                                                                                        | `tests/fm-session-start.test.sh` (one new test) |

Patch 0008 changes only `bin/fm-spawn.sh`, so its coverage lives in this
repository: `tests/test_firstmate_patches.py` drives it through
`tests/fm-spawn-quota-check.test.sh` against a clone of upstream.

The layer is verified against one upstream revision per release; its full sha
is in `blueprint/patches/firstmate/verified-revision`. A scheduled workflow
(`.github/workflows/firstmate-patch-drift.yml`) checks daily that the layer
still fits live `origin/main` and files a bug issue when it stops.

How apply handles each case:

- Upstream moved: apply builds the layer again on the new `origin/main`. It applies each patch three-way, so upstream edits near a patch do not break it.
- Upstream already has a patch's change: apply prints `skipped, upstream already has it: <file>` and makes no commit for it.
- A patch no longer applies: the play checks the layer on the live target first. When it refuses, it warns and installs the verified revision in `verified-revision` instead; with no verified revision or when it is not in the clone, the play still stops.
- Local commits: every commit on `main` that is not upstream must carry the `Crewship-Patch` trailer. Apply replaces all of them with the rebuilt layer, so an edited, added, or dropped patch needs no manual step. Apply refuses any commit without the trailer, and a dirty tree or another branch, and never resets, stashes, or cleans. A fork home keeps its own commits and layers on its own HEAD with `--local`; see [Fork homes](../blueprint/patches/firstmate/README.md#fork-homes).

Verification requires `main` to be exactly the revision this run installed (`origin/main`, or the verified revision after a fallback) plus the patch layer.

To update a patch, edit its file in a pull request. To drop a patch, delete its file, once upstream has it or when it is no longer needed. On the next apply, each host rebuilds the layer from the files.

## Container images

`Dockerfile`, `compose.yml`

- Worker base `ubuntu:latest` (the newest Ubuntu LTS), pulled from `mirror.gcr.io/library/ubuntu:latest`, Google's Docker Hub mirror with no anonymous pull limit, plus apt: bash, build-essential, ca-certificates, curl, git, iproute2, jq, less, libssl-dev, openssh-client, pkg-config, procps, python3, python3-apt, python3-venv, sudo, tar, unzip, xz-utils, zstd.
- The worker image is provisioned in a `builder` stage and copied into one layer. It omits files no worker process reads, so it differs from a host: no apt indexes, package-manager caches, rustup docs or node C headers; no source maps, and no TypeScript declarations outside omp's own packages, in the npm tool prefixes; in omp, no `onnxruntime-web`, no AVX2 build of `pi-natives` (omp loads the baseline build), and only the CPU `onnxruntime-node` binaries for the image's platform; and no Mesa GPU driver or its LLVM (`libgallium`, `libLLVM`), which libgbm loads only to open a GPU device. `sudo apt-get install --reinstall mesa-libgallium libllvm21` restores them. The rustup toolchain and the npm tools' native addons are stripped of symbol tables; the release binaries the installer verifies keep their published bytes.
- Optional compose backing services, never installed by apply: `postgres:18-bookworm`, `redis:8-alpine`, from the same mirror, digest-pinned because a floating Postgres tag would move a data volume across major versions it cannot read.
  The official runner base image comes from GitHub and is not checksum-verified here.
- macOS runner (`blueprint/maintenance/mac-runner.sh`, run by hand on a Mac): the latest official `actions-runner-osx-arm64` release of [actions/runner](https://github.com/actions/runner), checked against the SHA-256 digest that GitHub lists for the release asset; see [macOS runner](runner-up.md#macos-runner).
- Project databases (`profiles.project_databases` only): the image each project's compose file names (Postgres, MySQL, MariaDB or Redis), pulled once when the container is first created. No other image is pulled.
  A new major version needs a manual database upgrade; see [Project databases](project-databases.md#data-and-upgrades).

## Assumed on the host

The recipe never installs these. The base requirements (Ubuntu, sudo, Python, `git`, `gh`) are in the [Working on Crewship itself](../CONTRIBUTING.md#working-on-crewship-itself). Notes on those:

- `onboard.sh` refuses to run without Python 3.12+.
- The recipe installs the latest gh later, under `agents`; the Quick start needs an authenticated `gh` before that.

Also needed, depending on profile:

- Membership in the `docker` group for the account that runs fleet guards. Opt in with `crewship_docker_group_users`.
- `psmisc` (`fuser`) for `fleet-browser seed`.
- `iproute2` (`ss`) for the CLIENTS column of `fleet-browser status`. Without `ss`, every tier reports 0 clients and gc can stop a tier in use. Only the `desktop` profile installs `iproute2`, so a `fleet_browsers` or `fleet_guards` host without `desktop` needs it in the base image.
- A VNC password created by the operator, for the `desktop` profile.
