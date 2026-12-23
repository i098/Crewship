# A host flake's configs from its crewship document (`ship.sh dock` writes the flake; docs/install.md#host-flake).
# The host flake holds only the document and the facts read at write time; every module and pin comes from the
# Crewship flake it takes as input, so `nix flake update crewship` is the host's whole upgrade.
{ nixpkgs, system-manager, home-manager, crewship }:
# allowBuild: the host builds what the fleet cache lacks (nix/cache.nix's `max-jobs = 0` refuses that).
{ name, config, facts ? { }, vars ? { }, allowBuild ? false, extraModules ? [ ] }:
let
  pkgs = nixpkgs.legacyPackages.x86_64-linux;
  lib = pkgs.lib;
  pinFile = lib.importJSON ./pkgs/pins.json;
  pins = pinFile.tools;
  asset = pin: { version = pin.version; assets.${pinFile.platform} = { inherit (pin) url sha256; }; };
  # The unported templates still read crewship_latest (Ansible's run-time release lookup); a Nix host has the pins.
  latest = {
    rex.version = pins.rex.version;
    omp = pins.omp.version;
    spectrum-ts = pins.spectrum-ts.version;
    # The pruner's psutil comes from nixpkgs (nix/pkgs/chrome-autoprune-python.nix); no wheel digests are fetched.
    psutil = { version = pkgs.python3.pkgs.psutil.version; sha256 = [ ]; };
  } // lib.mapAttrs (_: asset) { inherit (pins) obscura voxl koncreet forgejo; };
  host = {
    crewship = {
      inherit config facts;
      vars = { crewship_latest = latest; } // vars;
    };
  };
in
{
  # bootstrap.sh runs these from the host flake; crewship-verify runs directly where no systemd runs its unit.
  # systemd-tmpfiles applies the home's tmpfiles rules where no systemd runs them (ship.py switch_home_only).
  packages.x86_64-linux = { inherit (crewship.packages.x86_64-linux) system-manager home-manager crewship-verify; }
    // { systemd-tmpfiles = pkgs.systemdMinimal; };
  systemConfigs.${name} = system-manager.lib.makeSystemConfig {
    modules = [ "${crewship}/nix/system/base.nix" host ]
      ++ lib.optional allowBuild { nix.settings.max-jobs = "auto"; }
      ++ extraModules;
  };
  homeConfigurations."${config.user}@${name}" = home-manager.lib.homeManagerConfiguration {
    inherit pkgs;
    modules = [ "${crewship}/nix/home/crew.nix" host ];
  };
}
