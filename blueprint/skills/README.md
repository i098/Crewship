# Crewship skills

This folder holds every skill that Crewship installs for omp and Claude Code. The folder of record is `blueprint/skills/public`: a skill that ships with Crewship lives there. A skill that stays on one host lives in `private/` (see [private/README.md](private/README.md)). See [docs/omp.md](../../docs/omp.md#skills) for how apply installs skills.

## Where a new skill goes

- A skill that ships with Crewship: `public/<name>/SKILL.md`, with any helper files beside it.
- A skill that stays on one host: `private/<name>/SKILL.md`. Git ignores everything in `private/` except its README.
- A group of skills that share files: `public/<group>/<name>/SKILL.md` (or `private/<group>/<name>/SKILL.md` for a host-only group), with the shared file once in the group folder.

## Naming and categories

- Name the skill folder in lowercase kebab-case: words joined with hyphens, no spaces or underscores (examples: `clean-code-comments`, `app-dashboard`).
- Give each skill its own folder, with `SKILL.md` at its root.
- Use a group only for two or more skills that share a file. Do not nest groups deeper than one level.

## Before you add a skill

1. Search `public/` and `private/` for a skill with the same name or scope. If one exists, extend it. Merge, do not duplicate.
2. If an existing skill overlaps your new work, fold the change into it instead of adding a sibling.
3. Two skills with the same name in one tree stop the install with an error. A duplicate always fails.

## Description rule

Write `description` in the frontmatter of `SKILL.md` as one short sentence that starts with the trigger: "Use when ..." or "Use for ...". State when an agent should load the skill, and name what it is not for when that is ambiguous.

## Layout

- `public/` — skills that ship with Crewship (the folder of record).
- `private/` — host-only skills; a private skill wins over a public skill with the same name.
- `public/README.md` — the catalog of public skills.
- Group folders nest inside `public/` or `private/`; do not create one at this folder's root.
