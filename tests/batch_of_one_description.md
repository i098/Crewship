Refs #594: the retired service no longer supports single-key reads or writes, and the public About page still needs a separate correction.

## Summary

Remove the retired Cloudflare Worker that served shared keys, along with its three commands.

## What changed and why

- Remove the Worker source, upload and fetch scripts, obsolete test and lint entry so a checkout cannot rebuild the service.
- Remove setup instructions and the diagram connection. Keep GitHub App documentation and local readers intact.

## Test evidence

`git grep -ilE 'fleet-secrets|stow-secrets|put-secret|fetch-secrets'` found only the changelog and removal fragment.
`uv run ruff check .` and the Ansible playbook syntax check passed.
`uv run pytest -q tests/test_{readme,harbor_build,harbor_scene,changelog}.py` passed all 24 tests.
The local `scripts/test-affected` run had 653 failures and 240 errors. All six sampled failures reproduced on unchanged main: three Bun install failures, two missing sandbox identity records and one missing time zone. CI covers the rest.

## Review evidence

Review plan: check the removed commands, compare both README diagrams and confirm the remaining GitHub App instructions do not depend on the Worker.
Both rendered diagrams now show the local secrets file without a Cloudflare connection.

## Checklist

- [x] One concern in this PR.
- [x] The title uses the commit format, for example `fix(provisions): check the digest before install`.
- [ ] Tests pass (`uv run pytest`). Not applicable: the full suite runs in CI. The local full run failed; see test evidence for scope and comparison.
- [x] Lint clean (`uv run ruff check`).
- [x] Ansible syntax clean (`--syntax-check`).
- [ ] Idempotent: `launch` → `launch` = `changed=0` on the second run. Not applicable: no provisioning change.
- [x] A changelog fragment, `changelog.d/<issue>.<type>.md` (not a `CHANGELOG.md` edit), or the `no changelog` label.
- [x] `/no-mistakes` run on the branch, or left for a maintainer to run. Left for a maintainer.


## Why

A retired Cloudflare Worker could still be rebuilt to serve shared credentials\.

## What changed

- Removed the Worker and its three obsolete commands\.
- Updated setup guides and diagrams without changing local credential readers\.

## Before and after

**Before:** The checkout included one Worker and three scripts for publishing or fetching keys\.

**After:** The checkout contains none of those four components, and the diagrams no longer show a Worker connection\.

### README server diagram, light theme

<table><tr><th>Before</th><th>After</th></tr><tr><td width="50%">

<a href="https://github.com/user-attachments/assets/8a37a6f8-67a8-4566-ab65-f6ce0b720d6b"><img src="https://github.com/user-attachments/assets/8a37a6f8-67a8-4566-ab65-f6ce0b720d6b" alt="A dashed arrow connects the local secrets file to a Cloudflare Worker on the right." width="320"></a>

</td><td width="50%">

<a href="https://github.com/user-attachments/assets/094fb8b7-459b-450d-b19a-b42065043f22"><img src="https://github.com/user-attachments/assets/094fb8b7-459b-450d-b19a-b42065043f22" alt="The secrets file stays inside the server with no external Worker or arrow." width="320"></a>

</td></tr></table>

### README server diagram, dark theme

<table><tr><th>Before</th><th>After</th></tr><tr><td width="50%">

<a href="https://github.com/user-attachments/assets/1715e93f-a0da-4e3f-8ad1-9254534f04e6"><img src="https://github.com/user-attachments/assets/1715e93f-a0da-4e3f-8ad1-9254534f04e6" alt="A dashed arrow connects the local secrets file to a Cloudflare Worker on the right." width="320"></a>

</td><td width="50%">

<a href="https://github.com/user-attachments/assets/0a60030f-5429-4edc-8eaa-546ccb7b1f76"><img src="https://github.com/user-attachments/assets/0a60030f-5429-4edc-8eaa-546ccb7b1f76" alt="The secrets file stays inside the server with no external Worker or arrow." width="320"></a>

</td></tr></table>

## Checked

- [x] Repository search: All four names appear only in changelog history\.
- [x] Ruff and Ansible syntax: Both passed\.
- [x] Focused tests: All 24 focused tests passed\. Six sampled failures also reproduced on unchanged main\.

<details>
<summary>How it was checked</summary>

Formal verification: no rule\. Deleting an inactive service introduces no new rule or change to a surviving rule\.

Checked command and source absence, rendered both diagram themes and ran the documentation and changelog tests\.

**Pull request checklist**

Refs \#594: the retired service no longer supports single\-key reads or writes, and the public About page still needs a separate correction\.

\- \[x\] One concern in this PR\.

\- \[x\] The title uses the commit format, for example \`fix\(provisions\): check the digest before install\`\.

\- \[ \] Tests pass \(\`uv run pytest\`\)\. Not applicable: the full suite runs in CI\. The local full run failed; see test evidence for scope and comparison\.

\- \[x\] Lint clean \(\`uv run ruff check\`\)\.

\- \[x\] Ansible syntax clean \(\`\-\-syntax\-check\`\)\.

\- \[ \] Idempotent: \`launch\` → \`launch\` = \`changed=0\` on the second run\. Not applicable: no provisioning change\.

\- \[x\] A changelog fragment, \`changelog\.d\/&lt;issue&gt;\.&lt;type&gt;\.md\` \(not a \`CHANGELOG\.md\` edit\), or the \`no changelog\` label\.

\- \[x\] \`\/no\-mistakes\` run on the branch, or left for a maintainer to run\. Left for a maintainer\.

</details>

### Risk

Risk above low: Evidence, medium — The focused tests cover the documentation, but the full local suite failed\.

<details>
<summary>Full risk assessment</summary>

| Dimension | Level | Why |
| --- | --- | --- |
| Blast radius | low | Only the retired key service and its instructions change\. |
| Behavior | low | The three removed commands already lacked a live service\. |
| Undo | low | Reverting the merge restores source only, not the retired service\. |
| Evidence | medium | The focused tests cover the documentation, but the full local suite failed\. |
| Sensitivity | low | No credential access or deployment is needed\. |
| Novelty | low | This removes code rather than adding a replacement\. |
| Dependencies | low | No dependency changes\. |

</details>

<details>
<summary>Not done</summary>

The full local run had 653 failures and 240 errors\. CI covers the remaining tests\.

The public About page still describes the retired service; a separate correction is pending\.

</details>
