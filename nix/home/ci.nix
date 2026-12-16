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
  cfEnabled = doc ? cloudflare_runner;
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
    ++ lib.optionals forgejoEnabled [ "forgejo.service" "forgejo-dump.timer" ]
    ++ lib.optionals cfEnabled [ "cf-runner-dispatch.service" ];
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

  # Write the build-gate PATH block into .profile and .bashrc without requiring programs.bash.enable.
  home.activation.buildGatePath = lib.mkIf (ru.enabled && ru.buildGate) (
    lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      for rc in "$HOME/.profile" "$HOME/.bashrc"; do
        if [ -z "''${DRY_RUN:-}" ]; then
          touch "$rc"
          if ! grep -q '^# BEGIN crewship build gate$' "$rc"; then
            cat >> "$rc" <<'CREWSHIP_BUILD_GATE'

# BEGIN crewship build gate
# Keep the gate shims (cargo, blaze) before rustup binaries.
case ":$PATH:" in
  *":$HOME/.local/bin:"*":$HOME/.cargo/bin:"*) ;;
  *)
    rest=$(printf '%s' "$PATH" | tr ':' '\n' | grep -vx -e "$HOME/.local/bin" -e "$HOME/.cargo/bin" | paste -sd: -)
    PATH="$HOME/.local/bin:$HOME/.cargo/bin''${rest:+:$rest}"
    ;;
esac
export PATH
# END crewship build gate
CREWSHIP_BUILD_GATE
          fi
        fi
      done
    ''
  );

  # Stop legacy user-level CI units AFTER Home Manager's link-collision check (writeBoundary)
  # and BEFORE linkGeneration removes their unit files, reporting any unit that stays active.
  home.activation.stopLegacyCiUserUnits = lib.mkIf (stopLegacyUnits != [ ]) (
    lib.hm.dag.entryBetween [ "linkGeneration" ] [ "writeBoundary" ] ''
      xdg_runtime="''${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
      if [ -z "''${DRY_RUN:-}" ] && [ -S "$xdg_runtime/bus" ]; then
        export XDG_RUNTIME_DIR="$xdg_runtime"
        sctl="${config.systemd.user.systemctlPath}"
        for u in ${lib.escapeShellArgs stopLegacyUnits}; do
          "$sctl" --user stop "$u" >/dev/null 2>&1 || true
          "$sctl" --user disable "$u" >/dev/null 2>&1 || true
          if "$sctl" --user is-active --quiet "$u" 2>/dev/null; then
            echo "crewship-ci: warning: legacy user unit $u is still active after stop" >&2
          fi
        done
        ${lib.optionalString ru.enabled ''
          for u in $("$sctl" --user list-units --all --no-legend 'runner-up@*.service' 2>/dev/null | awk '{print $1}'); do
            "$sctl" --user stop "$u" >/dev/null 2>&1 || true
            "$sctl" --user disable "$u" >/dev/null 2>&1 || true
            if "$sctl" --user is-active --quiet "$u" 2>/dev/null; then
              echo "crewship-ci: warning: legacy user unit $u is still active after stop" >&2
            fi
          done
        ''}
      fi
    ''
  );
}
