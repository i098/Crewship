---
name: tooling-conventions
description: Use when installing dependencies, picking a package manager, or choosing a tool for GitHub, visual plans, pushing, herdr, no-mistakes, skill installs, or caveman/ponytail modes. Use bun for JS packages.
---

# Package manager

- Use bun, not pnpm, npm, or yarn. If a repo has only `package-lock.json`, `pnpm-lock.yaml`, or `yarn.lock`, run `bun install` to generate `bun.lock` and remove the old lockfile rather than falling back to another manager.

# On-demand tooling (details live in skills and hooks - do not preload)

- Cross-chat coordination: where a SessionStart hook creates the repo's herdr workspace and this session's pane (ids appear in context as "herdr: workspace=... own_pane=..."), the herdr skill has the peer/messaging API. Never launch the herdr TUI.
- Visual plans/reports: lavish skill. Build an HTML artifact, open with the installed `lavish-board <file>`, user annotates in browser, collect feedback via `lavish-board poll`. `lavish-board` runs `lavish-axi` only after the managed `lavish-axi-server.service` owns the board port; never run `lavish-axi` bare (it can start a second server) and never through npx or bunx. Plans still show current state AND the planned change. Phone fit: paste `board-phone-fit --css` at the end of the board's `<style>`, then run `board-phone-fit <file>`, fix and rerun until it passes, then send the link.
- Answered Lavish board (`lavish-board poll` returns the answers): turn the answers into a one-shot task list, then work it to done. Per answer run `tasks-axi add <id> "<title>" --kind ship --repo <name> --body "<answer>"` (`--blocked-by <id>` for order, `--start` for the first task). Then run `tasks-axi ready`, `tasks-axi start <id>` (only for ready tasks), `tasks-axi done <id> --pr <canonical PR URL>` (use `--report <path>` or `--note` when no PR exists) until both `tasks-axi list --state queued` and `tasks-axi list --state in_flight` are empty.
- GitHub ops: gh-axi skill (`bunx gh-axi`) over raw `gh` or GitHub MCP.
- Pushing work: in repos with a no-mistakes gate, `git push no-mistakes` instead of origin; one-time `no-mistakes init` per repo sets it up.
- New agent skills: scan with `skillspector scan <skill-dir> --no-llm` BEFORE installing. Scan the installable skill dir, not the whole repo (repo-wide scans false-positive on test fixtures).
- Caveman governs prose, ponytail governs code. Orthogonal modes, banners injected at SessionStart; setting one never changes the other.

# Delivery tooling

- Use `gh-axi` for GitHub operations, Graphify for repository maps, Lavish for rich review surfaces, and `no-mistakes` for full delivery pipelines when its branch, commit, push, and PR workflow is authorized.
- Run `no-mistakes` pipelines in the background and monitor with `no-mistakes axi status`; do not block on sleep or polling loops.
- Prefer one bounded blocking wait over sleep-poll loops: use `timeout <secs> gh pr checks --watch` for PR checks, `wait "$pid"` for a child process, `flock -w <secs>` for a lock slot, or `timeout <secs> inotifywait` for a file event.
- Auto-fix no-mistakes review findings by default; still escalate findings that change user intent, scope, or destructive behavior.
- Let Headroom and Herdr hooks manage their own session setup when installed.
