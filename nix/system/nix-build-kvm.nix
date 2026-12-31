{ lib, options, pkgs, ... }:
let
  access = "g:nixbld:rw";
  grantWhenDeviceAppears = ''
    KERNEL=="kvm", RUN+="${lib.getExe' pkgs.acl "setfacl"} -m ${access} $devnode"
  '';
in
{
  config = lib.mkMerge [
    { systemd.tmpfiles.rules = [ "a+ /dev/kvm - - - - ${access}" ]; }
    (if options ? services.udev.extraRules
    then { services.udev.extraRules = grantWhenDeviceAppears; }
    else { environment.etc."udev/rules.d/90-crewship-nix-build-kvm.rules".text = grantWhenDeviceAppears; })
  ];
}
