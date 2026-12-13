# usage-tui

Terminal view of token usage and cost from omp's local stats store (`~/.omp/stats.db`, read-only).
It shows input, output and cache tokens as graphs, with today and month cost.
The background is transparent; colors come from `../tui-theme/theme.ts`.

```bash
bun install
bun usage-tui.ts
```

A quota panel shows how much is left per account and window (percent left, reset time) for Claude and Codex from `omp usage --json`, GLM from the Z.ai quota endpoint, Mercury tokens per key against 100M counted from omp session files, and the DeepSeek reseller plan quota from the reseller's quotaMe call.
A window the source does not report shows "not reported"; a source that cannot be read shows one "unavailable" note with the reason. The `deepseek <plan>` rows (plan name shortened, for example `deepseek max`) appear only when the fleet cookie jar (`~/.fleet-browser/cookies.json`) holds a deepseekv4pro.com session; a DeepSeek key alone lists DeepSeek with no quota source. The rows, one 5h and 7d pair per plan, show 5h and 7d percent left and reset time from the reseller's quotaMe call: read over HTTP through `api-anything` with its saved login, which is renewed from the jar when it expires. A plan whose status is not available/active shows that status as the row note; a signed-in account with no plans shows one `deepseek plans` row noted "no plans". When the call fails the row shows n/a with the reason. The TUI never opens a browser. Row names longer than the account column are cut with an ellipsis so every bar starts in the same column.
The quota sources are read at most once per 60 seconds. A DeepSeek quota result, success or failure, is held for 10 minutes.
Reseller plan sources share one template, `resellers.ts`. Each entry names the site, the plan-list operation, the answer's field names, the window keys and the row labels. To add a reseller, add one entry; `quota.ts` and `usage-tui-detect` read every entry through the same code. The fixture and snapshot key is `resellers.<id>` with `value` or `error`.
Provider sources share one template, `PROVIDERS` in `quota.ts`. Each entry names the input field, the omp auth provider labels, the windows every account should report, and the parser and loader. `buildRows` and `loadQuota` read every entry through the same code. A new provider source adds no branch there: it needs its entry, its two `QuotaInput` fields, and its row in `KNOWN` in `detect.ts` (and in `ENV_KEYS` when an environment variable shows it).
A `github` row shows the core and graphql API requests left from `gh api rate_limit`, with the reset time. The call does not count against the limit, and GitHub sends no ETag for it, so no conditional request is made. Without `gh` on the host there is no row.
A GitHub App helper can write the top API caller as one line to `~/.local/state/crewship/github-top-caller.txt`; that line shows as a `top` row.
`bun usage-tui.ts --once` prints the quota rows as text; add `--fixture file.json` to read recorded inputs instead. Run `bun test` for the tests.

## Provider list

When `PI_CODING_AGENT_DIR` selects a custom OMP profile, detection reads its database and model file and keeps `usage-providers.json` in that directory.
The quota loader uses the same profile for OMP sessions and account data.
The recent-activity index remains at `~/.omp/stats.db`, matching OMP's config root.
The first Mercury scan rebuilds offsets from the selected profile's sessions and stores them in its own `mercury-state.json`.
Explicit `OMP_AGENT_DB` and `USAGE_TUI_PROVIDERS` paths still take priority.

`usage-tui-detect` finds which subscriptions and accounts this host has and writes `~/.config/crewship/usage-providers.json` (override with `USAGE_TUI_PROVIDERS`). It reads provider names and account counts only: omp auth providers from `~/.omp/agent/agent.db`, the Codex CLI login, a `zai-glm` provider in `models.yml`, `rtk` when `rtk gain` runs (its row shows the tokens saved, from `rtk gain -f json`), and the variables `INCEPTION_API_KEY(S)`, `DEEPSEEK_API_KEY`, `ZAI_API_KEY` or `GLM_API_KEY` by name. It never reads or stores a key, token or email. The TUI reads that file and shows quota rows only for the sources it lists; a provider with no quota source gets a row that says so. A Codex CLI login with no omp account, or a DeepSeek key alone, has no quota source. The DeepSeek reseller source needs a deepseekv4pro.com cookie in the fleet jar; only its presence is checked. Without the file the TUI detects on each load and skips the `rtk` probe. Setup (`launch`) runs it once; run `usage-tui-detect --print` after you add or remove an account to detect again. It prints `changed` or `unchanged`, and `--check` writes nothing.
A detected provider gets a row only when it has an account in use and some use in omp's stats store in the last 7 days. The `claude`, `codex`, `deepseek`, `mercury` and `glm` rows always show, and so does `rtk`, which has no key. When the stats store cannot be read, no provider is hidden.

## Snapshot

After each quota refresh the TUI writes the loaded quota input to `~/.local/state/usage-tui/snapshot.json` (override with `USAGE_SNAPSHOT`), by temporary file and rename, with mode 600. Each omp report keeps only `provider` and `limits`, so no email or account id reaches the file. A failed write shows as `Snapshot: <message>` on the error line. `../usage-notify` watches that file.
