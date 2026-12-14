# Guards area: ported to native Nix (guards-system.nix and nix/home/guards.nix).
# Worker caps: ported to native Nix (worker-caps-system.nix and nix/home/worker-caps.nix).
# The legacy Ansible task files stay on disk for ship.sh launch; nix/render.py skips them.
{
  crewship.ported = [
    "fleet_guards.yml"
    "fleet_units.yml"
    "workspace_guard.yml"
    "worker_caps.yml"
  ];
}
