# system-manager patches

Fixes for upstream [system-manager](https://github.com/numtide/system-manager) that the revision pinned in `flake.lock` does not have yet.
`nix/system-manager.nix` builds the engine from the pinned source with every `.patch` file listed there, and gives that engine to every `makeSystemConfig` and to `packages.<system>.default`.
It patches the package derivation, not the flake source, so evaluating a host config needs no build (no import from derivation).

- `restore-backed-up-etc-files.patch`: when a switch or rollback goes to a generation that no longer declares an `/etc` file which an earlier generation replaced, the engine restores the original from its `.system-manager-backup`.
  Before this, only `system-manager deactivate` restored backups.
  A rollback runs the older generation's own engine, so it restores files only when that generation was built with this patch.
  `nix/tests/system-manager-backups.nix` checks it in a VM.
  Upstream: [numtide/system-manager#622](https://github.com/numtide/system-manager/pull/622).

To add a patch, commit the fix on top of the pinned revision in a system-manager clone, run `git format-patch -1`, save the file here, and list it in `nix/system-manager.nix`.
When a `flake.lock` bump brings a revision that has the fix, delete the patch file and its entry in the same pull request.
The package build applies every patch, so a patch that no longer fits fails `nix flake check`.
