# System-manager half of the edge area: Tailscale package + daemon, boot-persisted nftables firewall
# + 5-minute listener-watch timer (SCR-581 fix 4), OpenSSH hardening (SCR-581 fix 11), and Koncreet.
{ lib, pkgs, cs, ... }:
let
  startServices = cs.doc.start_services or true;
  tailscaleOn = cs.on "tailscale";
  fw = cs.lockdown.firewall;
  sshd = cs.lockdown.sshd;
  pkgSets = import ../pkgs/lib/pkg-sets.nix pkgs;
  koncreetPkg = cs.callPkg ../pkgs/koncreet.nix { };
  mkFirewallRuleset = import ./firewall-ruleset.nix { inherit lib; };

  sortedSshPorts = lib.sort (a: b: a < b) (lib.unique cs.host.sshPorts);
  firewallRulesetText = mkFirewallRuleset {
    sshPorts = sortedSshPorts;
    tailscale = tailscaleOn;
    sshOnTailnetOnly = fw.sshOnTailnetOnly;
  };
  firewallRulesetFile = pkgs.writeText "crewship-firewall.nft" firewallRulesetText;

  extraAllowedFile = pkgs.writeText "crewship-listen-watch-extra.txt"
    (lib.concatStringsSep "\n" fw.listenerWatch.extraAllowedPatterns);

  listenWatchScript = pkgs.writeShellApplication {
    name = "crewship-listen-watch";
    runtimeInputs = [ pkgs.iproute2 pkgs.gawk pkgs.gnugrep pkgs.gnused pkgs.util-linux ];
    text = builtins.readFile ../../blueprint/maintenance/crewship-listen-watch;
  };

  ufwMarker = "/var/lib/crewship/firewall-disabled-ufw";

  firewallLoadScript = pkgs.writeShellScript "crewship-firewall-load" ''
    set -euo pipefail
    allowed_ports=" ${lib.concatMapStringsSep " " toString sortedSshPorts} "
    sshd_bin=""
    for cand in /usr/sbin/sshd /usr/bin/sshd; do
      if [ -x "$cand" ]; then
        sshd_bin="$cand"
        break
      fi
    done

    # Guard against SSH lockout: check both sshd -T configured ports and live sshd listening ports.
    if [ -n "$sshd_bin" ]; then
      if ! sshd_cfg=$("$sshd_bin" -T 2>&1); then
        echo "crewship-firewall: refusing to load ruleset because $sshd_bin -T failed: $sshd_cfg" >&2
        exit 1
      fi
      cfg_ports=$(printf '%s\n' "$sshd_cfg" | ${pkgs.gawk}/bin/awk '$1 == "port" { print $2 }')
      if [ -z "$cfg_ports" ]; then
        echo "crewship-firewall: refusing to load ruleset because $sshd_bin -T returned no ports" >&2
        exit 1
      fi
      for p in $cfg_ports; do
        case "$allowed_ports" in
          *" $p "*) ;;
          *)
            echo "crewship-firewall: refusing to load ruleset because sshd config port $p is missing from crewship.host.sshPorts ($allowed_ports)" >&2
            exit 1
            ;;
        esac
      done
    fi

    # Also verify every live sshd listening socket port is allowed (catches Ubuntu 24.04 ssh.socket drift).
    live_ssh_ports=$(${pkgs.iproute2}/bin/ss -Htlnp 2>/dev/null | ${pkgs.gawk}/bin/awk '/users:\(\("sshd"/{ split($4, a, ":"); print a[length(a)] }' | sort -u || true)
    for p in $live_ssh_ports; do
      case "$allowed_ports" in
        *" $p "*) ;;
        *)
          echo "crewship-firewall: refusing to load ruleset because live sshd listens on port $p, missing from crewship.host.sshPorts ($allowed_ports)" >&2
          exit 1
          ;;
      esac
    done

    ${pkgs.nftables}/bin/nft -f /etc/nftables.d/crewship-firewall.nft

    # On a host taken over from Ansible, disable UFW only after the nftables table has loaded.
    if [ -x /usr/sbin/ufw ]; then
      if /usr/sbin/ufw status 2>/dev/null | ${pkgs.gnugrep}/bin/grep -q '^Status: active'; then
        /usr/sbin/ufw disable
        ${pkgs.coreutils}/bin/mkdir -p /var/lib/crewship
        ${pkgs.coreutils}/bin/touch ${ufwMarker}
      fi
    fi
  '';

  firewallStopScript = pkgs.writeShellScript "crewship-firewall-stop" ''
    set -euo pipefail
    if [ -f ${ufwMarker} ] && [ -x /usr/sbin/ufw ]; then
      /usr/sbin/ufw --force enable || true
      rm -f ${ufwMarker}
    fi
    ${pkgs.nftables}/bin/nft delete table inet crewship_firewall 2>/dev/null || true
  '';

  yesNo = b: if b then "yes" else "no";
  sortedSshdPorts = lib.sort (a: b: a < b) (lib.unique sshd.ports);
  sshdConfigText = lib.concatStringsSep "\n" (
    [
      "# Managed by Crewship (Nix): SCR-581 fix 11 OpenSSH hardening."
      "PasswordAuthentication ${yesNo sshd.passwordAuthentication}"
      "KbdInteractiveAuthentication ${yesNo sshd.kbdInteractiveAuthentication}"
      "PermitRootLogin ${sshd.permitRootLogin}"
      "X11Forwarding ${yesNo sshd.x11Forwarding}"
      "AllowAgentForwarding ${yesNo sshd.allowAgentForwarding}"
      "MaxAuthTries ${toString sshd.maxAuthTries}"
      "LoginGraceTime ${toString sshd.loginGraceTime}"
    ]
    ++ lib.optionals (sshd.allowTcpForwarding != null) [
      "AllowTcpForwarding ${sshd.allowTcpForwarding}"
    ]
    ++ lib.optionals (sshd.listenAddress != null) [
      "ListenAddress ${sshd.listenAddress}"
    ]
    ++ map (p: "Port ${toString p}") sortedSshdPorts
  ) + "\n";
  sshdConfigFile = pkgs.writeText "00-crewship-hardening.conf" sshdConfigText;

  sshdReloadScript = pkgs.writeShellScript "crewship-sshd-reload" ''
    set -euo pipefail
    sshd_bin=""
    for cand in /usr/sbin/sshd /usr/bin/sshd; do
      if [ -x "$cand" ]; then
        sshd_bin="$cand"
        break
      fi
    done
    if [ -z "$sshd_bin" ]; then
      echo "crewship-sshd-reload: sshd is not installed; skipping check and reload"
      exit 0
    fi

    "$sshd_bin" -t
    effective=$("$sshd_bin" -T)
    check_setting() {
      key="$1"
      want="$2"
      got=$(printf '%s\n' "$effective" | ${pkgs.gawk}/bin/awk -v k="$key" '$1 == k { print $2; exit }')
      if [ "$key" = "permitrootlogin" ] && [ "$want" = "prohibit-password" ] && [ "$got" = "without-password" ]; then
        return 0
      fi
      if [ "$got" != "$want" ]; then
        echo "crewship-sshd-reload: effective sshd -T $key=$got, expected $want" >&2
        exit 1
      fi
    }
    check_setting passwordauthentication ${lib.escapeShellArg (yesNo sshd.passwordAuthentication)}
    check_setting kbdinteractiveauthentication ${lib.escapeShellArg (yesNo sshd.kbdInteractiveAuthentication)}
    check_setting permitrootlogin ${lib.escapeShellArg sshd.permitRootLogin}
    check_setting x11forwarding ${lib.escapeShellArg (yesNo sshd.x11Forwarding)}
    check_setting allowagentforwarding ${lib.escapeShellArg (yesNo sshd.allowAgentForwarding)}
    check_setting maxauthtries ${lib.escapeShellArg (toString sshd.maxAuthTries)}
    check_setting logingracetime ${lib.escapeShellArg (toString sshd.loginGraceTime)}

    # On Ubuntu 24.04 socket-activated ssh.socket holds the listening port; reload generator and restart it when active.
    systemctl daemon-reload
    if systemctl is-active --quiet ssh.socket; then
      systemctl restart ssh.socket
    fi
    for svc in ssh.service sshd.service; do
      if systemctl is-active --quiet "$svc"; then
        systemctl reload "$svc"
        break
      fi
    done
  '';

  koncreetSeedFile = pkgs.writeText "koncreet.conf" ''
    # Koncreet configuration for this host, seeded once by Crewship (Nix).
    # Edit it here: switches never overwrite an existing /etc/koncreet.conf.
    # Nothing runs koncreet automatically. Run it by hand (docs/security.md):
    #   sudo koncreet doctor
    #   sudo koncreet --dry-run apply -c /etc/koncreet.conf
    #   sudo koncreet apply -c /etc/koncreet.conf
    #   sudo koncreet ssh apply
    modules=baseline,firewall,fail2ban,updates
    # Set both to the operator's login before use:
    # user=<operator login>
    # pubkey_file=/home/<operator login>/.ssh/authorized_keys
    ${if tailscaleOn then "firewall_ports=41641/udp" else "# The tailscale profile is off, so no Tailscale port or interface is opened."}
    firewall_public=false
    fail2ban_services=ssh
    auto_reboot=false
  '';
