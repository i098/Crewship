# The crew account: home-manager links the home half of the rendered tasks (user units, scripts, configs).
# sd-switch then starts, stops and restarts the changed user units, as the Ansible handlers do.
{ lib, cs, ... }:
let
  inherit (cs.doc) user home;
  files = "${cs.render "home" home null}/files";
in
{
  imports = [ ../system/host.nix ./agents.nix ];

  home = {
    username = user;
    homeDirectory = home;
    stateVersion = "26.11";
  };
  crewship.rendered = files;
  systemd.user.startServices = "sd-switch";
  home.file = lib.mapAttrs (name: _: { source = "${files}/${name}"; recursive = true; })
    (builtins.readDir files);
}
