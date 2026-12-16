# Messaging area: ported to native Nix (nix/home/messaging.nix).
# The legacy Ansible task files stay on disk for ship.sh launch; nix/render.py skips them.
{
  crewship.ported = [
    "imessage.yml"
    "signal.yml"
    "instagram_dm.yml"
  ];
}
