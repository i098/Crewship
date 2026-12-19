# The crew account: home-manager links the home half of the rendered tasks (user units, scripts, configs).
# No sd-switch: its first run stopped every active user unit while the account's login sessions closed (the cause is inferred from the journal).
# The activation entry below reloads the user manager and starts the enabled timers and rex.socket when services
# are on; running services keep running.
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
  # Move pre-existing non-Nix-store paths out of the way before home-manager checks link targets,
  # so upgrading an Ansible or earlier-Nix host never aborts with "would be clobbered".
  home.activation.crewshipBackupOldPaths = lib.hm.dag.entryBefore [ "checkLinkTargets" ] ''
    if [ -z "''${DRY_RUN:-}" ]; then
      backup_dir="$HOME/.local/state/crewship/pre-nix-backup/$(date +%Y%m%d-%H%M%S)"
      for rel in \
        ".local/share/crewship/imessage/node_modules" \
        "oss-fleet/browsers/obscura" \
        "oss-fleet/browsers/obscura-worker" \
        "oss-fleet/browsers/voxl"; do
        target="$HOME/$rel"
        if [ -e "$target" ] || [ -L "$target" ]; then
          resolved=$(readlink -f "$target" 2>/dev/null || true)
          case "$resolved" in
            /nix/store/*) ;;
            *)
              run mkdir -p "$backup_dir/$(dirname "$rel")"
              run mv "$target" "$backup_dir/$rel"
              ;;
          esac
        fi
      done
    fi
  '';
  home.activation.startUserTimers = lib.hm.dag.entryAfter [ "linkGeneration" ] ''
    xdg_runtime="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
    if [ -z "''${DRY_RUN:-}" ] && [ -S "$xdg_runtime/bus" ]; then
      export XDG_RUNTIME_DIR="$xdg_runtime"
      sctl=${config.systemd.user.systemctlPath}
      "$sctl" --user daemon-reload || true
      ${lib.optionalString (cs.doc.start_services or true) ''
        # The socket is not a timer, so start it with them; verify expects rex.socket active after a switch.
        "$sctl" --user start rex.socket || true
      ''}
      "$sctl" --user list-unit-files --type=timer --state=enabled --no-legend | cut -d" " -f1 | grep -v "@" | xargs -r "$sctl" --user start --no-block || true
      # Converge only the services owned by the four ported areas (never herdr or unrelated units).
      # On a first switch with no saved hash, record the hash without restarting already-running services.
      stamp_dir="$HOME/.local/state/crewship/unit-hashes"
      mkdir -p "$stamp_dir"
      for svc in \
        crewship-gateway.service \
        crewship-tunnel.service \
        crewship-novnc.service \
        fleet-browser-obscura.service \
        fleet-browser-voxl.service \
        fm-cards-tunnel.service \
        fm-signal.service \
        instagram-desk.service \
        instagram-dm-listen.service; do
        wants_link="$HOME/.config/systemd/user/default.target.wants/$svc"
        unit_file="$HOME/.config/systemd/user/$svc"
        [ -L "$wants_link" ] || [ -e "$wants_link" ] || continue
        new_hash=$([ -r "$unit_file" ] && ${pkgs.coreutils}/bin/sha256sum "$unit_file" | cut -d" " -f1 || true)
        old_hash=$([ -r "$stamp_dir/$svc" ] && cat "$stamp_dir/$svc" || true)
        if ! "$sctl" --user is-active --quiet "$svc"; then
          if [ -z "$old_hash" ]; then
            "$sctl" --user start --no-block "$svc" || true
          fi
        elif [ -n "$old_hash" ] && [ -n "$new_hash" ] && [ "$new_hash" != "$old_hash" ]; then
          "$sctl" --user restart --no-block "$svc" || true
        fi
        if [ -n "$new_hash" ]; then
          printf '%s\n' "$new_hash" > "$stamp_dir/$svc"
        fi
      done
      if [ -x "$HOME/.local/bin/imessage-deploy.ts" ] && [ -d "$HOME/.local/share/crewship/imessage/stage" ]; then
        bun_bin="${(cs.callPkg ../pkgs/bun.nix { })}/bin/bun"
        (
          # The activation PATH holds only home-manager's own tools, and the deploy tool runs flock and systemctl.
          export FM_DEPLOY_SYSTEMCTL="$sctl" FM_IMESSAGE_DIR="$HOME/.local/share/crewship/imessage" PATH="${pkgs.util-linux}/bin:$PATH"
          rc=0
          "$bun_bin" "$HOME/.local/bin/imessage-deploy.ts" needed || rc=$?
          if [ "$rc" -eq 3 ]; then
            "$bun_bin" "$HOME/.local/bin/imessage-deploy.ts"
          fi
        )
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
  home.file = lib.genAttrs cs.renderedHomeEntries
    (name: { source = "${files}/${name}"; recursive = true; });
}