in
{
  environment.systemPackages =
    [ koncreetPkg ]
    ++ lib.optionals tailscaleOn pkgSets.tailscale
    ++ lib.optionals fw.enable [ pkgs.nftables pkgs.iproute2 ];

  environment.etc =
    lib.optionalAttrs fw.enable {
      "nftables.d/crewship-firewall.nft".source = firewallRulesetFile;
    }
    // lib.optionalAttrs sshd.enable {
      # 00- prefix sorts before cloud-init's 50-cloud-init.conf (OpenSSH uses first-match-wins).
      "ssh/sshd_config.d/00-crewship-hardening.conf".source = sshdConfigFile;
    };

  systemd.services =
    lib.optionalAttrs (tailscaleOn && startServices) {
      # On a taken-over host where Ubuntu's apt tailscaled.service exists, leave that one daemon running.
      crewship-tailscaled = {
        description = "Tailscale node agent (Crewship Nix managed)";
        after = [ "network-pre.target" ];
        wants = [ "network-pre.target" ];
        wantedBy = [ "multi-user.target" "system-manager.target" ];
        unitConfig.ConditionPathExists = "!/lib/systemd/system/tailscaled.service";
        serviceConfig = {
          Type = "notify";
          StateDirectory = "tailscale";
          StateDirectoryMode = "0700";
          RuntimeDirectory = "tailscale";
          RuntimeDirectoryMode = "0755";
          ExecStart = "${pkgs.tailscale}/bin/tailscaled --state=/var/lib/tailscale/tailscaled.state --socket=/run/tailscale/tailscaled.sock --port=41641";
          ExecStopPost = "${pkgs.tailscale}/bin/tailscaled --cleanup";
          Restart = "on-failure";
          RestartSec = "5";
        };
      };
    }
    // lib.optionalAttrs (fw.enable && startServices) {
      crewship-firewall = {
        description = "Load Crewship nftables host firewall ruleset (Crewship managed)";
        # Order after local-fs.target and ufw.service (like Ubuntu's ufw unit) and before network-pre.target
        # to avoid a boot cycle with cloud-init networking. Use ExecReload so changes reload in place without
        # dropping the existing table if the port guard refuses the new ruleset.
        unitConfig.DefaultDependencies = false;
        wants = [ "network-pre.target" ];
        before = [ "network-pre.target" ];
        after = [ "local-fs.target" "ufw.service" ] ++ lib.optional sshd.enable "crewship-sshd-reload.service";
        wantedBy = [ "multi-user.target" "system-manager.target" ];
        reloadTriggers = [ firewallRulesetFile ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = firewallLoadScript;
          ExecReload = firewallLoadScript;
          ExecStop = firewallStopScript;
        };
      };
    }
    // lib.optionalAttrs (fw.enable && fw.listenerWatch.enable && startServices) {
      crewship-listen-watch = {
        description = "Check for unexpected listening network sockets (SCR-581 fix 4, Crewship managed)";
        environment = {
          CREWSHIP_TAILSCALE_ENABLED = if tailscaleOn then "1" else "0";
          CREWSHIP_TAILNET_ADDRESS = if cs.host.tailnetAddress != null then cs.host.tailnetAddress else "";
          CREWSHIP_SSH_PORTS = lib.concatMapStringsSep " " toString sortedSshPorts;
          CREWSHIP_SSH_TAILNET_ONLY = if fw.sshOnTailnetOnly then "1" else "0";
          CREWSHIP_EXTRA_ALLOWED_FILE = "${extraAllowedFile}";
        };
        serviceConfig = {
          Type = "oneshot";
          ExecStart = "${listenWatchScript}/bin/crewship-listen-watch";
        };
      };
    }
    // lib.optionalAttrs (sshd.enable && startServices) {
      crewship-sshd-reload = {
        description = "Validate and reload sshd after hardening config changes (Crewship managed)";
        before = lib.optional fw.enable "crewship-firewall.service";
        wantedBy = [ "system-manager.target" ];
        restartTriggers = [ sshdConfigFile ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = sshdReloadScript;
        };
      };
    }
    // lib.optionalAttrs startServices {
      crewship-koncreet-seed = {
        description = "Seed /etc/koncreet.conf once if missing (Crewship managed)";
        wantedBy = [ "system-manager.target" ];
        unitConfig.ConditionPathExists = "!/etc/koncreet.conf";
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${pkgs.coreutils}/bin/install -m 0644 -o root -g root ${koncreetSeedFile} /etc/koncreet.conf";
        };
      };
    };

  systemd.timers = lib.optionalAttrs (fw.enable && fw.listenerWatch.enable && startServices) {
    crewship-listen-watch = {
      description = "Run Crewship listener watch every 5 minutes (SCR-581 fix 4, Crewship managed)";
      wantedBy = [ "timers.target" "system-manager.target" ];
      timerConfig = {
        OnBootSec = "2min";
        OnUnitActiveSec = "5min";
        Unit = "crewship-listen-watch.service";
      };
    };
  };
}
