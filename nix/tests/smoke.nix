# Smallest system-manager config that builds on any distro; the cache job pushes it.
{ pkgs, system-manager }:
gen: extraEtc:
system-manager.lib.makeSystemConfig {
  modules = [{
    nixpkgs.hostPlatform = pkgs.stdenv.hostPlatform.system;
    system-manager.allowAnyDistro = true;
    nix.enable = true;
    environment.systemPackages = [ system-manager.packages.${pkgs.stdenv.hostPlatform.system}.default ];
    environment.etc."crewship/smoke.conf".text = "generation=${gen}\n" + extraEtc;
    systemd.services.crewship-smoke = {
      description = "Crewship Nix smoke unit";
      wantedBy = [ "system-manager.target" ];
      environment.CREWSHIP_SMOKE = gen;
      serviceConfig.ExecStart = "${pkgs.coreutils}/bin/sleep infinity";
    };
  }];
}
