# omp configuration

omp (`@oh-my-pi/pi-coding-agent`) is the agent harness Crewship installs. This guide covers what the recipe sets up, how to sign in, and how to change models and settings. For every omp setting, run `omp config list` or read omp's own docs.

## What the recipe sets up

With the `agents` profile on, `./ship.sh switch`:

1. Installs the latest published omp and its plugins.
   See [Dependencies](dependencies.md#latest-releases) for sources and update behavior.
2. Copies [`blueprint/config/omp.yml`](../blueprint/config/omp.yml) to `~/.omp/agent/config.yml` (directory `0700`, file `0600`), and [`blueprint/config/omp-lsp.json`](../blueprint/config/omp-lsp.json) to `~/.omp/agent/lsp.json`, which disables the markdown language server (marksman): it costs each session about 90 MB, and markdown diagnostics add nothing to agent work.
   Each apply merges model settings into `~/.omp/agent/models.yml`.
   See [Omp model defaults](configuration.md#omp-model-defaults) for the model list, Inception credentials, and the apply merge policy.
   The model merge reads the first existing configuration in omp's order: `models.yml`, `models.yaml`, then legacy `models.json`.
   The installed Bun parser preserves YAML 1.2 scalar types and reads legacy JSONC comments and trailing commas.
   When an existing model file needs parsing, missing Bun makes check mode report the installation prerequisite and skip the dependent merge.
   Normal apply fails if that parser is unavailable.
   When the merge changes the configuration or creates `models.yml`, it writes JSON, a YAML 1.2 subset, to preserve scalar types.
   It leaves the other source files unchanged.
   See [`blueprint/config/omp-models.yml`](../blueprint/config/omp-models.yml) for the Codex context windows.
   omp limits the effective window to the provider's supported input window.
   The config seed enables `extendedContext: true`; existing hosts must enable it in their own config.
3. Installs `~/.omp/agent/extensions/crewship-rex-sidebar.ts` for [live Rex progress](rex.md).
4. Installs the extension `~/.omp/agent/extensions/aa-mode-icons.ts` from [`blueprint/config/omp-status-icons.ts`](../blueprint/config/omp-status-icons.ts). Every apply rewrites it. See [Status line icons](#status-line-icons).
5. Installs the extension `~/.omp/agent/extensions/fm-no-pattern-kill.ts` from [`blueprint/config/omp-no-pattern-kill.ts`](../blueprint/config/omp-no-pattern-kill.ts). It blocks `pkill`, `killall` and kill-by-`pgrep` commands in every omp session: all agents on the host run as one user and each worker's brief sits in its command line, so a name or pattern can match other workers. Kill a process by the PID you started instead. Every apply rewrites it. It is a best-effort seatbelt, not a barrier: it matches the command text, so it lets through an absolute path (`/usr/bin/pkill`), a kill whose targets come from `pidof`, `ps | grep` or a `pgrep` loop, and the list form in an eval cell (`subprocess.run(["pkill", ...])`), and it blocks read-only mentions such as `grep -rn pkill docs/`. Removing worker briefs from the command line is the real fix and is out of scope for this recipe.
   The toolchain installer separately installs the execution-time `gh` and `gh-axi` wrappers; see [GitHub write guard](#github-write-guard).
6. Installs the extension `~/.omp/agent/extensions/crewship-quality-gate.ts` from [`blueprint/config/omp-quality-gate.ts`](../blueprint/config/omp-quality-gate.ts), the sentrux and fallow check at the end of every agent turn. Every apply rewrites it. See [Quality gate](#quality-gate).
7. Installs the extension `~/.omp/agent/extensions/fm-unii-memory.ts` from [`blueprint/config/omp-unii-memory.ts`](../blueprint/config/omp-unii-memory.ts), with `apps/imessage/memory.ts` beside it in `fm-unii-memory/`. Every primary interactive omp session (not print mode `omp -p`), second mates included but not subagents, logs its user and assistant turns to `$FM_HOME/state/unii/<session id>/` (default `~/state/unii/`) outside the session file. After a compaction the next turn gets the summary view as a hidden message of at most 64,000 characters (when summaries fall behind, it folds the lines that have none and leaves out the middle), and the `unii_zoom` tool opens any line. Summaries use `UNII_MODEL` (default `anthropic/claude-haiku-5-5`). The iMessage front desk uses the same `memory.ts` (see [iMessage](imessage.md#desk-memory)). Every apply rewrites both files.
   Also installs `~/.omp/agent/extensions/fm-stranded-wake.ts` from [`blueprint/config/omp-stranded-wake.ts`](../blueprint/config/omp-stranded-wake.ts). After a compaction omp does not start a turn for a queued watcher wake, because the session-start digest is then the last message. When a firstmate home is idle and a `state/inbox/*.note` or `state/.wake-queue` has waited over 45 s, the extension sends one user message that starts a turn and tells main to run `bin/fm-wake-drain.sh`. It reacts to file events (one short timeout per waiting note, no periodic poll), wakes at most once per waiting item (ids persist in `state/.stranded-wake.fired`), waits for `agent_end` when the session is busy, ignores subagents and any cwd without `bin/fm-wake-drain.sh` and `state/inbox`, and appends a line to `state/.stranded-wake.log`. The iMessage desk (`apps/imessage/rex-watch.ts`) watches that log and texts the owner once per wake line from the last 30 minutes (at most every 30 minutes; notified lines persist in `state/.stranded-wake.notified`), and keeps a notice it could not send pending until the desk is ready, retrying at most once a minute. Every apply rewrites it. omp loads extensions only at process start. At session start the extension writes `state/.stranded-wake.loaded/<pid>` (JSON with `pid`, `at`, `version`) and removes it at shutdown. The apply names each running firstmate omp session that has no marker (pid and home, from `scripts/stale_omp_extension.py`) in a warning. A running main restarts once to load the extension.
   Also installs `~/.omp/agent/extensions/ratchet-omp.ts` from [`blueprint/config/ratchet-omp.ts`](../blueprint/config/ratchet-omp.ts): the host rules (ratchet) and the skill gate. An agent approves a pending ask with a bash call `ratchet approve`, with or without arguments, and with one `2>&1` and one `| tail`, `| head` or `| cat` at the end. The arguments are ignored: the approval covers only the call the gate stopped, in the session that has the ask. Any other shell syntax is no approve. Test: `tests/test_omp_ratchet.py`.
8. Sets up omp as the no-mistakes pipeline agent. See [no-mistakes pipeline agent](#no-mistakes-pipeline-agent).
9. Installs the skills in [`blueprint/skills/`](../blueprint/skills/) for omp and Claude Code. See [Skills](#skills).
10. Installs [`blueprint/config/AGENTS.md`](../blueprint/config/AGENTS.md) as the global instructions of Claude Code, omp and Codex, when `profiles.agent_instructions` is on. See [Global instructions](#global-instructions).
11. Installs the omp rules in [`blueprint/rules/`](../blueprint/rules/) to omp's global rules folder. See [Rules](#rules).
12. Installs `~/.omp/agent/extensions/fm-browser-notice.ts` from [`blueprint/config/omp-browser-notice.ts`](../blueprint/config/omp-browser-notice.ts). When an agent starts a browser session with omp's `browser` tools, it runs `fleet-browser notice`, the same owner text as the `chrome-devtools-axi` wrapper, once per session. Both paths share one once-per-30-minutes claim, so they never send twice. Every apply rewrites it.
13. Installs `~/.omp/agent/extensions/fm-opus-effort-cap.ts` from [`blueprint/config/omp-opus-effort-cap.ts`](../blueprint/config/omp-opus-effort-cap.ts). See [Spawned Opus effort cap](configuration.md#spawned-opus-effort-cap).
14. Installs the opt-in extension [`fm-gluttony.ts`](../blueprint/config/fm-gluttony.ts) as `~/.omp/agent/extensions/fm-gluttony.ts`.
    See [Gluttony mode](#gluttony-mode).
    Also installs the opt-in [`omp-thin-main.ts`](../blueprint/config/omp-thin-main.ts) as `~/.omp/agent/extensions/fm-thin-main.ts`.
    See [Thin main chat](#thin-main-chat).
15. Installs the [kun](https://github.com/kunchenguid/kun) skill to `~/.agents/skills/kun` at the latest default-branch commit, and skips it while `.crewship-sha` there holds that commit. The global instructions tell agents to load it when unsure how to implement something.
16. Installs the latest [compact-adviser](https://github.com/kunchenguid/compact-adviser) and the extension `~/.omp/agent/extensions/compact-adviser.ts` from [`blueprint/config/omp-compact-adviser.ts`](../blueprint/config/omp-compact-adviser.ts). Every apply rewrites the extension. On the first run it writes `~/.omp/agent/compact-adviser.json` in automatic mode with a 150000-token context budget, and it never rewrites an existing file. After each finished turn it sends a bounded excerpt of the session (recent replies, short tool results, your constraints) to TypeSafe Jev (`TYPESAFE_API_KEY` from the environment or `~/super.env`; with no key it does nothing). When Jev judges the checkpoint safe, the extension compacts the session: snapcompact up to three times (skipped when the session model is text-only), then `remote`, then `soft`. To keep a client's sessions off TypeSafe, list case-insensitive regular expressions in `~/.omp/agent/compact-adviser-deny.json`, for example `["client-name"]`. They are matched against the session directory and `FM_HOME`, `FM_*_OVERRIDE`; an invalid list excludes every session, and no list excludes none. Setting `COMPACT_ADVISER_DISABLE` to `1`, `true`, `yes` or `on` turns it off. In terminal sessions the extension sets the `compact-adviser` status key to `compact: <mode>`, the mode saved in `compact-adviser.json` (`hint`, `auto` or `off`). It shows `off` for an excluded session and for a missing, invalid or unreadable settings file, and it clears the key when the kill switch is set. The `status` segment of the status line shows it, and `/compact-adviser` refreshes it.

The `config.yml` and `lsp.json` copies are first-write-only.
The recipe preserves existing settings except the two keys required by [Status line icons](#status-line-icons).
See [Updating an existing host](#updating-an-existing-host).

No credentials are installed. You sign in on each host.

## Sign in

1. Start omp as the account that runs the fleet:

   ```bash
   omp
   ```

2. On first run, choose a theme or use the displayed skip option, then select a provider in the setup screen.
   Complete these screens before entering slash commands at the normal prompt.
   Open the printed login URL in your own browser.
   If omp requests a returned code or redirect URL, enter it directly in the terminal.
   Follow the provider's remote-login instructions; your browser's localhost is not the remote server.

3. At the normal prompt, sign in to each other provider you use in `modelRoles` or the [crewmate and gate tiers](default-config.md).
   If you skipped provider setup, sign in here too.
   For Anthropic:

   ```text
   /login anthropic
   ```

   Run `/login` with no argument to pick from every provider. Logins are per provider: signing in to `anthropic` does not sign in to any other provider.

4. Optional: run `/login anthropic` again with another account. omp pools several accounts of the same provider and rotates between them.

Stored credentials live in `~/.omp/agent/agent.db`. An environment variable such as `ANTHROPIC_API_KEY` also works, but a stored login takes precedence over it. Never copy `agent.db` from another host; see [Security](security.md).

## Model access

omp talks straight to the provider APIs.
`blueprint/config/omp.yml` maps every model role to a provider-prefixed id (such as `anthropic/claude-sonnet-5-5`).
`retry.fallbackChains` uses provider-prefixed ids too.
A fresh host needs no router, gateway, or proxy, and binds no extra port.
Account rotation is built into omp, so more than one account is not a reason to add a gateway.
Bringing back a router or gateway is an explicit operator decision; the header of `blueprint/config/omp.yml` records this rule.

## Model roles

Each key under `modelRoles` picks the model for one kind of work. A role value is `provider/model-id`, optionally with a thinking suffix such as `:off`, `:high`, `:xhigh`, or `:auto`.

| Role | Used for |
| --- | --- |
| `default` | The main session model. |
| `smol`, `slow` | Fast and deep alternatives. `cycleOrder` sets the order the model switcher cycles through (`smol`, `default`, `slow`, `subagent` here). |
| `task` | Subagents spawned from a session. |
| `plan`, `commit`, `tiny`, `vision`, `memory` | Planning, commit messages, small helper calls, image input, and memory. |
| `advisor` | The advisor model. See [Advisor](#advisor). |

`blueprint/config/omp.yml` also defines custom roles (`designer`, `subagent`). The current model for each role is in [`blueprint/config/omp.yml`](../blueprint/config/omp.yml).

`retry.fallbackChains` lists, for a model id or role, the models to try when it keeps failing (rate limits, quota, outages). `retry.maxDelayMs` caps the retry backoff; a provider-stated wait longer than that fails fast instead of sleeping.

Fallback chains for worker models list worker models only; they never name
Fable, Opus, or a role. A chain starts at a worker-tier model and every model
of it stays in `enabledModels`. Keep that shape when you edit
`retry.fallbackChains`.

The spawn gate reads provider headroom before starting a worker:
`bin/fm-spawn.sh` defers with exit 75 when neither the chosen model nor any
model of its chain has quota left. Set `FM_OMP_CONFIG` to point the gate at a
different omp configuration file; the default is `~/.omp/agent/config.yml`.

## Changing models

On one host, now: open `/model` in a session and use the **Roles** view, or edit `modelRoles` in `~/.omp/agent/config.yml`. Check the result with:

```bash
omp config get modelRoles
omp models --kind chat      # models you can assign
```

For every future host, edit [`blueprint/config/omp.yml`](../blueprint/config/omp.yml) in this repository and commit it. New hosts get it on their first apply. Existing hosts do not; see below.

For one repository only, create `<repo>/.omp/config.yml` with the keys to override. It is merged over the global config when omp starts in that directory. Arrays replace the global value instead of appending to it.

## Gluttony mode

Gluttony mode is off by default.
Enable it for one Firstmate home with `touch <home>/config/gluttony`.
Disable it with `rm -f <home>/config/gluttony`.
The extension reads the switch at session start; running sessions keep their mode.
Crewship installs the extension on every apply but never creates the switch.

Only interactive crewmate and scout sessions enter vibe mode.
The launch must set `FM_OMP_HARNESS=omp`, `OMP_SKIP_SETUP=1`, `FM_TASK_ID`, and `FM_TASK_INBOX=<home>/state/<id>.inbox`.
Main sessions, secondmates, and in-process subagents do not enter vibe mode through this extension.
The director only plans and reads with `read`, `todo`, and `vibe_*`.
Assign a **good worker** to append status, acknowledge the steering inbox, edit files, and commit.
The director cannot perform these steps itself.
The extension adds this requirement to the director's brief.

| Session provider | Fast workers | Good workers |
| --- | --- | --- |
| Anthropic | `inception/mercury-3` (default, high) or `anthropic/claude-haiku-5-5`; medium, high, xhigh, or max | `anthropic/claude-sonnet-5-5` (default, medium); medium, high, xhigh, or max |
| `openai-codex` or `openai` | Same provider, `gpt-6-luna` (default, high); low through xhigh | Same provider, `gpt-6.1-sol` (default, medium); low or medium; session-local `priority` for `openai-codex`, `ultrafast` for `openai` |

Vibe workers and their task/eval subagents use these bounds, including configured overrides, retry chains, and restored sessions.
Saved worker models take precedence over saved role aliases.
The `smol` helper role in these sessions follows the fast-worker bounds; it keeps its configured model when no fast model has a usable credential.
If Mercury 3 or Sonnet 5.5 has no usable credential, the extension tries Haiku 5.5 at the selected effort.
Anthropic-side workers can also retry on Haiku 5.5; other retry models must stay within the worker's tier.
A spawn or restore fails with a clear message when no allowed model has a usable credential.
Choose a worker's model on the first line of its `vibe_spawn` prompt:

```text
@model anthropic/claude-sonnet-5-5 medium
Perform the edits, status appends, and commit for this task.
```

The extension strips this line and rejects models or levels outside the selected worker tier.
Without the line, it uses the defaults above.
See [Omp model defaults](configuration.md#omp-model-defaults) for the model allowlist and credential setup.
Enable every model in the table above before using gluttony mode.
Native `openai-codex` supports only `priority` in omp 18.12.1; unsupported tiers are omitted from requests.
Re-check this tier limit after `omp update`.
The extension leaves the director's tier and shared settings unchanged and installs no credentials.

The extension depends on omp 18.12.1 internals: `pi.pi.Settings`, `pi.pi.VibeSpawnTool`, `pi.pi.SessionManager`, scoped settings, retry settings, and session mode reconciliation.
Re-check these APIs after `omp update`.
Without the private worker APIs, the director still enters vibe mode, but workers keep the host's default models.
Known caveat: direct `openai/gpt-6-luna` calls reject `tier.openai: ultrafast` with `Invalid service_tier argument`.
This also affects a Luna fallback from `openai-codex` to direct OpenAI.

## Thin main chat

A primary Firstmate session that edits, browses, scrapes and restarts things itself gets slow and loses track of the owner.
This guard blocks that work in the primary session, so the main chat hands it to a lead or a worker.
Quick read-only lookups stay in the main chat.
It is off by default.

Switch it on for one Firstmate home with `touch <home>/config/thin-main`.
Switch it off with `rm -f <home>/config/thin-main`; the next tool call runs without the guard.
A session that started before Crewship installed the extension loads it only after you close and reopen it.

In the primary session:

| Call | Result |
| --- | --- |
| `task`, `wait`, `ask`, `todo`, `skill_check`, memory and watcher tools | runs |
| `write` to `agent://`, `proc://`, `out://`, `local://`; `write` and `edit` under the home's `data/` and `state/` | runs |
| `bin/fm-*.sh`, `tasks-axi`, `quota-axi`, `lavish-axi` (not `share`, `export`, `setup` or `update`) | runs |
| `read` (files and web pages), `grep`, `glob`, `find`, `web_search`; read-only `git`, `gh` and `gh-axi`; `ls`, `cat`, `rg`, `jq`, `find`, `sed -n` and similar | runs, counted as a lookup |
| MCP tools that read | runs, counted as a lookup |
| `edit` or `write` of other files, `eval`, browser, MCP tools that change things, and all other tools and shell commands | blocked |

A shell line runs only when every command on it is allowed.
A line with a command substitution, a subshell, a heredoc or a redirect to a file is blocked.
`find` with `-delete` or `-exec`, and any `sed` script that does more than print, are blocked.
The block tells the model to give the work to a lead (`bin/fm-send.sh`) or a worker (`bin/fm-spawn.sh`).

**MCP tools.** A tool reads when its own name starts with `get`, `list`, `search`, `find` or `read`, or its server marks it read-only.
A name that says `create`, `delete`, `update`, `add`, `remove`, `send`, `buy`, `login`, `learn` or `feedback` is blocked even then.
To allow one more tool, write its full name on a line of `config/thin-main`, for example `mcp__myserver_call_query`.
The same rule covers an MCP tool that runs as a `bash` command.

**Reminder.** After 15 lookups for one owner message, each further lookup runs and adds a reminder to answer or hand off.
Write another number on a line of `config/thin-main` to change the limit.
Reads of `data/`, `state/`, skills and agent results do not count, and neither do hand-off and supervision calls.
A watcher wake is not an owner message and does not reset the count.

**One turn without the guard.** Type `/direct` before your message, or `/direct <message>` to send both at once.

The guard does not act on subagents, crewmates, scouts, second mates, non-interactive sessions or omp sessions outside a Firstmate home.
It tells the primary session from another one by the session lock in `state/.lock`.
When no live lock is there, every call runs and the session shows one warning.

It is a seatbelt, not a barrier: it reads the command text and the tool name, and an allowed script can still do anything.

## Advisor

The advisor is a second model that reviews each completed turn and can add notes. `blueprint/config/omp.yml` picks its model (`modelRoles.advisor`) and sets `advisor.enabled: false`, so the advisor is off. Turn it on for one session with `/advisor on`, or for every session with `advisor.enabled: true` in `~/.omp/agent/config.yml`.

Firstmate turns it on for omp crewmate and scout launches only, never secondmates, by layering the seeded `blueprint/config/omp-crew-overlay.yml` over `~/.omp/agent/config.yml` (see [Seeded Firstmate and OMP configuration](agents/architecture.md#seeded-firstmate-and-omp-configuration)). Crews get fable 5.1 at low thinking, with `providers.anthropic.serverSideFallback: false`, because Anthropic rejects the global server-side fallback on every advisor call with a 400. They never wait on it, because the overlay's `syncBacklog: "off"` overrides the global `"1"`. Turns that land during a review batch into the next call, and the advisor interrupts at most once per 10 turns. omp has no every-N-turns setting.

The omp that the no-mistakes daemon spawns gets its own advisor from a separate overlay, not from Firstmate. See [no-mistakes pipeline agent](#no-mistakes-pipeline-agent).

## Other seeded preferences

`blueprint/config/omp.yml` also sets the theme (`dark-rose-pine`), a custom status line (see [Status line icons](#status-line-icons)), `textVerbosity: low`, `readLineNumbers: true`, hidden thinking blocks (`hideThinkingBlock: true`), steering, follow-up and interrupt modes, vim mode in the editor (`tui.vimMode`), a borderless composer with the token rate (`composer.tokenRate`) and no suggested next messages (`composer.predictions: false`), compact spacing (`tui.tight`), a transparent status line (`statusLine.transparent`), the OpenAI priority service tier (`tier.openai: priority`), at most 128 parallel subagent tasks (`task.maxConcurrency`), compaction at 200,000 tokens with a 32,000-token retained-message budget (`compaction.thresholdTokens`, `compaction.v2RetainedMessageBudget`), the compaction order (`compaction.methodOrder`: `snapcompact` first, then `remote`, `handoff`, `shake` and `soft` as fallbacks), and tool output above 20 KB spilled to an artifact with 4 KB head and 4 KB tail inline (`tools.artifactSpillThreshold`, `tools.artifactHeadBytes`, `tools.artifactTailBytes`). Memory uses the mnemopi backend (`memory.backend: mnemopi`) with no embeddings, the `smol` model for its own calls, and polyphonic recall, enhanced recall and proactive linking on. Change a single value with `omp config set <key> <value>`, or use `/settings`.

## Status line icons

The status icons extension puts the mode indicators and the configured hooks on the main status line as one row of evenly spaced Nerd Font icons, instead of one extension status line per plugin and a separate hooks line:

- Modes: caveman, ADHD (`i-have-adhd`) and ponytail. An icon shows if and only if its mode is on in that omp session; an off mode has no icon, because omp strips all styling from extension statuses and a dimmed icon would look the same as a lit one. The extension takes over the `ponytail` and `i-have-adhd` status keys those plugins set, so their own text statuses no longer show; each plugin clears its key when its mode turns off. A plugin configured with `hideStatus` never sets its key, so its icon stays hidden even while the mode is on.
- caveman has no omp extension, and omp does not run the Claude Code hooks the `caveman@caveman` plugin ships, so nothing records caveman's state. The icon works it out from the session itself: caveman is on at the start when the session's system prompt names `skill://caveman` (an always-apply rule that keeps it in force), then every prompt you send is read with caveman's own parser from the installed plugin (`src/hooks/caveman-parse.js`), so "stop caveman", "normal mode" and `/caveman off` hide it, and "talk like caveman" or invoking the caveman skill (`/caveman`) shows it again. A skill invocation is read with its arguments, so `/skill:caveman off` hides it, and the icon updates at the end of that turn. Moving to another point in the session tree re-reads that branch. Without the plugin installed the icon never shows. It reflects what you asked for in the session, not whether the model actually writes that way.
- Hooks: the hooks in `~/.claude/settings.json` and `<cwd>/.claude/settings.json`. Known hooks get their own icon; the rest show as one icon followed by their count.

The file is installed as `aa-mode-icons.ts` on purpose: omp loads extensions in name order, and the extension must wrap the status API before the ponytail and ADHD plugins set their statuses.

The row needs two keys in `statusLine`: `status` in `leftSegments`, which shows extension statuses on the main line, and `showHookStatus: false`, which drops the separate hooks line. omp reads `leftSegments` only when `preset` is `custom`. `blueprint/config/omp.yml` seeds all three. On a host whose `~/.omp/agent/config.yml` already exists and uses `preset: custom`, every apply appends `status` to `leftSegments` when it is missing and sets `showHookStatus` to `false`, and leaves every other key alone. A config with any other preset, or none, is left untouched: switch it to `preset: custom` by hand to get the row. Start a new omp session to see the change. Check the result with:

```bash
omp config get statusLine.leftSegments
omp config get statusLine.showHookStatus
```

## GitHub write guard

Crewship installs managed `gh` and `gh-axi` wrappers at `~/.local/bin/`.
Both wrappers use the policy in [`blueprint/maintenance/gh`](../blueprint/maintenance/gh).
Each wrapper checks its own actual arguments before starting the real executable.
The `gh-axi` check therefore runs before its preliminary issue lookups or API calls.
Shell quoting, here-documents, here-strings, and working-directory changes cannot borrow a target from another invocation.
Text in titles, bodies, and comments is not a repository target.

The `gh` wrapper also adds `--cache 60s` to plain `gh api` REST reads (including `-X GET`; not graphql, writes, or calls with `-f`/`-F` fields, which keep an explicit GET uncached), so a read can be up to 60 s stale.
Set `GH_NO_CACHE=1` to bypass the cache.
Every wrapped call is appended to `~/.local/state/gh/calls.log`.

Issue writes require `-R owner/repo`, `--repo owner/repo`, or a supported full issue URL.
`gh-axi` issue writes require a literal `owner/repo` repository flag.
On reads and writes, `gh-axi` repository flags reject URLs and trailing slashes before the CLI starts.
Issue REST writes require literal `repos/owner/repo/issues` paths, including issue comments and child paths.
GitHub CLI fields and input imply POST unless an explicit method overrides it.
`gh-axi api` defaults to GET even with fields; its positional method and `-X` are both checked.
Recognized reads, help requests, PR-only commands, and standalone commit-comment endpoints do not require an issue-write target.
Unknown write or API flags fail closed when the wrapper cannot classify them.

The wrappers check effective issue selectors, transfer destinations, linked-branch repositories, and explicit relationship targets.
Both CLIs use the last repository flag; `gh-axi --to-repo` uses the first destination.
GraphQL issue mutations and opaque GraphQL payloads are always blocked because their target repository cannot be verified before a network call.
Approval never substitutes for an unresolved target.
REST parent, sub-issue, and dependency writes are blocked even with an explicit repository.
Changing an existing parent or adding sub-issues also stops before the CLI starts.
Use a native `gh issue` command with an explicit repository or a REST form whose targets are known.
`gh-axi` sub-issue writes and type edits stop before the CLI starts because their later GraphQL issue mutation would be blocked.

Missing-target blocking is always active.
Set `CREWSHIP_GITHUB_REPO=owner/repo` in the task environment to enforce a repository contract.
Set `CREWSHIP_GITHUB_APPROVED_REPO=owner/repo` only after approval for that exact repository.
Targets compare without letter case.
`GH_REPO` and git-inferred context do not substitute for explicit issue-write arguments on either CLI.
Crewship has no repository-aware task launcher here; Firstmate must supply the contract separately.
See [GitHub board](github-board.md#rate-limits) for its API use and rate limits.
See [Issues](../CONTRIBUTING.md#issues) for Crewship issue reports with `scripts/new-issue`.

The existing tool installer owns both wrappers under `~/.local/share/crewship/gh-guard/`.
Adjacent `gh-real` and `gh-axi-real` links name the verified native release and installed npm entrypoint directly.
The wrappers never search PATH for their real executable.
Normal native and npm upgrades preserve this arrangement and do not replace unmanaged commands.
Arguments, environment, stdin, working directory, and exit status pass through unchanged.
The omp pattern-kill extension retains its process checks and does not parse GitHub command text.
Run `uv run pytest tests/test_omp_github_target.py tests/test_github_board.py tests/test_new_issue.py tests/test_omp_no_pattern_kill.py` for local checks with recording stubs.

This prevents accidental writes; it is not a security sandbox.
It applies only when PATH resolves the CLI to its managed wrapper.
Direct `curl`, other API clients, internal GitHub CLI aliases, and deliberate wrapper bypass remain outside scope.

## Quality gate

The quality gate extension runs when an agent turn ends, in the git repository of the session's working directory. It has two parts.

**Blocking.** This part runs only when the repository has `.sentrux/baseline.json` and the turn changed files (a new commit counts). It runs `sentrux gate .` once. A `DEGRADED` verdict, or a `Quality: <baseline> -> <current>` drop of more than `FM_QUALITY_MAX_DROP` points, sends the agent one continuation with the evidence: fix the structure, or re-baseline on purpose. A low score alone never blocks. The gate blocks at most once per prompt: the continuation turn it starts is never blocked again.

**Advisory.** When the repository has uncommitted changes, these checks run in the background:

- `sentrux check .`, when `.sentrux/rules.toml` exists.
- `fallow audit --changed-since HEAD`, when `package.json` or `tsconfig.json` exists.

The packaged `fallow` uses up to four workers. A smaller processor reservation or `--threads` value lowers that limit.
When `infinitary-load-axi` is available, a direct audit waits for capacity. An audit inside a reserved run reuses its reservation.

A check that fails is shown to the agent at the start of its next prompt. The advisory checks never block. A second run does not start while one runs, or for a diff that was already checked.

A missing `sentrux` or `fallow`, a repository without a baseline, a timeout, or output the extension cannot parse never blocks. Supervisor homes without `.sentrux/baseline.json` are not gated.

Two environment variables change the gate. Set them in the environment that starts omp:

| Variable | Effect |
| --- | --- |
| `SENTRUX_GATE=advisory` | Turns the block off. The advisory checks still run. |
| `FM_QUALITY_MAX_DROP` | The quality drop, in points, that the gate tolerates. Default `250`. |

To turn the gate on for a repository, or to accept a structural change on purpose, save a new baseline and commit it:

```bash
sentrux gate --save .
git add .sentrux/baseline.json
```

On code pull requests, Crewship’s `quality gate` job verifies the SHA-256 of each guard and the sentrux grammars against [the Nix pins](../nix/pkgs/pins.json), then installs sentrux's standard `plugin.toml` and `queries/tags.scm` beside each extracted grammar with `sentrux plugin add-standard` while grammar downloads stay off.
The [pin update workflow](../.github/workflows/bump-nix-pins.yml) updates these versions after a 72-hour wait.

- `fallow audit --base "origin/$BASE_REF"` blocks new web code findings that fail the audit, including excessive complexity.
- `ratchet check --ci --base "origin/$BASE_REF"` applies [the project rules](../.ratchet/checks.yaml) to added lines.
  It blocks test skips, suppressions such as `@ts-expect-error`, `vi.mock()` and `jest.mock()` in tests, and `dbg!()` in Rust.
  Runtime `pytest.skip()` remains allowed.

Both commands compare against the pull request’s base branch.
The job also runs `bun blueprint/config/omp-quality-gate.ts` against the committed [sentrux baseline](../.sentrux/baseline.json).
Unlike the omp extension, the CI job fails closed: it also exits 1, naming the cause, when `.sentrux/baseline.json` is missing, when `sentrux` is missing, crashes or times out, or when its output has no parseable `Quality:` line.

## no-mistakes pipeline agent

no-mistakes has no native omp agent.
Crewship runs omp through the native Pi adapter, which supports per-run model and effort choices.
The verified configuration uses `agent: pi`, without an ACP fallback that could ignore those choices.
An adapter pin mismatch selects `acp:omp` until the wrapper is verified again.
Every apply:

1. Installs [`blueprint/config/omp-as-pi/`](../blueprint/config/omp-as-pi/) to `~/.no-mistakes/omp-as-pi/`.
   The wrapper maps `--session` to `--resume` and neutralizes context files with the pinned gate overlay.
   It also applies the [spawned Opus effort cap](configuration.md#spawned-opus-effort-cap).
   It refuses unsupported arguments with exit 64 and logs the refusal to `~/.no-mistakes/omp-as-pi/refusals.log`.
   Pi-only runs fail on refusal instead of changing the selected gate model through ACP.
2. Checks the pi adapter of the no-mistakes release it installs. no-mistakes installs at its newest non-draft release, prereleases included, but the wrapper only translates the arguments the adapter it was proven against builds. `check-adapter.sh v<version>` fetches that release's four adapter sources (`pi.go`, `pi_profile.go`, `fallback.go`, `ompgate.go`) and compares them with the sha256 pins in `check-adapter.sh`, the only place the pins live. It exits 0 when every pin matches, 1 when a source differs from its pin or is gone from the tag (HTTP 404), and 2 when it proves nothing: a network error, a timeout, or any other HTTP status.
3. Sets `agent: pi` after a successful adapter check.
   It sets `agent_path_override.pi` to the installed wrapper and `agent_config.pi` to Sonnet 5.5 with effort `high`.
   A pin mismatch sets `agent: [acp:omp]` and reports why.
   An inconclusive check leaves the setting unchanged and prints a warning.
   Crewship manages its current agent choice and its previous agent lists; other agent choices stay unchanged.
   Never add `acp_registry_overrides` for omp: no-mistakes refuses these overrides when `disable_project_settings: true`.
4. Installs [`blueprint/config/no-mistakes-omp.yml`](../blueprint/config/no-mistakes-omp.yml) as the daemon's omp overlay.
   It enables an Opus 5.5 advisor at medium effort and sets the default model to Sonnet 5.5 at high effort.
   ACP uses that default; Pi passes the selected model and effort explicitly.
   The `no-mistakes-daemon-` systemd drop-in sets `PI_CONFIG_FILES` to this overlay.

Restarting the daemon kills the pipeline runs in flight, so the recipe never does it. When the daemon's omp overlay, its systemd drop-in, or the agent setting in `~/.no-mistakes/config.yaml` changes, the apply prints a reminder: run `no-mistakes daemon restart` once no pipeline run is active.

Verification runs `~/.no-mistakes/omp-as-pi/omp-as-pi --omp-as-pi-check`, which confirms the installed omp still lists every flag the wrapper uses and the gate overlay matches its pin. CI runs the wrapper's offline tests with `bash blueprint/config/omp-as-pi/test.sh`; `test.sh --live` also drives the real omp with a cheap model.

When a new no-mistakes release changes the adapter, re-prove the wrapper against it (`test.sh --live` and a pipeline run), then update the pins in `check-adapter.sh`.

Select a gate tier for each run with `no-mistakes axi run --model <id> --effort <level>`.
Without these options, the verified Pi configuration uses the ordinary tier.

See [Default config](default-config.md) for the gate tiers and their model and effort choices.

For a hard run, use `no-mistakes axi run --intent "..." --model anthropic/claude-opus-5-5 --effort high`.

Firstmate appends [`blueprint/config/brief-include.md`](../blueprint/config/brief-include.md) to each crewmate and scout brief through `config/brief-include.md`.
The include is a template: its stow step names the `.agents/skills/stow/SKILL.md` path in the installed Firstmate checkout, which workers can read. The brief includes the batching rule: a feature branch built from several slices gets one validation run. It also tells agents in the Crewship repo to query past runs with `bun tools/runs-tui/runs-tui.ts --json --all`, and tells every agent to run [`board-phone-fit`](#board-phone-fit) before it sends a board link.

## Lavish board server

One user unit, `lavish-axi-server.service` on port 4387 (`LAVISH_AXI_PORT`), is the only Lavish server on a host.
`lavish-axi` starts a detached server of its own when none answers and replaces one that is older than itself.
That server has no `LAVISH_AXI_ALLOWED_HOSTS`, so tailnet links return 403, and it holds the port so the unit fails with `EADDRINUSE`.
`~/.local/bin/lavish-board <lavish-axi arguments>` (the `agents` role) first makes the unit the port owner: it stops a server the unit does not own, and restarts the unit when nothing answers or it is older than the CLI.
It then runs `lavish-axi`.
When the unit cannot serve, it exits 1 and never lets `lavish-axi` start a server.
`server`, `stop` and `--version` pass through.
Put it ahead of the real CLI on `PATH` under the name `lavish-axi` to cover every caller (set `LAVISH_AXI_BIN` to the real CLI, else the next `lavish-axi` on `PATH` is used).
The unit itself is not installed by Crewship; `LAVISH_UNIT` names it if it differs.

## Board phone fit

`~/.local/bin/board-phone-fit BOARD.html` (the `agents` role) loads the board in a 390x844 frame in headless Chrome.
It prints one line per failure with its CSS selector and exits 1 on horizontal overflow, visible text under 14 px (SVG text at its drawn size), a `flex` or `grid` row that the shared CSS stacks but that shows two or more children side by side, each at least 120 px wide and under half the phone width (`columns not stacked`), or a missing `width=device-width` viewport meta.
It prints `fits 390x844` and exits 0 when the board fits.
`board-phone-fit --css` prints the shared mobile CSS: wrapped `pre` and `code`, media and tables at most 100% wide, and one column under 600 px for every grid and for flex rows of two or more block children (`div`, `section`, `article`, `aside`, `ul`, `ol`, `table`, `pre`, `figure`).
It does not stack a grid or flex row in `nav`, or a row with a `button`, `a`, `.pill`, `.chip` or `.tag` child.
CSS cannot tell an `inline-flex` row from a `flex` row, so give a row that must stay side by side the class `no-stack`.
It does not raise small text: the check fails text under 14 px, and the board author sets that text to 14 px or larger.
Paste it at the end of the board's `<style>`, and make a wide diagram fit with a narrower `viewBox` or stacked parts.
The `board-phone-fit` rule (it fires when an agent opens a board with `lavish-axi` or `lavish-board`), the `tooling-conventions` and `pr-preview` skills, and the brief include tell agents to run it before they send a link.

## Chat archive

`~/.local/bin/mate-archive` (the `agents` role) indexes the omp session files in `~/.omp/agent/sessions` into a SQLite FTS5 database at `~/.local/share/crewship/mate-archive/archive.db` (mode 600), so an agent can look up detail that a compact removed from its context without any change to the live prompt. Each run reads only the new lines of each file. `mate-archive search QUERY [--session S] [--since D] [--limit N]` prints ranked snippets with the session id and turn number, and `mate-archive zoom SESSION TURN [--before N --after N]` prints the full turns around a hit. The index holds user and assistant text, tool calls (cut to 2000 characters) and tool results (cut to 4000), not thinking; a line that looks like a key, token or password, and every line of a private-key block, is replaced by `[secret line masked]`. The public `mate-archive` skill tells agents to search, then zoom. `MATE_ARCHIVE_SESSIONS` and `MATE_ARCHIVE_DB` override the two paths.

## Skills

Crewship keeps skills, not personal notes, in `blueprint/skills/`. `CLAUDE.md` and `AGENTS.md` stay free of personal content.

- `blueprint/skills/public/<name>/SKILL.md`, with any helper files beside it: skills that ship with Crewship. A folder with no `SKILL.md` of its own is a group of skills, `<group>/<name>/SKILL.md`, that can share files kept once in the group folder.
- `blueprint/skills/private/<name>/SKILL.md`: skills that stay on the host. Git ignores this folder except its README, and Docker builds leave it out. On a Nix-managed host, put new private skills and rules in `~/.local/share/crewship/skills-repo/blueprint/{skills,rules}/private/` (a checkout's `blueprint/skills/private/` is not read there; the first Nix switch seeds this folder from existing hand-placed items).

The public skills and the public rules are opt-in. Set `profiles.public_skills: true` in `.local/host.yml` to install them. With `false`, apply installs none of the public skills and rules. With no key, apply installs them only on a host that already has them, so an update never takes them away. Turning the key off stops updates and deletes nothing: delete a skill from `~/.omp/agent/skills/` and `~/.claude/skills/` by hand to remove it. Private skills and private rules always install.

Every apply copies each skill to `~/.omp/agent/skills/<name>/` and `~/.claude/skills/<name>/` with [`scripts/skills.py`](../scripts/skills.py). A group is copied whole, with its symlinks, to `<group>/`, and each skill in it gets the link `<name>` to `<group>/<name>`, so omp and Claude Code find it under its own name and its shared files stay one copy. A private skill wins over a public skill with the same name. A private group or skill with the name of a public group replaces that whole group, so the public skills in it do not install. The installer records the names it installed in `~/.local/share/crewship/skills.json`. It rewrites only those skills, and removes one when its source leaves `blueprint/skills/`. A skill directory that the manifest does not list belongs to the operator: the installer never replaces or removes it and reports it under `skipped`. An unchanged apply changes nothing.

To fill `blueprint/skills/private/` on every host from one private source, set `skills.private_source` in `.local/host.yml` ([The host config](configuration.md#the-host-config)). It is an absolute local directory or a git URL (`https://`, `ssh://`, `file://` or `user@host:path`), with an optional `skills.private_ref` that applies only to a git URL; validation rejects it beside a local directory. Each skill in the source is a top-level `<name>/SKILL.md` or, as in the public tree, a skill in a group, `<group>/<name>/SKILL.md`. Two skills with the same name in one tree stop the install with an error. Before the install, apply fetches a git source into `~/.cache/crewship/private-skills/` and copies its skills into `blueprint/skills/private/`. A git fetch signs in with the account's own git or GitHub login (for example `gh auth setup-git`), never with the config file, so the schema rejects an `https://` URL that holds a user name or token. The same manifest, under `blueprint/skills/private`, records the filled skills: a skill that leaves the source leaves `blueprint/skills/private/`, and a private skill put there by hand is never replaced. Without the setting, apply fetches nothing. Removing the setting and applying removes the skills an earlier fill added, from `blueprint/skills/private/` and from both install folders, and leaves private skills put there by hand.

The skills in `UPSTREAM` in `scripts/skills.py` install on every apply, whatever `profiles.public_skills` says: they are public repos, fetched at the newest default-branch commit (never pinned) into `~/.cache/crewship/upstream-skills/`. Today those are [`vision`](https://github.com/kunchenguid/vision) (drafts a `VISION.md` from a repo's history; run `/vision` inside a repository) and [`security-audit`](https://github.com/cloudflare/security-audit-skill) (Cloudflare's security review and audit workflow). Each installed skill holds `.crewship-source` with the repo URL and commit SHA, and the installer prints the SHAs under `upstream`. A private skill of the same name wins. Apply needs GitHub access for them and fails when the fetch fails. `--no-upstream` skips the fetch and keeps the copies an earlier apply installed.

## Rules

Crewship ships general omp rules, including Time Traveling Stream Rules (TTSR), in `blueprint/rules/`. Each rule is one Markdown file in omp's rule format: YAML frontmatter (`description`, and `alwaysApply`, or a TTSR `condition` and `scope`) and a body.

- `blueprint/rules/public/<name>.md`: rules that ship with Crewship. Keep them general: no personal paths, host names, user names, emails, accounts, or project names. `tests/test_skills.py` scans them for these markers.
- `blueprint/rules/private/<name>.md`: rules that stay on the host. Git ignores this folder except its README, and Docker builds leave it out.

When `profiles.public_skills` is on, every apply copies each rule to `~/.omp/agent/rules/<name>.md` with the skills installer, [`scripts/skills.py`](../scripts/skills.py). A private rule wins over a public rule with the same name. The installer records the rules it installed in the same manifest as the skills, and treats them the same way: it rewrites or removes only those rules, a rule file that the manifest does not list belongs to the operator, and an unchanged apply changes nothing.

Apply installs `drive-the-browser-yourself.md` and `fleet-browser-default-tier.md` only when `profiles.fleet_browsers` or `profiles.fleet_guards` enables the browser ladder.
Without the ladder, apply passes `--skip-rule` for both names to the installer.
This excludes both public and private copies from installation and removes earlier manifest-owned copies from omp's rules folder.
Files added by hand remain unchanged.
The other rules install with the `agents` profile.

The same `skills.private_source` fills `blueprint/rules/private/` from the source's `rules/` folder (`rules/<name>.md`).
The manifest records these files under `blueprint/rules/private`; it never replaces private rules added by hand.
If a rule leaves the source or you remove the setting, apply removes its manifest-owned private copy.
Apply then installs the public rule of the same name, if one exists and is not excluded by `--skip-rule`.
Otherwise, apply removes the manifest-owned installed rule.

## Global instructions

[`blueprint/config/AGENTS.md`](../blueprint/config/AGENTS.md) holds the generic working rules; see that file for skill, review, and search guidance.
The global instructions are opt-in.
`profiles.agent_instructions: true` turns them on; `false` turns them off.
With no key, apply installs them only on a host with the manifest below or a file containing a Crewship block.
Turning them off deletes nothing.

[`scripts/instructions.py`](../scripts/instructions.py) writes the text to `~/.claude/CLAUDE.md` (Claude Code) and `~/.codex/AGENTS.md` (Codex, which has no import). When `~/.claude/RTK.md` exists, the Claude Code file also gets the `@RTK.md` import. omp's own `~/.omp/agent/AGENTS.md` shadows `~/.claude/CLAUDE.md`, so that file is the single line `@~/.claude/CLAUDE.md`.

`instructions_mode` says what happens to a target file that already exists. A missing file is always written.

| Mode | Existing file |
| --- | --- |
| `append` (default) | One block between `<!-- crewship:begin -->` and `<!-- crewship:end -->` goes at the end. A re-run replaces that block in place and never adds a second. Text outside the markers stays. A file with only one marker is left alone and reported. |
| `overwrite` | The file moves to `<file>.<UTC time>.bak` in the same folder, then the text is written. The apply prints the backup paths. |
| `skip` | The file stays as it is. |

The installer records the SHA-256 of each whole file it wrote in `~/.local/share/crewship/instructions.json`. A file that still matches is Crewship's own, so `overwrite` replaces it without a backup and `append` turns it into a block. An unchanged apply changes nothing.

## Updating an existing host

Because the seed is first-write-only, an edit to `blueprint/config/omp.yml` never reaches a host that already has `~/.omp/agent/config.yml`, except the two keys [Status line icons](#status-line-icons) needs. To update one:

1. Compare the two files:

   ```bash
   diff ~/.omp/agent/config.yml blueprint/config/omp.yml
   ```

2. Merge the changes you want into `~/.omp/agent/config.yml` by hand, or use `/settings` and `/model` in a session.

3. To let the Crewship Rex sidebar extension own the root OSC 7501 record, turn off omp's own root record and start a new interactive omp session:

   ```bash
   omp config set terminal.programStatus false
   ```

To upgrade omp itself, update Crewship (the bump-nix-pins job moves the omp pin in `nix/pkgs/pins.json`), then run `./ship.sh switch`: it links the pinned omp into `~/.local/bin/omp`.
