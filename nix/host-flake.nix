# A host flake's configs from its crewship document (`ship.sh dock` writes the flake; docs/install.md#host-flake).
# The host flake holds only the document and the facts read at write time; every module and pin comes from the
# Crewship flake it takes as input, so `nix flake update crewship` is the host's whole upgrade.
{ nixpkgs, system-manager, home-manager, crewship }:
# allowBuild: the host builds what the fleet cache lacks (nix/cache.nix's `max-jobs = 0` refuses that).
{ name, config, facts ? { }, vars ? { }, allowBuild ? false, extraModules ? [ ] }:
let
  pkgs = nixpkgs.legacyPackages.x86_64-linux;
  lib = pkgs.lib;
  host = {
    crewship = {
      inherit config facts vars;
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
  # A NixOS host: extraModules carry its hardware, boot and system.stateVersion (docs/agent-host-move.md#nixos-hosts).
  nixosConfigurations.${name} = nixpkgs.lib.nixosSystem {
    modules = [ crewship.nixosModules.default host { networking.hostName = lib.mkDefault name; } ]
      ++ lib.optional allowBuild { nix.settings.max-jobs = "auto"; }
      ++ extraModules;
  };
}
