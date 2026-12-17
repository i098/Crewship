This pull request carries 2 approved changes as one batch. Each merges as its own commit, in this order:

- test(install): stub the package tools in every installer case
- fix(firstmate): refit the patch layer to upstream main 901ede9d

# test\(install\): stub the package tools in every installer case

## Why

The release installer tests must pass on NixOS hosts, which have no Debian package database, and must never install a package on the host that runs them\.

## What changed

- This changes only how the project is checked; the installer itself is the same\.
- Every installer case brings its own package query, sudo and apt\-get, as only the package lock case did before\.
- Outside the lock case, the test now fails if the installer calls apt\-get\.

## Before and after

**Before:** Without the Debian package tools, 13 of the 14 installer cases failed before the first download\.

**After:** Without those tools all 14 cases pass, and all 14 still pass on Ubuntu\.

Nothing on screen changes: this is a test change\.

## Checked

- [x] Installer cases with the package query, apt\-get and sudo absent, as on NixOS: 13 failed and 1 passed before; 14 passed after
- [x] Installer cases on Ubuntu 26\.04: 14 passed before and after
- [x] Installer broken on purpose to always install packages: The 13 cases outside the lock case failed, as they should
- [x] Installer broken on purpose to stop waiting for the package lock: The lock case failed, as it should
- [x] The edited test ten times in a row: 14 passed each time, no retries
- [x] Tests the change touches, lint, changelog and Ansible syntax: 51 tests passed; the other checks are clean

<details>
<summary>How it was checked</summary>

Formal verification: no rule\. This change only gives a test its own stand\-ins for the package tools; it makes or changes no rule that must hold in every case\.

pytest tests\/test\_release\_channels\.py::test\_bootstrap\_runs\_only\_the\_selected\_checked\_installer, with the normal PATH and with a PATH that leaves out dpkg\*, apt\* and sudo

pytest \-n 2 \-\-dist worksteal \(changed tests\); ruff check \.; towncrier check; ansible\-playbook \-\-syntax\-check

**Pull request checklist**

Closes \#1817

\- \[x\] One concern in this PR\.

