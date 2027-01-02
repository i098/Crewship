# The system-manager flake input with Crewship's patches (blueprint/patches/system-manager), in the input's own shape:
# lib.makeSystemConfig and packages.<system>.default. Every config and package Crewship builds takes this, never the
# raw input.
#
# Upstream's makeSystemConfig builds its engine from its own package.nix in two places: the activate, deactivate,
# register and prepopulate scripts (the `system-manager` module argument) and the profile's bin/system-manager-engine,
# which `system-manager switch` runs. Both are swapped here. Patching the source tree and importing its lib.nix
# instead would be import-from-derivation, which a fleet host with `max-jobs = 0` (nix/cache.nix) cannot evaluate.
system-manager:
let
  patches = [
    ../blueprint/patches/system-manager/restore-backed-up-etc-files.patch
    ../blueprint/patches/system-manager/reload-systemd-after-tmpfiles.patch
    ../blueprint/patches/system-manager/remove-stale-tmpfiles-links.patch
  ];
  wrap = pkgs: unwrapped:
    pkgs.callPackage "${system-manager}/nix/packages/wrapper.nix" { system-manager-unwrapped = unwrapped; };
  upstreamFor = pkgs: pkgs.callPackage "${system-manager}/package.nix" { };
  # The package's check phase runs the engine's unit tests, the patches' included.
  patchedFor = pkgs: wrap pkgs ((upstreamFor pkgs).overrideAttrs (old: { patches = (old.patches or [ ]) ++ patches; }));
in
system-manager // {
  lib = system-manager.lib // {
    makeSystemConfig = args:
      let
        toplevel = system-manager.lib.makeSystemConfig (args // {
          modules = args.modules ++ [
            ({ lib, pkgs, ... }: { _module.args.system-manager = lib.mkForce (patchedFor pkgs); })
          ];
        });
        pkgs = toplevel.config.nixpkgs.pkgs;
      in
      # The profile is a linkFarm whose passthru keeps its entries; link the same farm with the patched engine.
      (pkgs.linkFarm "system-manager" (toplevel.entries // {
        "bin/system-manager-engine" = "${patchedFor pkgs}/bin/system-manager-engine";
      })).overrideAttrs (old: { passthru = toplevel.passthru // old.passthru; });
  };
  packages = builtins.mapAttrs (system: p: p // {
    default = patchedFor system-manager.inputs.nixpkgs.legacyPackages.${system};
  }) system-manager.packages;
}
