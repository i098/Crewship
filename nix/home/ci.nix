# Home-manager half of the CI area:
# - build-gate cargo/blaze shims (sharing /run/crewship-build-gate with system CI) and shell PATH block
# - forgejo-github-push helper pointed at the active Forgejo work directory and no-mistakes Forgejo drop-in
# - activation step stopping legacy user-level CI units before linkGeneration removes old unit files
{ lib, config, pkgs, cs, ... }:
let
  inherit (cs) doc on repo lockdown;
  ciCfg = config.crewship.ci;
  ciLib = import ../system/ci-lib.nix { inherit lib; };
  caBundle = pkgs.callPackage ../pkgs/ca-bundle.nix { };
  callCrewPkg = lib.callPackageWith (pkgs // {
    "ca-bundle" = caBundle;
    callPackage = callCrewPkg;
  });
  noMistakesPkg = callCrewPkg ../pkgs/no-mistakes.nix { };
  noMistakesDaemonWrapper = pkgs.writeShellScript "crewship-no-mistakes-daemon" ''
    exec ${noMistakesPkg}/bin/no-mistakes daemon run --root "$PWD"
  '';
  ru = ciLib.mkRunnerUp {
    inherit doc lockdown;
    facts = config.crewship.facts;
    vars = config.crewship.vars;
    overrides = ciCfg.runnerUpOverrides;
  };
  forgejoEnabled = on "forgejo";
  forgejoBaseUrl = lib.removeSuffix "/" ciCfg.forgejoRootUrl;
  forgejoWork = if lockdown.serviceSandbox then "/var/lib/forgejo" else "${doc.home}/.local/share/forgejo";
  stopLegacyUnits =
    lib.optionals ru.enabled [
      "runner-up.service"
      "runner-up-image-boot.service"
      "runner-up-clean.timer"
      "runner-up-guard.timer"
      "runner-up-image.timer"
    ]
    ++ lib.optionals forgejoEnabled [ "forgejo.service" "forgejo-dump.timer" ];
in
{
  home.file =
    lib.optionalAttrs (ru.enabled && ru.buildGate) {
      ".local/bin/build-gate" = {
        executable = true;
        text = ''
          #!/bin/sh
          # Managed by Crewship (Nix): share the system build-gate lock pool and slot files.
          export BUILD_GATE_DIR="''${BUILD_GATE_DIR:-/run/crewship-build-gate}"
          export BUILD_GATE_SLOTS_FILE="''${BUILD_GATE_SLOTS_FILE:-/etc/crewship/build-gate/slots}"
          export BUILD_GATE_WORKER_SLOTS_FILE="''${BUILD_GATE_WORKER_SLOTS_FILE:-/etc/crewship/build-gate/worker-slots}"
          exec ${repo}/blueprint/maintenance/build-gate "$@"
        '';
      };
      ".local/bin/cargo" = {
        source = "${repo}/blueprint/maintenance/cargo-gate";
        executable = true;
      };
      ".local/bin/blaze" = {
        source = "${repo}/blueprint/maintenance/blaze-gate";
        executable = true;
      };
      ".local/bin/blaze-output-lock" = {
        source = "${repo}/blueprint/maintenance/blaze-output-lock";
        executable = true;
      };
      ".local/share/build-gate/slots".text = "${toString ru.buildGateSlots}\n";
      ".local/share/build-gate/worker-slots".text = "${toString ru.buildGateWorkerSlots}\n";
    }
    // lib.optionalAttrs forgejoEnabled ({
      ".local/bin/forgejo-github-push" = {
        executable = true;
        text = ''
          #!/usr/bin/env bash
          # Managed by Crewship (Nix): point forgejo-github-push at the active Forgejo repository tree.
          export FORGEJO_REPOS_DIR=${lib.escapeShellArg "${forgejoWork}/data/forgejo-repositories"}
          ${lib.optionalString lockdown.serviceSandbox ''
          if [ "''${1-}" = enable ] || [ "''${1-}" = disable ]; then
            exec sudo -u svc-forgejo env FORGEJO_REPOS_DIR="$FORGEJO_REPOS_DIR" ${repo}/blueprint/maintenance/forgejo-github-push "$@"
          fi
          ''}
          exec ${repo}/blueprint/maintenance/forgejo-github-push "$@"
        '';
      };
    }
    // lib.optionalAttrs (on "agents") {
      ".config/systemd/user/no-mistakes-daemon-.service.d/forgejo.conf".text = ''
        # Managed by Crewship (Nix): Forgejo base URL, local encrypted-credential token socket,
        # and ExecStart routed through the Nix wrapper so the daemon itself receives FORGEJO_TOKEN.
        [Service]
        Environment="FORGEJO_BASE_URL=${forgejoBaseUrl}"
        Environment="FORGEJO_TOKEN_SOCKET=/run/crewship-forgejo/no-mistakes-token.sock"
        ExecStart=
        ExecStart=${noMistakesDaemonWrapper}
      '';
    });

  # Home Manager owns ~/.profile and ~/.bashrc (programs.bash in base.nix links them into the read-only
  # store), so the build-gate PATH block goes through programs.bash; an activation edit of either file fails
  # with Permission denied. mkAfter keeps the block after every other PATH change.
  programs.bash = lib.mkIf (ru.enabled && ru.buildGate) (
    let
      block = ''
        # Keep the gate shims (cargo, blaze) before rustup binaries.
        case ":$PATH:" in
          *":$HOME/.local/bin:"*":$HOME/.cargo/bin:"*) ;;
          *)
            rest=$(printf '%s' "$PATH" | tr ':' '\n' | grep -vx -e "$HOME/.local/bin" -e "$HOME/.cargo/bin" | paste -sd: -)
            PATH="$HOME/.local/bin:$HOME/.cargo/bin''${rest:+:$rest}"
            ;;
        esac
        export PATH
      '';
    in
    {
      profileExtra = lib.mkAfter block;
      initExtra = lib.mkAfter block;
    }
  );

  # Stop legacy user-level CI units AFTER Home Manager's link-collision check (writeBoundary)
  # and BEFORE linkGeneration removes their unit files, reporting any unit that stays active.
  # start_services false allows no systemd call (CONTRIBUTING.md).
  home.activation.stopLegacyCiUserUnits = lib.mkIf (stopLegacyUnits != [ ] && doc.start_services) (
    lib.hm.dag.entryBetween [ "linkGeneration" ] [ "writeBoundary" ] ''
      xdg_runtime="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
      if [ -z "''${DRY_RUN:-}" ] && [ -S "$xdg_runtime/bus" ]; then
        export XDG_RUNTIME_DIR="$xdg_runtime"
        sctl="${config.systemd.user.systemctlPath}"
        stop_legacy() {
          "$sctl" --user stop "$1" >/dev/null 2>&1 || true
          "$sctl" --user disable "$1" >/dev/null 2>&1 || true
          if "$sctl" --user is-active --quiet "$1" 2>/dev/null; then
            echo "crewship-ci: warning: legacy user unit $1 is still active after stop" >&2
          fi
        }
        for u in ${lib.escapeShellArgs stopLegacyUnits}; do
          stop_legacy "$u"
        done
        ${lib.optionalString ru.enabled ''
          # Activation PATH has no awk; --plain drops the bullet that prefixes failed units.
          "$sctl" --user list-units --all --no-legend --plain 'runner-up@*.service' 2>/dev/null \
            | while read -r u _; do stop_legacy "$u"; done || true
        ''}
      fi
    ''
  );
}