\- \[x\] The title uses the commit format, for example \`fix\(provisions\): check the digest before install\`\.

\- \[x\] Tests pass \(\`uv run pytest\`\)\.

\- \[x\] Lint clean \(\`uv run ruff check\`\)\.

\- \[x\] Ansible syntax clean \(\`\-\-syntax\-check\`\)\.

\- \[ \] Idempotent: \`launch\` → \`launch\` = \`changed=0\` on the second run\. Not applicable: only a test changed\.

\- \[x\] A changelog fragment, \`changelog\.d\/&lt;issue&gt;\.&lt;type&gt;\.md\` \(not a \`CHANGELOG\.md\` edit\), or the \`no changelog\` label\.

\- \[x\] \`\/no\-mistakes\` run on the branch, or left for a maintainer to run\.

</details>

### Risk

Risk: low in every dimension\.

<details>
<summary>Full risk assessment</summary>

| Dimension | Level | Why |
| --- | --- | --- |
| Blast radius | low | One test file, one line link in a document and a changelog fragment\. |
| Behavior | low | The installer and everything people run stay the same\. |
| Undo | low | One commit to revert\. |
| Evidence | low | The failure was reproduced, fixed and checked with two deliberate breaks\. |
| Sensitivity | low | It handles no secrets and removes a way for the test to install packages for real\. |
| Novelty | low | It reuses the stand\-ins the lock case already had\. |
| Dependencies | low | No dependency changes\. |

</details>

<details>
<summary>Not done</summary>

A run on a real NixOS host; the check here left the Debian tools out on Ubuntu instead\.

</details>

# fix\(firstmate\): refit the patch layer to upstream main 901ede9d

## Why

The Firstmate patch layer stopped applying to upstream Firstmate main at 901ede9d, 49 commits past the verified revision, so a fresh install fell back to the old revision\.

## What changed

- The patch layer applies again to upstream Firstmate main at 901ede9d\.
- With fast watcher wake turned on, a doorbell and a queued captain inbox note both end the watcher's idle wait\.
- Firstmate installs and the verified fallback move to 901ede9d\.

## Before and after

**Before:** The layer check on a fresh clone of upstream main stopped at patch 0002 with a conflict in bin\/fm\-watch\.sh\.

**After:** The layer check on a fresh clone of upstream main applies all 22 patches, and the 14 Firstmate patch test files pass \(112 tests\)\.

This change has no screen: it changes the patches applied to the Firstmate scripts and the pinned Firstmate revision\.

## Checked

- [x] scripts\/firstmate\-patch\-layer\.sh check on a fresh clone of upstream main 901ede9d: 22 patches applied, exit 0
- [x] FIRSTMATE\_TEST\_SOURCE=&lt;fresh clone&gt; uv run pytest on test\_firstmate\_patches\.py and every test\_firstmate\_\*\_patch\.py, one fresh clone per file: 14 files, 112 tests passed; test\_firstmate\_patches\.py split into 10 groups, each on its own fresh clone
- [x] nix build \.\#firstmate: archive hash matched and the layer applied in the build
- [x] tests\/fm\-watch\-queue\-wait\.test\.sh with the doorbell slice removed, then with the rung flag restore removed: fails with 'doorbell did not end the wait' and 'earlier doorbell wake was lost'; passes 10 of 10 with the change
- [x] Firstmate fm\-watch and fm\-board shell tests on the layered tree compared with the old layer on the old revision: no new failures; fm\-watch\-arm, fm\-watcher\-lock and fm\-watch\-recovery\-loop already failed with the old layer

<details>
<summary>How it was checked</summary>

Formal verification: no rule\. The change ports existing patches to new upstream code and moves a pin; it adds or changes no rule that must hold in every case\.

Rebased the 22\-commit layer from abb3b57b onto 901ede9d and resolved the 0002 conflict with doorbell\_sleep and the 0004 docs conflict\.

Confirmed the layer check tree equals the rebased layer tree\.

Reviewed the 49 upstream commits for risky behavior before adopting them; no network, credential or deletion concerns found\.

**Pull request checklist**

Refs \#1525: installed Firstmate homes still need this patch layer deployed and tested live after the merge\.

\- \[x\] One concern in this PR\.

\- \[x\] The title uses the commit format, for example \`fix\(provisions\): check the digest before install\`\.

\- \[x\] Tests pass \(\`uv run pytest\`\)\.

\- \[x\] Lint clean \(\`uv run ruff check\`\)\.

\- \[ \] Ansible syntax clean \(\`\-\-syntax\-check\`\)\. Not applicable: no Ansible files changed\.

\- \[ \] Idempotent: \`launch\` → \`launch\` = \`changed=0\` on the second run\. Not applicable: no provisioning task changed, only Firstmate patches and a version pin\.

\- \[x\] A changelog fragment, \`changelog\.d\/&lt;issue&gt;\.&lt;type&gt;\.md\` \(not a \`CHANGELOG\.md\` edit\), or the \`no changelog\` label\.

\- \[x\] \`\/no\-mistakes\` run on the branch, or left for a maintainer to run\.

</details>

### Risk

Risk above low: Blast radius, medium — Every Firstmate home moves to 49 newer upstream commits\.; Dependencies, medium — Adopts upstream Firstmate changes, mostly opt\-in\.

<details>
<summary>Full risk assessment</summary>

| Dimension | Level | Why |
| --- | --- | --- |
| Blast radius | medium | Every Firstmate home moves to 49 newer upstream commits\. |
| Behavior | low | Unchanged with fast wake off; with it on, a doorbell now ends the wait as upstream intends\. |
| Undo | low | Reverting the commit moves the pin and patches back\. |
| Evidence | low | Layer check, patch tests and a nix build ran on the new revision\. |
| Sensitivity | low | No credentials or network behavior change\. |
| Novelty | low | Same refresh procedure as the previous layer update\. |
| Dependencies | medium | Adopts upstream Firstmate changes, mostly opt\-in\. |

</details>

<details>
<summary>Not done</summary>

Upstream's new fm\-watch\-fast\-wake\.test\.sh expects a rearm\-resurface wake where patch 0001 surfaces the captain inbox note itself; this is the patch's intended behavior, and that upstream test is not run by this project\.

</details>
