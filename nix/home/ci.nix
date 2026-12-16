# Home-manager half of the CI area:
# - build-gate cargo/blaze shims and slot files when runner_up.build_gate is enabled
# - forgejo-github-push helper and no-mistakes Forgejo drop-in (LoadCredentialEncrypted, no EnvironmentFile)
# - legacy user-level runner-up config when crewship.lockdown.ciJitRunners is explicitly turned off
{ lib, config, cs, ... }:
let
  inherit (cs) doc on repo lockdown;
  ciCfg = config.crewship.ci;
  ciLib = import ../system/ci-lib.nix { inherit lib; };
  ru = ciLib.mkRunnerUp {
    inherit doc lockdown;
    facts = config.crewship.facts;
  };
  credDir = lockdown.encryptedCredentialsDir;
  forgejoEnabled = on "forgejo";
  forgejoBaseUrl = lib.removeSuffix "/" ciCfg.forgejoRootUrl;
in
{
  home.file =
    lib.optionalAttrs (ru.enabled && ru.buildGate) {
      ".local/bin/build-gate" = {
        source = "${repo}/blueprint/maintenance/build-gate";
        executable = true;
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
        source = "${repo}/blueprint/maintenance/forgejo-github-push";
        executable = true;
      };
    }
    // lib.optionalAttrs (on "agents") {
      ".config/systemd/user/no-mistakes-daemon-.service.d/forgejo.conf".text = ''
        # Managed by Crewship (Nix): Forgejo base URL and encrypted token credential.
        [Service]
        Environment="FORGEJO_BASE_URL=${forgejoBaseUrl}"
        LoadCredentialEncrypted=forgejo-token:${credDir}/forgejo-no-mistakes-token.cred
      '';
    });

  programs.bash.initExtra = lib.mkIf (ru.enabled && ru.buildGate) ''
    # Keep the gate shims (cargo, blaze) before rustup's real binaries.
    case ":$PATH:" in
      *":$HOME/.local/bin:"*":$HOME/.cargo/bin:"*) ;;
      *)
        rest=$(printf '%s' "$PATH" | tr ':' '\n' | grep -vx -e "$HOME/.local/bin" -e "$HOME/.cargo/bin" | paste -sd: -)
        PATH="$HOME/.local/bin:$HOME/.cargo/bin''${rest:+:$rest}"
        ;;
    esac
    export PATH
  '';
}
