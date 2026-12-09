# The crew account: home-manager links the home half of the rendered tasks (user units, scripts, configs).
# No sd-switch: its first run stopped every active user unit while the account's login sessions closed (the cause is inferred from the journal).
# bootstrap.sh reloads the user manager and starts the enabled timers instead; running services keep running.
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
  systemd.user.startServices = false;
  home.file = lib.mapAttrs (name: _: { source = "${files}/${name}"; recursive = true; })
    (builtins.readDir files);
}
