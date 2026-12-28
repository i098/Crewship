# Contributing to Crewship

## How it works

Crewship is a Nix flake with a Python CLI.
The flake (`flake.nix` and `nix/`) sets up every host: system-manager for the system half and Home Manager for the account.
The CLI (`./ship.sh`, which runs `scripts/ship.py`) writes a host flake from `.local/host.yml` and switches it; see [Install](docs/install.md#host-flake).
The source of truth is:

- `flake.nix` and `nix/` - Nix system-manager modules (`nix/system/`), home-manager modules (`nix/home/`), pinned packages (`nix/pkgs/`), and golden checks (`nix/tests/`)
- `blueprint/config/default.yml` - ship defaults (every field the schema requires)
- `blueprint/schemas/crewship.schema.json` - JSON Schema for the host config
- `scripts/ship.py` - CLI; see [Commands](docs/configuration.md#commands)
- `scripts/provisions.py` - run-time steps of the home switch (`--nix`) and the repository tooling
- `blueprint/fleet/` - runtime scripts deployed to `~/oss-fleet/` on the target host
- `blueprint/config/` - per-tool config templates deployed to Firstmate homes

## Design rules

New host behavior goes in `nix/` modules (`nix/system/` or `nix/home/`) and packages in `nix/pkgs/`.
`nix flake check` runs the golden checks in `nix/tests/` when `nix/` or `flake.*` changes.

Every switch is idempotent.
A second `./ship.sh switch` with no change keeps the same generation; a new pin from the bump-nix-pins job is the expected change.

`./ship.sh plan` builds without a switch and lists the units and files that would change; see [Commands](docs/configuration.md#commands).

Follow [Dependencies](docs/dependencies.md) for tool release selection, download verification, and exceptions.
Host tool releases are pinned in `nix/pkgs/pins.json` (updated after a 3-day cooldown by `.github/workflows/bump-nix-pins.yml`), alongside the repository's own lockfiles (`flake.lock`, `uv.lock`, `apps/crewboard/Cargo.lock`, and `site/deploy/bun.lock` for the website's deploy tool).
A workflow step that sees a secret runs no package install, `npx` or `@latest` tool; `tests/test_workflow_secrets.py` checks every workflow.
CI pins each GitHub Action to the commit SHA of its latest release, kept current by Dependabot.

Do not add unconditional restarts or bare commands.

`start_services: false` suppresses every linger, daemon-reload, and systemd start action while still writing unit files and enabling them via static symlinks.

## Working on Crewship itself

Users install Crewship with the one-line installers in [SETUP.md](SETUP.md). Clone the repository only to change Crewship or to switch a host from a checkout.

You need Ubuntu 24.04 or 26.04 on x86_64 or aarch64 with systemd, a non-root account with sudo, Python 3.12+, `git`, and `gh`. [`blueprint/cloud-init/user-data.yaml`](blueprint/cloud-init/user-data.yaml) can preinstall the OS packages on first boot.

1. Authenticate GitHub (for private repositories and gh-axi):

   ```bash
   gh auth login
   ```

2. Clone the repository:

   ```bash
   git clone https://github.com/i098/Crewship.git
   cd Crewship
   ```

3. Install the repository tooling (the latest uv, then the locked Python environment):

   ```bash
   ./onboard.sh
   ```

4. Create your host config, then review its profiles, user, and paths:

   ```bash
   ./ship.sh dock
   ${EDITOR:-nano} .local/host.yml
   ```

5. Validate the config and preview the changes.
   `plan` builds the host flake without a switch; the first config read can rewrite old keys and keep a backup:

   ```bash
   ./ship.sh inspect
   ./ship.sh plan
   ```

6. Run `switch` to set up the host; the first run installs Nix, and it may ask for your sudo password.
   Follow [New-host questions](docs/configuration.md#new-host-questions) for the setup requirements:

   ```bash
   ./ship.sh switch
   ```

7. Check [setup readiness](docs/configuration.md#commands):

   ```bash
   ./ship.sh setup
   ```

Follow the printed commands and the [manual sign-in steps](SETUP.md#1-sign-in-to-github), then repeat `setup`.
Credentials are never copied from another host; see [Migration and recovery](docs/recovery.md).

## Development

```bash
# Install dev deps
uv sync --group dev

# Lint
uv run ruff check .

# Test: runs only the tests your change touches (TEST_ALL=1 runs the full suite; the Koncreet apply tests need root or fakeroot and skip without it)
uv run pytest -n auto --dist worksteal
TEST_ALL=1 uv run pytest -n auto --dist worksteal

# Only the tests that your change affects (pytest-testmon; the validation step runs this in cf-sandbox, the checkout's blueprint/maintenance/cf-sandbox when none is on PATH).
# The first run on a host has no data and runs everything. A change that touches any other non-.py file
# (compared with the merge base, untracked files included; changelog.d/ and pr.d/ do not count, and apps/imessage/ changes also run its bun tests and tests/test_imessage*.py), or an unknown merge base, also runs everything. CREWSHIP_TEST_TIMEOUT_SCALE multiplies test subprocess and wait timeouts on slow hosts; unset, it follows the host load (load average per CPU, 1 to 8). Data: $CF_TESTMON_DIR, default ~/.cache/crewship-testmon/<hash of the checkout path> (one database per checkout, so parallel runs do not collide; a new checkout starts from a seed copied from the last fully passing run, and checkout dirs unused for 14 days are deleted).
scripts/test-affected

# A test that runs a script with a fixed PATH builds it with host_path() from tests/host_path.py, never a literal
# /usr/bin:/bin. scripts/test-affected and CI put the pinned test toolset (nix build .#test-tools) in that PATH
# through CREWSHIP_TEST_TOOLS; without Nix the host's own system programs serve.

# Optional pre-push hook: ruff and bash -n on the files you changed, about 2 s
ln -sf "$PWD/scripts/pre-push" "$(git rev-parse --git-path hooks)/pre-push"
```

See the [CI reference](docs/agents/architecture.md#ci) for documentation-only skips, required check reporting, and event exceptions.

After every failed no-mistakes run or CI gate, append a [post-mortem](docs/validation-postmortems.md) with the command below.
Land the linked prevention change; a log entry alone does not complete the work.

```bash
uv run scripts/validation_postmortem.py --run "RUN_ID_OR_URL" --step "FAILED_STEP" \
  --root-cause "VERIFIED_CAUSE" --fix "FIX_APPLIED" --prevention "CHANGE_LINK"
```

### Testing against Herdr

The operator's Herdr runs the `default` session on the same host, and its workspace labels route Firstmate's work.
A test or smoke must never send a call to that session.

- In pytest, stub `herdr` (put the stub first in `PATH`, or set `HERDR_BIN_PATH`). [`tests/conftest.py`](tests/conftest.py) puts a `herdr` that refuses every call first in `PATH`, so a test without a stub fails and changes nothing.
- For a real Herdr, use a named lab session `fm-lab-*`. Start it with Firstmate's `bin/fm-herdr-lab.sh provision <session>` and remove it with `bin/fm-herdr-lab.sh teardown <session>`.
- Send every other call through [`tests/herdr-lab`](tests/herdr-lab) `<session> <herdr arguments...>`, including `workspace create`, `rename` and `close`. For a script such as the Spaces reporter, set `HERDR_BIN_PATH` to a wrapper that runs `exec env -u HERDR_BIN_PATH <checkout>/tests/herdr-lab <session> "$@"`: `tests/herdr-lab` runs `HERDR_BIN_PATH` itself, so the wrapper must clear it.
  It adds `--session <session>` and clears `HERDR_SOCKET_PATH`. It refuses, before it runs Herdr, a session that is empty, `default` or not `fm-lab-*`, an `HERDR_SESSION` that names another session, a leading option, a `--session` of your own, and `server` or `session` operations.
- [`tests/container-smoke.sh`](tests/container-smoke.sh) runs its real Herdr server in a named `fm-lab-*` session inside the smoke image, and refuses `--in-container` outside that image.
- On the host, run a test command that could start, stop or signal sessions or daemons as `cf-sandbox -- <command>` ([Test sandbox](docs/security.md#test-sandbox)). It gives the command a private `HOME`, runtime directory, `/tmp` and pid space, so it cannot reach the live socket. The no-mistakes test step of this repository already runs that way.
- Do not isolate with `HOME`, `XDG_CONFIG_HOME`, `HERDR_CONFIG_PATH`, `HERDR_SESSION` or an environment file. One call that runs without them reaches the `default` session.

## Adding a new tool

1. Register the release source in `scripts/bump_nix_pins.py` (or `scripts/provisions.py` for a run-time step of the home switch) and run `uv run python scripts/bump_nix_pins.py --only <tool>` to add its pinned version, URL, `published_at` timestamp, and publisher SHA-256 to `nix/pkgs/pins.json`.
   Every new pin must be at least 72 hours old and verified against a publisher checksum (or a locked `Cargo.lock`, `bun.lock`, or `nix/pkgs/locks/npm/<tool>.json` for source and JS builds).
2. Add `nix/pkgs/<tool>.nix` using `nix/pkgs/lib/mk-pinned.nix` (for prebuilt binaries or npm packages) or `rustPlatform.buildRustPackage` (for Rust crates).
   Wire it into `nix/system/` or `nix/home/`, and use `ca-bundle` for any tool that makes TLS connections.
3. Verify the package builds cleanly with `nix build .#<tool>` and passes `nix flake check`.
4. Update `docs/dependencies.md` with the tool's source, pin policy, and verification method, and update `docs/architecture.md` if the tool changes the host's architecture.
5. Add or update tests in `tests/`.

## Adding a new fleet guard

Fleet guards (`blueprint/fleet/`) are runtime scripts deployed to `~/oss-fleet/` on the box. They are plain shell/TypeScript that systemd user units run.

1. Write the script in `blueprint/fleet/doctor/` or `blueprint/fleet/browsers/`.
2. Add its service and timer units in `nix/home/guards.nix` (or `nix/home/desktop.nix` for the browser ladder), with a `timers.target.wants` link for a unit that starts on its own.
3. Update `docs/fleet-guards.md`.

## Commits and branches

Commits follow [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/):

- The subject line is `type(scope): subject`. The type is `feat`, `fix`, `docs`, `refactor`, `test`, `ci`, or `chore`; the scope is optional.
- Mark a breaking change with `!` after the type or scope, or with a `BREAKING CHANGE:` footer.
- Write the subject in the imperative, in 72 characters or fewer, with no period at the end.
- Wrap the body at 72 characters and tell why the change is necessary.

A good commit:

```text
fix(provisions): check the digest before install

The installer moved the binary into place and then checked its
SHA-256 digest. A bad download could replace a good tool before
the check failed. Check the digest first and stop on a mismatch.
```

Branch names are `type/short-description`, with a type from the list above, for example `feat/one-command-install`.

## Issues

These issue and pull request rules apply to people and agents.
Use a plain sentence-case issue title, such as `Explain the fresh-server install requirements`.
Do not use a commit prefix such as `docs:` in an issue title.

Use the [bug report](.github/ISSUE_TEMPLATE/bug_report.yml) or [feature request](.github/ISSUE_TEMPLATE/feature_request.yml) form:

| Form            | Label         | Required fields                     | Optional fields |
| --------------- | ------------- | ----------------------------------- | --------------- |
| Bug report      | `bug`         | `what-happened`, `steps`, `version` | `host`, `logs`  |
| Feature request | `enhancement` | `problem`, `proposal`               | None            |

For bugs, describe the actual and expected results, reproduction commands, and the release tag or commit.
Include the operating system and logs when useful; remove secrets first.
For features, describe the problem and the proposed change.
Ask questions in [Discussions Q&A](https://github.com/i098/Crewship/discussions/categories/q-a), not an issue.

Agents must use `scripts/new-issue`; people can use it or the web forms.
Run these examples from the repository with the development dependencies installed:

```bash
uv run scripts/new-issue bug --title "The installer stops before setup" \
  --field "what-happened=Setup stops; I expected it to finish." \
  --field "steps=Run the README install command on a fresh server." \
  --field "version=vX.Y.Z" --field "host=Ubuntu 24.04" --dry-run

uv run scripts/new-issue feature --title "Explain the fresh-server install requirements" \
  --field "problem=New users cannot find the server requirements." \
  --field "proposal=List the requirements before the install command." --dry-run
```

Replace the example values with observed facts.
Review the printed title, labels, and body, then remove `--dry-run` to create the issue.
The script always targets `i098/Crewship`, regardless of the current directory or `GH_REPO`.
Use `--field logs=@/path/to/redacted-log.txt` to read a field from a file.
The script applies the form's label and rejects missing required fields or commit-prefixed titles.

## Pull requests

- One concern per PR.
- The title uses the commit format, for example `docs(contributing): add git conventions and branch rules`.
- The body starts with `Closes #N` for the issue the PR closes (also `Fixes #N` or `Resolves #N`). Use `Refs #N: <reason>` only when known work stays open after the merge: a deploy that waits, a live test that waits, or work of another person. Never write a closing keyword (`Closes`, `Fixes`, `Resolves`) with an issue number in a commit message on the branch. A single pull request closes its issue from the body on merge. For a batch, `.github/workflows/close-merged-issues.yml` closes the issue named by an opening closing keyword in each added `pr.d/` file when the issue is still open, and comments the fixing commit. An issue that must wait for a deploy or a live test uses `Refs #N: <reason>`. The [PR template](.github/PULL_REQUEST_TEMPLATE.md) fills in the other sections.
  Put the opening reference on its own line, outside a code block.
  Fill `Summary`, `What changed and why`, `Test evidence`, and `Checklist`.
  Follow the [Review evidence guide](docs/review-evidence.md) for what to capture and where to put it.
  Name the commands you ran and their results under `Test evidence`; do not claim checks you did not run.
  Keep each checklist item and mark completed items with `[x]`.
  Leave an inapplicable item unchecked and explain why beside it, such as `Not applicable: no Python files changed`.
  Use visible text in sections and reasons; comments, empty markup, link definitions, and whitespace entities alone do not count.
  Inline and fenced code can supply content.
  A commit message that quotes a closing keyword fails the check: write the keyword without an issue number, or reword the commit with `git commit --amend` or a rebase on the PR branch.
- Tests pass (`uv run pytest`).
- Lint clean (`uv run ruff check`).
- Idempotent: a second `./ship.sh switch` with no change keeps the same generation.
  A newer release or source update shows as an expected change in the toolchain step.
- Running `/no-mistakes` on the branch when the PR work is done is welcome but optional. You may open a direct PR without it; a maintainer then runs `/no-mistakes` on that PR.
- Describe what changed and why in the PR body.
- Add a changelog fragment, `changelog.d/<issue>.<type>.md`, and never edit [CHANGELOG.md](CHANGELOG.md) (see [Changelog and releases](#changelog-and-releases)). Fragments are separate files, so PRs that run at the same time do not conflict. CI fails a PR without a fragment, unless the PR has the `no changelog` label.
- PRs merge with a merge commit; squash and rebase merging are off.

The no-mistakes pipeline uses `.github/PULL_REQUEST_TEMPLATE.md` through `.no-mistakes.yaml`.
It omits generated intent and puts validation evidence in a collapsed section after the public body.
The pipeline reads these settings from the default branch.

The required `pull request body` check validates the opening issue reference, filled sections, and completed or explained checklist items.
It rejects a closing keyword in the body, the PR title, or a commit message on the branch.
It also runs the [automatic screenshot check](docs/review-evidence.md#automatic-screenshot-checks).
It runs for every PR, including Dependabot and release PRs.
Body edits rerun this small check without restarting the full build.
Check a body file before publication:

```bash
python3 scripts/check_pr_body.py /tmp/pr-body.md
```

Pass `--base origin/main` to enable the screenshot check and the commit-message check for the current branch.
Pass `--head <revision>` with `--base` to check a revision other than `HEAD`.
Pass `--title "<PR title>"` to check the PR title.
Pass `--each-commit` with `--base` to check a batch branch, as described in [Changes that merge in a batch](#changes-that-merge-in-a-batch).

Match the template headings and checklist text exactly, and run the body checker before each PR publication or body edit.

Every ship worker also runs the pre-push PR check before opening a PR:

```bash
python3 scripts/check_pr.py /tmp/pr-body.md [--base origin/main] [--head HEAD] [--no-ui] [--title "<PR title>"]
python3 scripts/check_pr.py --pre-queue [BODY_FILE] [--base origin/main] [--head HEAD] [--title "<PR title>"]
```

`--pre-queue` runs the batch checks locally before a branch is queued: commit format, closing keywords, `pr.d/` answers for every commit (`check_pr_body.py --each-commit`), `towncrier check --compare-with <base>`, `ruff check .`, `bun blueprint/config/omp-quality-gate.ts` (`sentrux gate`), `fallow audit --base <base>`, `ratchet check --ci --base <base>`, and touched Nix checks when `nix/**`, `flake.*`, or `.github/workflows/nix.yml` change. Every check fails closed: a missing tool or non-zero exit fails the run. CodeQL still runs through GitHub default setup.

It fails when a commit subject in `base..HEAD` is not Conventional Commits (`<type>[(<scope>)][!]: <text>`, 100 characters at most, no final period). It also accepts `no-mistakes(<step>): <text>` subjects from the no-mistakes pipeline.
The allowed types are `build`, `chore`, `ci`, `docs`, `feat`, `fix`, `perf`, `refactor`, `revert`, `style`, and `test`.
It also fails when the first body line is not `Closes #N` (or `Fixes #N`, `Resolves #N`) or `Refs #N: <reason>` with a reason of at least three words on the same line, when it has no `Review plan: <text>` line, when it fails the same screenshot check as CI, or when the PR title given with `--title`, or a commit message holds a closing keyword.
Use `--ui` or `--no-ui` to override UI detection for the local pre-push check only.

### Changes that merge in a batch

Infinitary can merge approved changes as one batch pull request on an `infinitary-batch/` branch, and it writes that description itself.
The description does not hold each change's filled template, so every change commits its answers in a file of its own, like a changelog fragment:

1. Fill the template in a body file, as for any PR.
2. Copy its opening issue reference and its `## Checklist` items into `pr.d/<branch>.md`, where `<branch>` is the change's branch name without its `inf/` or other prefix, for example:

   ```markdown
   Closes #1817

   - [x] One concern in this PR.
   - [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
   ...
   ```

3. Commit the file with the change. The batch merges each change as its own commit, so the file must be in that commit.
4. Run `python3 scripts/check_pr.py --pre-queue --base origin/main` before queueing the branch.

After a batch merges to `main`, the `close merged issues` workflow reads the `pr.d/` files that merge added, closes each issue named by an opening `Closes`, `Fixes` or `Resolves` line when it is still open, and comments the fixing commit. `Refs #N` lines stay open, and an issue that a single pull request already closed is skipped.

For a batch, the `pull request body` check reads the answers from `git diff base...head`, not from the description.
Each `pr.d/` file must start with an issue reference and keep every checklist item, ticked or explained, as the body checker requires.
A commit on a batch branch that adds no `pr.d/` file fails the check, which names its subject.
The rule applies once it is on the base branch: a batch whose base lacks it needs no `pr.d/` files, so changes queued before it still merge.
A batch description that already holds a filled template is checked as written, and still needs no `pr.d/` file.
On any other pull request the body holds the answers, and a `pr.d/` file there is checked too.

The description still carries the screenshots, because Infinitary uploads a story's pictures only when it opens the batch.
When the description has no `## Review evidence` screenshot, the screenshot check reads the Before and After pictures from the views in each story's `## Before and after` section.

`pr.d/` files are not cleaned up after merge; they record each change's answers.

## Branch rules

GitHub rulesets enforce these rules, with no bypass:

- `main` changes only through a pull request.
  Before a merge, `pull request body`, `configuration and python checks`, `quality gate`, and `worker image behavior smoke` must pass or report an allowed skip.
  See the [CI reference](docs/agents/architecture.md#ci) for skip conditions.
  No approval is necessary.
- `main` cannot be force-pushed or deleted.
- GitHub deletes the head branch after the merge.
- A `v*` tag cannot be deleted or moved.

## Changelog and releases

[CHANGELOG.md](CHANGELOG.md) follows [Keep a Changelog 1.1.0](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning 2.0.0](https://semver.org/spec/v2.0.0.html).
Releases use `vX.Y.Z` tags; prereleases add a suffix such as `v0.4.8-rc.1`.

### Release channels

Stable releases and promotion from prerelease to stable require the owner's explicit word.
Routine fixes can use prereleases without that approval.
Prereleases use npm `next`, an exact GHCR version tag, and a GitHub prerelease with `make_latest=false`.
They never move npm `latest`, GHCR `latest`, or GitHub's latest release.
See [Prerelease opt-in](docs/install.md#prerelease-opt-in) for installer selection and explicit opt-in.
Keep patch-only numbering; use the next patch version and increase `rc.N` for successive candidates.
Do not change published releases, including `0.4.7`.

### Release steps

1. Every PR adds one fragment file, `changelog.d/<issue>.<type>.md`, where `<issue>` is the number of the issue it resolves and `<type>` is the section that fits: `added`, `changed`, `deprecated`, `removed`, `fixed`, or `security`. The file holds one sentence, without the issue link; the release step adds the link. For example, `changelog.d/58.fixed.md`:

   ```text
   The import now accepts more than 100 variables.
   ```

   A PR with nothing to note, for example a test-only change, gets the `no changelog` label instead.

2. Prepare a release on a new branch with `uv run towncrier build --version X.Y.Z`, then open a PR.
   The command writes a dated version section below `Unreleased` and deletes the fragments it uses.
   Preview it first with `uv run towncrier build --draft --version X.Y.Z`.
   Update the changelog's link references and set `tools/npm/package.json` to the same version.
   For a prerelease, include the suffix in both versions, for example `0.4.8-rc.1`.
   Use the next patch number for a new release series; keep that number for its prerelease candidates.
   Batch changes and publish at most once per day.

   Bump the minor or major number only with the owner's approval.

3. After that PR merges, tag its merge commit on `main` as `vX.Y.Z`. Never move or reuse a published tag.
4. Create a **draft** GitHub release with the version's changelog section as its notes.
   For a prerelease, use `gh release create v0.4.8-rc.1 --draft --prerelease --latest=false --verify-tag --title v0.4.8-rc.1 --notes-file <section.md>`.
   For an approved stable release, use `gh release create vX.Y.Z --draft --verify-tag --title vX.Y.Z --notes-file <section.md>`.
5. Attach the install artifact before publication; published releases are immutable.
   Run `gh workflow run release-artifact.yml -f tag=v0.4.8-rc.1` for a prerelease.
   For an approved stable release, run `gh workflow run release-artifact.yml -f tag=vX.Y.Z -f stable=true`.
   The workflow rejects a tag that does not match the selected channel and rejects releases that are already published.
   It sets the draft's prerelease flag from the selected channel; the latest flag is set when you publish.
   Check that the draft lists `crewship-<tag>.tar.gz`, `install.sh`, and both `.sha256` files before publication.
   The installer asset comes from `scripts/install.sh` at the tag, not from the workflow's branch.
6. Publish a prerelease with `gh release edit v0.4.8-rc.1 --draft=false --prerelease --latest=false`.
   Only with the owner's word, publish a stable release with `gh release edit vX.Y.Z --draft=false --prerelease=false --latest`.
   Publication starts `npm-publish.yml`; the package version must match the tag and the GitHub prerelease flag.
   The npm tag is `next` for prereleases and `latest` for stable releases.
7. Publication also starts `release-image`.
   It pushes `ghcr.io/i098/crewship:<version>` for either channel and `ghcr.io/i098/crewship:latest` only for stable releases.
   When the package is public, anyone can pull an exact version without a login: `docker pull ghcr.io/i098/crewship:0.4.8-rc.1`.

   The first push creates the package as private, and the REST API cannot change package visibility. Do this one time: on the [crewship package](https://github.com/users/i098/packages/container/package/crewship), click **Package settings**, then under **Danger Zone** click **Change visibility**, select **Public**, and confirm with the package name.

### Changes that merge in a batch

Infinitary can merge several approved changes as one batch pull request, and it writes that description itself.
It includes the template text (`projectText`) from each change's story, so each story also states its template as a section of its own:

1. Fill the template in a body file, as for any PR.
2. Print the section's lines:

   ```bash
   python3 scripts/batch_pr_body.py --section /tmp/pr-body.md
   ```

   The command first runs the body checker on the file, and prints nothing when the file fails.
3. Add a section to the story with the title `Pull request checklist`, the place `how-it-was-checked`, and the printed lines as its `text`.
   Keep the whole body file as the story's `projectText`: a batch of one change uses that, followed by the story.

A batch of one cannot carry its screenshots in `projectText`, because Infinitary uploads the story's pictures only when it opens the batch.
Keep the `## Review evidence` section with its review plan in `projectText`.
When that section holds no screenshot, the screenshot check reads the Before and After pictures from the views in the story's `## Before and after` section.

The `pull request body` check then fills the template for the batch from these sections, writes it to the pull request, and checks it like every other body.
The batch ticks a checklist item when at least one change ticked it and every other change explained why it does not apply.
The two items about one concern and the title are not applicable to a batch; each change answers them for itself.
When a story has no such section, or leaves an answer out, the check fails and names the change.

