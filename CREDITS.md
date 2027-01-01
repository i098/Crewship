# Built with

Crewship installs or builds on these third-party projects. Each license comes from the project's own repository or package metadata. The full install list is in [Dependencies](docs/dependencies.md).

- [Rex](https://www.superlogical.com/rex) (`rex`) provides the default terminal sessions for new Firstmate checkouts.
- [Firstmate](https://github.com/kunchenguid/firstmate): the orchestrator of the agent fleet, patched by Crewship. Watch: [how Firstmate's author uses it](https://www.youtube.com/watch?v=MSbacZ99E14). License: MIT.
- [omp](https://github.com/can1357/oh-my-pi) (`omp`): the coding agent. License: MIT.
- [ponytail](https://github.com/DietrichGebert/ponytail) (`ponytail`): omp marketplace plugin, least-code rules for agents. License: MIT.
- [i-have-adhd](https://github.com/ayghri/i-have-adhd) (`i-have-adhd`): omp marketplace plugin, short answer-first output. License: MIT.
- [caveman](https://github.com/JuliusBrussee/caveman) (`caveman`): omp marketplace plugin, compressed agent output. License: Apache-2.0.
- [appllama-skills](https://github.com/Appllama/appllama-skills) (`appllama-usage`, `appllama-app-design-skill`): public skills for mobile app research and design, by Antmind Ventures Private Limited, vendored unchanged at commit [`dd5caae`](https://github.com/Appllama/appllama-skills/commit/dd5caaec3d5d50ad7fc0324da238119c6b7c3707). License: MIT.
- [code-clarity](https://github.com/Lakr233/code-clarity) (`code-clarity`): public skill for readable code, by Lakr233, vendored unchanged at commit [`a0d5802`](https://github.com/Lakr233/code-clarity/commit/a0d58020022bc2537de2b8b6673f71620fec3c45). License: MIT.
- [Floorplan](https://github.com/haydenschmitty/floorplan): third-party Claude Code plugin, referenced by the public skill; nothing is vendored. License: MIT.
- [github-markdown-css](https://github.com/sindresorhus/github-markdown-css) (`github-markdown-css`): the Primer Markdown CSS of the `pr-preview` public skill, by Sindre Sorhus, vendored unchanged at version 5.9.0 (`github-markdown-dark.css` and its license). License: MIT.
- [no-mistakes](https://github.com/kunchenguid/no-mistakes) (`no-mistakes`): the review, test, and CI pipeline for agent pull requests. License: MIT.
- [treehouse](https://github.com/kunchenguid/treehouse) (`treehouse`): the pool of git worktrees for agent lanes. License: MIT.
- [acpx](https://github.com/openclaw/acpx) (`acpx`): the Agent Client Protocol client that runs the fallback gate agent. License: MIT.
- [gh-axi](https://github.com/kunchenguid/gh-axi) (`gh-axi`): GitHub access for agents. License: MIT.
- [untangle-codebase](https://github.com/caldoai/skills) (`untangle-codebase`): public skill for whole-codebase refactoring, by Maze, vendored unchanged at commit [`f3cf477`](https://github.com/caldoai/skills/commit/f3cf47774975a7d9fca45730babf4ff7ad765ada). License: MIT.
- [prune-tests](https://github.com/caldoai/skills) (`prune-tests`): public skill that removes tests guarding no behavior, by Maze, vendored unchanged at commit [`026b1b3`](https://github.com/caldoai/skills/commit/026b1b3380c9ff71b4ffceded24bdcdd0eabf8f2). License: MIT.
- [stack-diagram](https://github.com/caru-ini/stack-diagram) (`stack-diagram`): public skill for architecture diagrams with official logos, by caru-ini, vendored unchanged at commit [`1ed53e3`](https://github.com/caru-ini/stack-diagram/commit/1ed53e3e9525364ae5d82e0430f2bb3f7ef4c838) with its Geist and JetBrains Mono fonts (SIL OFL 1.1). License: MIT.
- [chrome-devtools-axi](https://github.com/kunchenguid/chrome-devtools-axi) (`chrome-devtools-axi`): browser control for agents. License: MIT.
- [chrome-devtools-mcp](https://github.com/ChromeDevTools/chrome-devtools-mcp) (`chrome-devtools-mcp`): the DevTools server behind chrome-devtools-axi. License: Apache-2.0.
- [lavish-axi](https://github.com/kunchenguid/lavish-axi) (`lavish-axi`): HTML plans, tables, and diagrams from agents. License: MIT.
- [Ondine](https://github.com/wevm/ondine) (`ondine`): the default diagram compiler for agents and documentation. License: MIT.
- [quota-axi](https://github.com/kunchenguid/quota-axi) (`quota-axi`): agent provider quota windows. License: MIT.
- [backpass](https://github.com/kunchenguid/backpass) (`backpass`): evidence-backed edits to AGENTS.md and CLAUDE.md from agent sessions. License: MIT.
- [compact-adviser](https://github.com/kunchenguid/compact-adviser) (`compact-adviser`): judges when an omp session is at a safe checkpoint to compact. License: MIT.
- [api-anything](https://github.com/goodnight000/api-anything) (`api-anything`): site operations learned once and called over plain HTTP. License: MIT.
- [tasks-axi](https://github.com/kunchenguid/tasks-axi) (`tasks-axi`): the task backlog of Firstmate. License: MIT.
- [GitHub CLI](https://github.com/cli/cli) (`gh`): GitHub access. License: MIT.
- [Google Workspace CLI](https://github.com/googleworkspace/cli) (`gws`): Google Workspace access for agents. License: Apache-2.0.
- [Sentrux](https://github.com/sentrux/sentrux) (`sentrux`, `sentrux-grammars`): the structural quality gate. License: MIT.
- [Fallow](https://github.com/fallow-rs/fallow) (`fallow`): JavaScript and TypeScript changed-code checks. License: MIT.
- [tla-ts](https://github.com/aidenybai/tla-ts) (`tla-ts`, exposing `tla` and `tla-ts`): TypeScript TLA+ model checker. License: MIT.
- [Ratchet](https://github.com/itsthecsguy/ratchet) (`ratchet`): deterministic rule enforcement and skill linting. License: MIT.
- [rtk](https://github.com/rtk-ai/rtk) (`rtk`): Filters command output to save agent tokens. License: Apache-2.0 and BUSL-1.1.
- [Pyrefly](https://github.com/pyrefly-org/pyrefly) (`pyrefly`): Python type checks and language server. License: MIT.
- [Concord](https://github.com/chojs23/concord) (`concord`): the Discord terminal client. License: GPL-3.0-only.
- [slk](https://github.com/gammons/slk) (`slk`): the Slack terminal client. License: MIT.
- [runner-up](https://github.com/kunchenguid/runner-up) (`runner-up`): the coordinator of just-in-time GitHub Actions jobs, one container per job, with the `runner_up` block. License: MIT.
- [Jujutsu](https://github.com/jj-vcs/jj) (`jj`): a Git-compatible version control system for agents, with the `jj` profile. License: Apache-2.0.
- [sccache](https://github.com/mozilla/sccache) (`sccache`): the shared Rust compile cache of CI jobs and worktrees. License: Apache-2.0.
- [Blaze](https://github.com/indexable-inc/blaze) (`blaze`): Rust builds. License: MIT OR Apache-2.0.
- [Obscura](https://github.com/h4ckf0r0day/obscura) (`obscura`): the headless browser of the fleet browser ladder. License: Apache-2.0.
- [voxl](https://github.com/tembo/voxl) (`voxl`): the browser stream of the fleet browser ladder's human tier, built by apply. License: MIT; the built binary links x264 (GPL-2.0).
- [Koncreet](https://github.com/jimididit/koncreet) (`koncreet`): host hardening, patched by Crewship. License: MIT.
- [signal-cli](https://github.com/AsamK/signal-cli) (`signal-cli`): the Signal client of the opt-in `signal` block, run as a linked device. License: GPL-3.0.
- [Bun](https://github.com/oven-sh/bun) (`bun`): the JavaScript runtime and package manager. License: MIT.
- [Node.js](https://github.com/nodejs/node) (`node`): the runtime of `npx crewship` and the chrome-devtools-axi bridge. License: MIT.
- [uv](https://github.com/astral-sh/uv) (`uv`): the Python bootstrap and environments. License: MIT OR Apache-2.0.
- [tuios](https://github.com/Gaurav-Gosain/tuios) (`tuios`): the terminal window manager that gathers the machine TUIs in one session. License: MIT.
- [btop](https://github.com/aristocratos/btop) (`btop`): the resource monitor pane. License: Apache-2.0.
- [Neovim](https://github.com/neovim/neovim) (`nvim`): the terminal editor installed on every host. License: Apache-2.0.
- [LazyVim starter](https://github.com/LazyVim/starter): the vendored Neovim configuration in `blueprint/config/nvim/`, with an added Pyrefly configuration. License: Apache-2.0.
- [rustup](https://github.com/rust-lang/rustup) (`rustup-init`): the [Rust toolchain](docs/dependencies.md#latest-releases). License: MIT OR Apache-2.0.
- [Nix](https://github.com/NixOS/nix) and [Nixpkgs](https://github.com/NixOS/nixpkgs): build every host config and the tools it installs. License: LGPL-2.1-or-later (Nix), MIT (Nixpkgs).
- [system-manager](https://github.com/numtide/system-manager): applies the system config on a non-NixOS host. License: MIT.
- [Home Manager](https://github.com/nix-community/home-manager): applies the account's home config. License: MIT.
- [jsonschema](https://github.com/python-jsonschema/jsonschema): validates the host config. License: MIT.
- [PyYAML](https://github.com/yaml/pyyaml): reads the host config. License: MIT.
- [pytest](https://github.com/pytest-dev/pytest): the test suite. License: MIT.
- [Ruff](https://github.com/astral-sh/ruff): lint and format. License: MIT.
- [psutil](https://github.com/giampaolo/psutil) (`psutil`): process data for the Chrome autopruner. License: BSD-3-Clause.
- [spectrum-ts](https://github.com/photon-hq/spectrum-ts) (`spectrum-ts`): the iMessage bridge SDK. License: MIT.
- [UniiChat: one chat that never ends](https://gist.github.com/VictorTaelin/91837951a5ce5b38f341ec1ba1df6449) by Victor Taelin: the design of the long-running memory of the iMessage front desk and of every omp session (`apps/imessage/memory.ts`, `blueprint/config/omp-unii-memory.ts`). License: none stated on the gist.
- [Docker Engine](https://github.com/moby/moby): containers for the worker and the CI pool. License: Apache-2.0.
- [Docker Compose](https://github.com/docker/compose): the worker and backing services. License: Apache-2.0.
- [GitHub Actions Runner](https://github.com/actions/runner): the image of the self-hosted CI pool. License: MIT.
- [cloudflared](https://github.com/cloudflare/cloudflared): `cloudflared`, the Quick Tunnel to the password gateway. License: Apache-2.0.
- [Forgejo](https://codeberg.org/forgejo/forgejo) (`forgejo`): the optional self-hosted git forge. License: GPL-3.0-or-later.
- [forgejo-axi](https://github.com/escidmore/forgejo-axi) (`forgejo-axi`): Forgejo pull requests and CI for no-mistakes. License: MIT.
- [Tailscale](https://github.com/tailscale/tailscale): the optional private network to the host. License: BSD-3-Clause.
- [Google Chrome](https://www.google.com/chrome/): the headed browser of the desktop and the browser ladder. License: proprietary.
- [mosh](https://github.com/mobile-shell/mosh): the roaming shell for Herdr. License: GPL-3.0-or-later.
- [Xfce](https://www.xfce.org/): the remote desktop. License: GPL-2.0-or-later.
- [TigerVNC](https://github.com/TigerVNC/tigervnc): the VNC server of the desktop. License: GPL-2.0-or-later.
- [noVNC](https://github.com/novnc/noVNC): the VNC client in the browser. License: MPL-2.0.
- [websockify](https://github.com/novnc/websockify): the WebSocket bridge for noVNC. License: LGPL-3.0-only.
- [ripgrep](https://github.com/BurntSushi/ripgrep): code search. License: Unlicense OR MIT.
- [PostgreSQL](https://www.postgresql.org/): an optional compose backing service. License: PostgreSQL.
- [Redis](https://github.com/redis/redis): an optional compose backing service. License: RSALv2 OR SSPLv1 OR AGPLv3.
- [Headroom](https://github.com/headroomlabs-ai/headroom): an optional model proxy, patched by Crewship. License: Apache-2.0.
- [pxpipe](https://github.com/teamchong/pxpipe): an optional model proxy, patched by Crewship. License: MIT.
- [Ubuntu](https://ubuntu.com/): the host OS, the worker image base, and the other packages in [Dependencies](docs/dependencies.md). License: per package.
- [cloud-init](https://github.com/canonical/cloud-init): first-boot package setup. License: GPL-3.0-only OR Apache-2.0.
- [Python](https://github.com/python/cpython): runs the recipe scripts. License: PSF-2.0.
- [Git](https://github.com/git/git): version control for every lane. License: GPL-2.0-only.

## Letters

The new look on [crewship.si](https://crewship.si) is set in [Old Standard TT](https://github.com/google/fonts/tree/main/ofl/oldstandardtt) by Alexey Kryukov. License: SIL Open Font License 1.1 (`site/public/fonts/OFL.txt`).

## Paintings

The harbor house on [crewship.si](https://crewship.si) shows these public-domain works as glyph textures that `site/art.py` converts. Each artist died more than 100 years ago, and each source page marks the image as public domain.

- *The Great Wave off Kanagawa*, Katsushika Hokusai, about 1830–1832, Metropolitan Museum of Art: [source](https://commons.wikimedia.org/wiki/File:Tsunami_by_hokusai_19th_century.jpg). License: public domain (PD-Art, PD-old-100-expired).
- *Entrance to the Port of Palermo by Moonlight*, Claude-Joseph Vernet, 1769, Hermitage Museum: [source](https://commons.wikimedia.org/wiki/File:Entrance_to_the_Port_of_Palermo_by_Moonlight,_1769.jpg). License: public domain (PD-Art, PD-old-100-expired).
- *Sailing Ship on the Sea at Moonlight*, Ivan Aivazovsky, early 1840s: [source](https://commons.wikimedia.org/wiki/File:Ivan_Aivazovsky_Segelschiff_auf_hoher_See_bei_Mondschein_1840er.jpg). License: public domain (PD-Art, PD-old-100-expired).
- *Fishermen at Sea*, J. M. W. Turner, 1796, Tate: [source](https://commons.wikimedia.org/wiki/File:Joseph_Mallord_William_Turner_-_Fishermen_at_Sea_-_Google_Art_Project.jpg). License: public domain (PD-Art, PD-old-100-expired).

## Sounds

The harbor on [crewship.si](https://crewship.si) plays short ambient loops cut from these Freesound recordings. Each source page marks the recording as CC0 1.0 (public domain dedication). The loops in `site/public/audio/` are trimmed, mixed to mono, crossfaded into seamless loops, and level-matched.

- *Ocean Waves.wav*, Noted451: [source](https://freesound.org/people/Noted451/sounds/531015/), the sea and surf. License: CC0 1.0.
- *fountain*, martats: [source](https://freesound.org/people/martats/sounds/156969/), the plaza fountain. License: CC0 1.0.
- *Rustling leaves*, Kinoton: [source](https://freesound.org/people/Kinoton/sounds/347557/), the wind in the trees. License: CC0 1.0.
- *LargeWoodenShip.mp3*, PimFeijen: [source](https://freesound.org/people/PimFeijen/sounds/195193/), the ship's creaking timbers and rigging. License: CC0 1.0.
- *Crackling Fire*, samarobryn: [source](https://freesound.org/people/samarobryn/sounds/414767/), the fire and lanterns in the house and ship rooms. License: CC0 1.0.
- *Seagulls-M.wav*, DaveGould: [source](https://freesound.org/people/DaveGould/sounds/32930/), the distant gulls. License: CC0 1.0.
