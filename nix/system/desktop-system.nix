# System-manager half of the desktop area: XFCE/TigerVNC/noVNC packages, Chromium,
# /etc/default/google-chrome, journald rate limit for fleet browsers, voxl Xvfb/xfwm4 runtime
# packages, and tailscale serve for voxl.
{ lib, pkgs, cs, ... }:
let
  startServices = cs.doc.start_services or true;
  desktopOn = cs.on "desktop";
  fleetBrowsersOn = (cs.on "fleet_browsers") || (cs.on "fleet_guards");
  tailscaleOn = cs.on "tailscale";
  chromeInstall = lib.toLower (toString (cs.vars.crewship_chrome_install or "auto"));
  chromeConfigOn = chromeInstall == "true" || (chromeInstall == "auto" && desktopOn);
  voxlWebPort = toString (cs.vars.crewship_fleet_browser_voxl_web_port or 6913);
  pkgSets = import ../pkgs/lib/pkg-sets.nix pkgs;
  tailscaleBin = "${pkgs.tailscale}/bin/tailscale";

  # Ubuntu 24.04 restricts unprivileged user namespaces via AppArmor; allow Nix store Chromium to use its sandbox.
  chromiumAppArmorProfile = pkgs.writeText "crewship-nix-chromium" ''
    abi <abi/4.0>,
    include <tunables/global>

    profile crewship-nix-chromium ${pkgs.chromium.browser}/libexec/chromium/chromium flags=(unconfined) {
      userns,
      include if exists <local/crewship-nix-chromium>
    }
  '';

  googleChromeDefault = pkgs.writeText "google-chrome" ''
    # Managed by Crewship (Nix).
    repo_add_once=false
    repo_reenable_on_distupgrade=false
  '';

  journaldRatelimit = pkgs.writeText "50-fleet-ratelimit.conf" ''
    # Managed by Crewship (Nix).
    [Journal]
    RateLimitIntervalSec=30s
    RateLimitBurst=1000
  '';

  journaldRatelimitApply = pkgs.writeShellApplication {
    name = "crewship-journald-ratelimit";
    runtimeInputs = [ pkgs.coreutils ];
    text = builtins.readFile ../../blueprint/maintenance/crewship-journald-ratelimit;
  };

  voxlServeScript = pkgs.writeShellScript "crewship-voxl-serve" ''
    set -euo pipefail
    tailnet_host=${lib.escapeShellArg (if cs.host.tailnetHost != null then cs.host.tailnetHost else "")}
    if [ -z "$tailnet_host" ]; then
      status_json=$(${tailscaleBin} status --json 2>/dev/null || true)
      if [ -z "$status_json" ]; then
        echo "crewship-voxl-serve: tailscaled not ready yet; will retry" >&2
        exit 1
      fi
      tailnet_host=$(printf '%s' "$status_json" | ${pkgs.jq}/bin/jq -r '
        if .BackendState == "Running" and ((.CertDomains // []) | length > 0)
        then (.Self.DNSName // "" | sub("\\.$"; ""))
        else ""
        end
      ')
      if [ -z "$tailnet_host" ]; then
        echo "crewship-voxl-serve: tailnet not running with HTTPS certs yet; will retry" >&2
        exit 1
      fi
    fi

    port=${lib.escapeShellArg voxlWebPort}
    target="http://127.0.0.1:$port"
    serve_json=$(${tailscaleBin} serve status --json 2>/dev/null || printf '{}')
    existing=$(printf '%s' "$serve_json" | ${pkgs.jq}/bin/jq -r --arg k "$tailnet_host:$port" '
      (.Web[$k].Handlers["/"].Proxy // "")
    ')
    has_other=$(printf '%s' "$serve_json" | ${pkgs.jq}/bin/jq -r --arg k "$tailnet_host:$port" '
      if (.Web[$k].Handlers // {} | length) > 0 then "1" else "0" end
    ')
    if [ "$existing" = "$target" ]; then
      exit 0
    fi
    if [ "$has_other" = "1" ]; then
      echo "crewship-voxl-serve: tailscale serve already uses HTTPS port $port for something else" >&2
      exit 1
    fi
    ${pkgs.coreutils}/bin/timeout 60 ${tailscaleBin} serve --bg "--https=$port" "$target"
  '';
in
{
  environment.systemPackages =
    lib.optionals desktopOn pkgSets.desktop
    ++ lib.optionals (chromeConfigOn || fleetBrowsersOn) [ pkgs.chromium ]
    ++ lib.optionals fleetBrowsersOn pkgSets.voxlRuntime;

  environment.etc =
    lib.optionalAttrs chromeConfigOn {
      "default/google-chrome".source = googleChromeDefault;
    }
    // lib.optionalAttrs (chromeConfigOn || fleetBrowsersOn) {
      "apparmor.d/crewship-nix-chromium".source = chromiumAppArmorProfile;
    }
    // lib.optionalAttrs fleetBrowsersOn {
      "systemd/journald.conf.d/50-fleet-ratelimit.conf".source = journaldRatelimit;
    };

  systemd.services =
    lib.optionalAttrs ((chromeConfigOn || fleetBrowsersOn) && startServices) {
      crewship-chromium-apparmor = {
        description = "Load AppArmor userns profile for Nix Chromium (Crewship managed)";
        wantedBy = [ "system-manager.target" ];
        restartTriggers = [ chromiumAppArmorProfile ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "/bin/sh -c 'if [ -x /sbin/apparmor_parser ] && [ -d /sys/kernel/security/apparmor ]; then /sbin/apparmor_parser -r /etc/apparmor.d/crewship-nix-chromium; fi'";
        };
      };
    }
    // lib.optionalAttrs (fleetBrowsersOn && startServices) {
      crewship-journald-ratelimit = {
        description = "Restart journald after fleet rate-limit drop-in changes (Crewship managed)";
        wantedBy = [ "system-manager.target" ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${journaldRatelimitApply}/bin/crewship-journald-ratelimit ${journaldRatelimit}";
        };
      };
    }
    // lib.optionalAttrs (fleetBrowsersOn && tailscaleOn && startServices) {
      crewship-voxl-serve = {
        description = "Publish the permanent voxl fleet browser tier over tailscale serve (Crewship managed)";
        after = [ "tailscaled.service" "crewship-tailscaled.service" "network-online.target" ];
        wantedBy = [ "system-manager.target" ];
        unitConfig.StartLimitIntervalSec = 0;
        serviceConfig = {
          Type = "simple";
          RemainAfterExit = true;
          Restart = "on-failure";
          RestartSec = "30";
          ExecStart = voxlServeScript;
        };
      };
    };
}
