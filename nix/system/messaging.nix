# Messaging area: the iMessage bridge slots (`fm-imessage@<slot>`, heal unit, cards tunnel), Signal and Instagram DMs.
{ pkgs, ... }:
{
  environment.systemPackages = [ (pkgs.callPackage ../pkgs/optmem.nix { }) ];
  crewship.tasks = [ "imessage.yml" "signal.yml" "instagram_dm.yml" ];
}
