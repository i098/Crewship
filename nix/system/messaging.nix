{ lib, pkgs, ... }:
let
  caBundle = pkgs.callPackage ../pkgs/ca-bundle.nix { };
  callCrewPkg = lib.callPackageWith (pkgs // { "ca-bundle" = caBundle; callPackage = callCrewPkg; });
in {
  environment.systemPackages = [ (callCrewPkg ../pkgs/optmem.nix { }) ];
  crewship.tasks = [ "imessage.yml" "signal.yml" "instagram_dm.yml" ];
}
