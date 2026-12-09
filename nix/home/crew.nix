# The crew account: home-manager links the home half of the rendered tasks (user units, scripts, configs).
# No sd-switch: its first run stopped every active user unit while the account's login sessions closed (the cause is inferred from the journal).
# The activation entry below reloads the user manager and starts the enabled timers on every activation; running services keep running.
{ lib, cs, config, ... }:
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
  home.activation.startUserTimers = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    xdg_runtime="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    if [ -z "''${DRY_RUN:-}" ] && [ -S "$xdg_runtime/bus" ]; then
      export XDG_RUNTIME_DIR="$xdg_runtime"
      ${config.systemd.user.systemctlPath} --user daemon-reload || true
      ${config.systemd.user.systemctlPath} --user list-unit-files --type=timer --state=enabled --no-legend | cut -d" " -f1 | grep -v "@" | xargs -r ${config.systemd.user.systemctlPath} --user start --no-block || true
    fi
  '';
  home.file = lib.mapAttrs (name: _: { source = "${files}/${name}"; recursive = true; })
    (builtins.readDir files);
}
