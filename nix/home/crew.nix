# The crew account: home-manager links the home half of the rendered tasks (user units, scripts, configs).
# No sd-switch: its first run stopped every active user unit while the account's login sessions closed (the cause is inferred from the journal).
# The activation entry below reloads the user manager and starts the enabled timers on every activation; running services keep running.
{ lib, cs, config, pkgs, ... }:
let
  inherit (cs.doc) user home;
  caBundle = pkgs.callPackage ../pkgs/ca-bundle.nix { };
  caFile = "${caBundle}/etc/ssl/certs/ca-bundle.crt";
  rendered = "${cs.render "home" home null}/files";
  # Firstmate runs only regular-file checks: its watcher and fm-check-register.sh refuse a symlink.
  # So every file under firstmate/state is split out of the linked tree and installed by the activation entry below.
  stateFiles = "\\( -name '*.check.sh' -o -path '*/firstmate/state/*' \\) ! -type d";
  files = pkgs.runCommand "crewship-home-links" { } ''
    cp -a ${rendered} $out
    chmod -R u+w $out
    find $out ${stateFiles} -delete
  '';
  checks = pkgs.runCommand "crewship-home-checks" { } ''
    mkdir $out
    cd ${rendered}
    find . ${stateFiles} -exec cp --parents {} $out \;
  '';
in
{
  imports = [ ../system/host.nix ./base.nix ./agents.nix ];

  home = {
    username = user;
    homeDirectory = home;
    stateVersion = "26.11";
  };
  # Pass the emSign-free Nix CA bundle to the rendered 60-crewship-trust.conf so user services
  # have one authoritative trust definition without duplicate NODE_OPTIONS flags.
  crewship.vars.crewship_trust_env = {
    SSL_CERT_FILE = caFile;
    REQUESTS_CA_BUNDLE = caFile;
    PIP_CERT = caFile;
    PIP_USE_DEPRECATED = "legacy-certs";
  };
  crewship.rendered = rendered;
  systemd.user.startServices = false;
  home.activation.startUserTimers = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    xdg_runtime="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    if [ -z "''${DRY_RUN:-}" ] && [ -S "$xdg_runtime/bus" ]; then
      export XDG_RUNTIME_DIR="$xdg_runtime"
      ${config.systemd.user.systemctlPath} --user daemon-reload || true
      ${config.systemd.user.systemctlPath} --user list-unit-files --type=timer --state=enabled --no-legend | cut -d" " -f1 | grep -v "@" | xargs -r ${config.systemd.user.systemctlPath} --user start --no-block || true
    fi
  '';
  home.activation.installChecks = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    cd ${checks}
    find . ${stateFiles} | while read -r f; do
      dest="$HOME/''${f#./}"
      run mkdir -p "$(dirname "$dest")"
      run install -m 0700 "$f" "$dest.new"
      run mv -f "$dest.new" "$dest"
    done
  '';
  home.file = lib.mapAttrs (name: _: { source = "${files}/${name}"; recursive = true; })
    (builtins.readDir rendered);
}
