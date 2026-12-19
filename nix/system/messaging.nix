# Messaging area: the iMessage bridge slots (`fm-imessage@<slot>`, heal unit, cards tunnel), Signal and Instagram DMs.
{ ... }:
{
  # Messaging runtime units and packages are owned by nix/home/messaging.nix.
  crewship.tasks = [ "imessage.yml" "signal.yml" "instagram_dm.yml" ];
}
