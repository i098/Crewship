# System-manager half of the guards area: storage guard state directory on data_dir
# and the root-owned workspace guard binary.
{ lib, cs, ... }:
let
  inherit (cs.doc) user data_dir;
  guardsOn = cs.on "fleet_guards";
  workspaceGuardOn = ((cs.doc.fleet or { }).workspace_guard or { }).enabled or false;
in
{
  systemd.tmpfiles.rules =
    lib.optionals (guardsOn && data_dir != "") [
      "d ${data_dir}/storage-guard 0700 ${user} ${user} -"
    ]
    ++ lib.optionals workspaceGuardOn [
      "L+ /usr/local/bin/fm-workspace-guard - root root - ${../../blueprint/fleet/host/fm-workspace-guard}"
    ];
}
