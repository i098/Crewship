# System-manager half of the guards area: storage guard state directory on data_dir.
{ lib, cs, ... }:
let
  inherit (cs.doc) user data_dir;
  guardsOn = cs.on "fleet_guards";
in
{
  systemd.tmpfiles.rules = lib.optionals (guardsOn && data_dir != "") [
    "d ${data_dir}/storage-guard 0700 ${user} ${user} -"
  ];
}
