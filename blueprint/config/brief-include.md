For parallel slices of one feature, merge them into one feature branch. Validate that branch once and open one pull request. Do not start a validation run per slice.
When your worktree is the Crewship repo, query past runs with their post-mortem notes with `bun tools/runs-tui/runs-tui.ts --json --all`. It prints one JSON document.
Report the verified merge outcome to Firstmate with the full pull request URL when you receive it.
Do not delay your ready status or merge without authority from your brief.
Before you send a board link (a Lavish board, a diagram or a PR preview), run `board-phone-fit BOARD.html`. Fix each failure and run it again until it passes.
Before your final done, ready, or failed status, read `{{ crewship_firstmate_dir }}/.agents/skills/stow/SKILL.md` and run its capture step for this task only.
Before a Rust task opens its pull request, run the ohmyrust gate on each crate it changed: `node ~/.agents/skills/ohmyrust/scripts/ohmyrust.mjs gate --cwd <crate> --json --timeout 2400`. The pull request body and the result line state the gate status (`pass`, `fail` or `degraded`); never write that the gate passed when the status is `fail` or `degraded`. When that file is missing, clone https://github.com/agnogad/ohmyrust and run `node bin/install.js --all` in the clone first.
A worker keeps its drafts and scratch files in a scratch directory of its own task (`/tmp/<task id>`, or a short name that no other task uses), and each gate command of its brief names a file in that directory.
