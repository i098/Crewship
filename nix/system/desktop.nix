# Desktop area: ported to native Nix (desktop-system.nix and nix/home/desktop.nix).
# The legacy Ansible task files stay on disk for ship.sh launch; nix/render.py skips them.
{
  crewship.ported = [
    "desktop.yml"
    "browser.yml"
    "fleet-browsers.yml"
    "fleet-browser-serve.yml"
  ];
}
