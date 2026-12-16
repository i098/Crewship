# System-manager half of the edge area: Tailscale package, boot-persisted nftables firewall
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

  firewallRulesetText = mkFirewallRuleset {
    sshPorts = cs.host.sshPorts;
    tailscale = tailscaleOn;
    sshOnTailnetOnly = fw.sshOnTailnetOnly;
  };
  firewallRulesetFile = pkgs.writeText "crewship-firewall.nft" firewallRulesetText;
  nftablesConfFile = pkgs.writeText "nftables.conf" ''
    #!/usr/sbin/nft -f
    # Managed by Crewship (Nix): loads the boot-persisted host firewall ruleset.
    include "/etc/nftables.d/crewship-firewall.nft"
  '';

  listenWatchScript = pkgs.writeShellApplication {
    name = "crewship-listen-watch";
    runtimeInputs = [ pkgs.iproute2 pkgs.gawk pkgs.gnugrep pkgs.gnused pkgs.util-linux ];
    text = builtins.readFile ../../blueprint/maintenance/crewship-listen-watch;
  };

  yesNo = b: if b then "yes" else "no";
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
    ++ map (p: "Port ${toString p}") (lib.sort (a: b: a < b) (lib.unique sshd.ports))
    ++ lib.optionals (sshd.authorizedKeyFrom != [ ]) [
      "# Recommended authorized_keys prefix: from=\"${lib.concatStringsSep "," sshd.authorizedKeyFrom}\",restrict"
    ]
  ) + "\n";
  sshdConfigFile = pkgs.writeText "90-crewship-hardening.conf" sshdConfigText;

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
      "nftables.conf".source = nftablesConfFile;
    }
    // lib.optionalAttrs sshd.enable {
      "ssh/sshd_config.d/90-crewship-hardening.conf".source = sshdConfigFile;
    };

  systemd.services =
    lib.optionalAttrs (fw.enable && startServices) {
      crewship-firewall = {
        description = "Load Crewship nftables host firewall ruleset (Crewship managed)";
        before = [ "network-pre.target" ];
        wantedBy = [ "system-manager.target" "multi-user.target" ];
        restartTriggers = [ firewallRulesetFile ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${pkgs.nftables}/bin/nft -f /etc/nftables.d/crewship-firewall.nft";
        };
      };
    }
    // lib.optionalAttrs (fw.enable && fw.listenerWatch.enable && startServices) {
      crewship-listen-watch = {
        description = "Check for unexpected listening network sockets (SCR-581 fix 4, Crewship managed)";
        serviceConfig = {
          Type = "oneshot";
          Environment = [
            "CREWSHIP_TAILSCALE_ENABLED=${if tailscaleOn then "1" else "0"}"
            "CREWSHIP_TAILNET_ADDRESS=${if cs.host.tailnetAddress != null then cs.host.tailnetAddress else ""}"
            "CREWSHIP_EXTRA_ALLOWED_LISTENERS=${lib.concatStringsSep "\n" fw.listenerWatch.extraAllowedPatterns}"
          ];
          ExecStart = "${listenWatchScript}/bin/crewship-listen-watch";
        };
      };
    }
    // lib.optionalAttrs (sshd.enable && startServices) {
      crewship-sshd-reload = {
        description = "Validate and reload sshd after hardening config changes (Crewship managed)";
        wantedBy = [ "system-manager.target" ];
        restartTriggers = [ sshdConfigFile ];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = pkgs.writeShellScript "crewship-sshd-reload" ''
            set -eu
            if ! command -v sshd >/dev/null 2>&1; then
              exit 0
            fi
            sshd -t
            for svc in ssh.service sshd.service; do
              if systemctl is-active --quiet "$svc"; then
                systemctl reload "$svc"
                break
              fi
            done
          '';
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
