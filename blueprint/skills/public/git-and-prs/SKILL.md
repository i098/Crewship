---
name: git-and-prs
description: Use before writing a commit message, editing a CHANGELOG or generated file, or opening, sizing, or splitting a pull request. Requires ponytail-review on every PR diff.
---

# Commits

- When writing commit messages, NEVER auto-add your agent name as co-author.
- Never manually modify CHANGELOG.md files or any files that are marked as auto-generated.

# Pull request size

There is no line cap. A number was the wrong gate: it passed bloated 400-line PRs and blocked lean 700-line ones.

The real question is whether the diff contains anything that should not exist. Ask ponytail, not a counter.

Before opening any PR, run the ponytail review on the diff:

```
ponytail-review                      # uncommitted work
ponytail-review origin/main          # this branch against a base
git diff main... | ponytail-review --stdin
```

- It names what to cut: reinvented stdlib, unneeded dependencies, speculative abstractions, dead flexibility.
- Apply findings from exactly one review round; read the installed wrapper's exit-code contract with `ponytail-review --help`.

Use `ponytail-review`, not the `/ponytail-review` slash command: the slash command is a Claude plugin and is unavailable under other harnesses, so workers on pi could not run it. The wrapper builds its prompt from the plugin's own files, so it is the same review from anywhere.

The wrapper runs the review with omp. When omp is missing or has no model sign-in, it runs the same prompt with `claude -p`; `PONYTAIL_REVIEW_AGENT=omp` or `=claude` picks one.

A large lean diff is fine. A small bloated one is not.

When `ship-gate` stops a `gh pr` command, run `ship-gate run <base>`, then write the lines that `ship-gate --help` lists. It reviews each head commit that you ship. That is the one exception to the single review round. Answer a repeated finding in the record.

## Splitting

Split when the change has genuinely independent seams, not because a total looked big.
Split along seams that stand up on their own: contracts and types first, then implementation, then callers, then docs.
A split that leaves an intermediate PR broken or untested is not a split - rework the seam instead.

## What a reviewer needs said

State these in the PR body, because they change how the diff should be read:

- A pure move or rename with no content change - say so explicitly so it is not read line by line.
- A merge commit reconciling upstream history - reviewed by provenance, not by line.
- Generated artifacts and lockfiles - name them so they are skipped.
- A ponytail finding deliberately NOT cut - name it and say why it earns its place.

Never ship a diff you have not put through ponytail, and never pad the "skip this" list to make a diff look leaner than it is.

# Evidence and intent

Runtime tokens, socket paths and paths outside the home folder never go into `--intent`, a verification plan, or gate evidence.
Examples are a channel token, a `/run/user/<uid>/...` socket, and a worktree, data-disk or scratch path.
The no-mistakes PR step removes only home-folder paths, so it publishes the rest in the PR body.
Write placeholders such as `<token>` and `<worktree>`, and filter process lists and socket tables before you quote them.
