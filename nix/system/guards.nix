# Guards area: ported to native Nix (guards-system.nix and nix/home/guards.nix).
# The legacy Ansible task files stay on disk for ship.sh launch; nix/render.py skips them.
{
  crewship.ported = [
    "fleet_guards.yml"
    "fleet_units.yml"
    "workspace_guard.yml"
  ];
}
