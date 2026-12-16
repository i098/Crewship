# The crew account: home-manager links the home half of the rendered tasks (user units, scripts, configs).
# No sd-switch: its first run stopped every active user unit while the account's login sessions closed (the cause is inferred from the journal).
# The activation entry below reloads the user manager and starts the enabled timers on every activation; running services keep running.
{ lib, cs, config, pkgs, ... }:
let
  inherit (cs.doc) user home;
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
  imports = [ ../system/host.nix ./base.nix ./agents.nix ./ci.nix ./edge.nix ./messaging.nix ./desktop.nix ./guards.nix ];

  home = {
    username = user;
    homeDirectory = home;
    stateVersion = "26.11";
  };
  crewship.rendered = rendered;
  systemd.user.startServices = false;
  home.activation.retireDispatcher = lib.hm.dag.entryBetween [ "linkGeneration" ] [ "writeBoundary" ] ''
    run ${pkgs.runtimeShell} ${../../blueprint/maintenance/retire-dispatcher.sh} offline ${config.systemd.user.systemctlPath}
  '';
  home.activation.startUserTimers = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    xdg_runtime="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    if [ -z "''${DRY_RUN:-}" ] && [ -S "$xdg_runtime/bus" ]; then
      export XDG_RUNTIME_DIR="$xdg_runtime"
      sctl=${config.systemd.user.systemctlPath}
      "$sctl" --user daemon-reload || true
      "$sctl" --user list-unit-files --type=timer --state=enabled --no-legend | cut -d" " -f1 | grep -v "@" | xargs -r "$sctl" --user start --no-block || true
      # Start enabled non-template services that are not running; restart changed ones except VNC (kills live desktop) and fm-imessage (rolling deploy).
      stamp_dir="$HOME/.local/state/crewship/unit-hashes"
      mkdir -p "$stamp_dir"
      for svc in $("$sctl" --user list-unit-files --type=service --state=enabled --no-legend | cut -d" " -f1 | grep -v "@"); do
        unit_file="$HOME/.config/systemd/user/$svc"
        new_hash=$([ -r "$unit_file" ] && ${pkgs.coreutils}/bin/sha256sum "$unit_file" | cut -d" " -f1 || true)
        old_hash=$([ -r "$stamp_dir/$svc" ] && cat "$stamp_dir/$svc" || true)
        if ! "$sctl" --user is-active --quiet "$svc"; then
          "$sctl" --user start --no-block "$svc" || true
        elif [ -n "$new_hash" ] && [ "$new_hash" != "$old_hash" ] && [ "$svc" != "crewship-vnc.service" ] && [ "$svc" != "fm-imessage.service" ]; then
          "$sctl" --user restart --no-block "$svc" || true
        fi
        if [ -n "$new_hash" ]; then
          printf '%s\n' "$new_hash" > "$stamp_dir/$svc"
        fi
      done
      if [ -x "$HOME/.local/bin/imessage-deploy.ts" ] && [ -d "$HOME/.local/share/crewship/imessage/stage" ]; then
        bun_bin="${(cs.callPkg ../pkgs/bun.nix { })}/bin/bun"
        rc=0
        FM_IMESSAGE_DIR="$HOME/.local/share/crewship/imessage" "$bun_bin" "$HOME/.local/bin/imessage-deploy.ts" needed || rc=$?
        if [ "$rc" -eq 3 ]; then
          FM_IMESSAGE_DIR="$HOME/.local/share/crewship/imessage" "$bun_bin" "$HOME/.local/bin/imessage-deploy.ts" || true
        fi
      fi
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
