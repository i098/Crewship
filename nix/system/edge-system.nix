# System-manager half of the edge area: Tailscale package + daemon, boot-persisted nftables firewall
# + 5-minute listener-watch timer (SCR-581 fix 4), OpenSSH hardening (SCR-581 fix 11), and Koncreet.
{ lib, config, pkgs, cs, ... }:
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

  acceptedRulesetPath = "/var/lib/crewship/firewall-accepted.nft";

  firewallLoadPkg = pkgs.writeShellApplication {
    name = "crewship-firewall-load";
    runtimeInputs = [ pkgs.coreutils pkgs.gawk pkgs.gnugrep pkgs.iproute2 pkgs.nftables ];
    text = builtins.readFile ../../blueprint/maintenance/crewship-firewall-load;
  };

  firewallReleasePkg = pkgs.writeShellApplication {
    name = "crewship-firewall-release";
    runtimeInputs = [ pkgs.coreutils pkgs.gnugrep pkgs.gnused pkgs.nftables pkgs.procps ];
    text = builtins.readFile ../../blueprint/maintenance/crewship-firewall-release;
  };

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

  sshdReloadPkg = pkgs.writeShellApplication {
    name = "crewship-sshd-reload";
    runtimeInputs = [ pkgs.gawk ];
    text = builtins.readFile ../../blueprint/maintenance/crewship-sshd-reload;
  };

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
    # NixOS's sshd_config has no sshd_config.d include: nixos.nix puts these settings in services.openssh.
    // lib.optionalAttrs (sshd.enable && !cs.nixos) {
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
        after = [ "local-fs.target" "ufw.service" ]
          ++ lib.optional (sshd.enable && !cs.nixos) "crewship-sshd-reload.service"
          # sshd -T fails without host keys, which NixOS makes at the first boot.
          ++ lib.optional cs.nixos "sshd-keygen.service";
        wantedBy = [ "multi-user.target" "system-manager.target" ];
        reloadTriggers = [ firewallRulesetFile ];
        environment = {
          CREWSHIP_SSH_PORTS = lib.concatMapStringsSep " " toString sortedSshPorts;
          CREWSHIP_FIREWALL_RULESET = "/etc/nftables.d/crewship-firewall.nft";
          CREWSHIP_FIREWALL_ACCEPTED = acceptedRulesetPath;
          CREWSHIP_NFT_BIN = "${pkgs.nftables}/bin/nft";
          CREWSHIP_SS_BIN = "${pkgs.iproute2}/bin/ss";
        } // lib.optionalAttrs cs.nixos {
          CREWSHIP_SSHD_BIN = "${config.services.openssh.package}/bin/sshd";
        };
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          # sshd -T exits with 'Missing privilege separation directory' until ssh.service makes it.
          ExecStartPre = "${pkgs.coreutils}/bin/mkdir -p -m 0755 /run/sshd";
          ExecStart = "${firewallLoadPkg}/bin/crewship-firewall-load";
          ExecReload = "${firewallLoadPkg}/bin/crewship-firewall-load";
          ExecStop = "${firewallReleasePkg}/bin/crewship-firewall-release";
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
    // lib.optionalAttrs (sshd.enable && startServices && !cs.nixos) {
      crewship-sshd-reload = {
        description = "Validate and reload sshd after hardening config changes (Crewship managed)";
        unitConfig.DefaultDependencies = false;
        after = [ "local-fs.target" ];
        wants = [ "network-pre.target" ];
        before = [ "network-pre.target" ] ++ lib.optional fw.enable "crewship-firewall.service";
        wantedBy = [ "system-manager.target" ];
        restartTriggers = [ sshdConfigFile ];
        environment = {
          CREWSHIP_SSHD_PASSWORD_AUTH = yesNo sshd.passwordAuthentication;
          CREWSHIP_SSHD_KBD_INTERACTIVE = yesNo sshd.kbdInteractiveAuthentication;
          CREWSHIP_SSHD_PERMIT_ROOT_LOGIN = sshd.permitRootLogin;
          CREWSHIP_SSHD_X11_FORWARDING = yesNo sshd.x11Forwarding;
          CREWSHIP_SSHD_ALLOW_AGENT_FORWARDING = yesNo sshd.allowAgentForwarding;
          CREWSHIP_SSHD_MAX_AUTH_TRIES = toString sshd.maxAuthTries;
          CREWSHIP_SSHD_LOGIN_GRACE_TIME = toString sshd.loginGraceTime;
        };
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          # On Ubuntu 24.04 ssh.socket is active before ssh.service ever starts, and ssh.service creates
          # /run/sshd through RuntimeDirectory; sshd -t (and -T) fail without it. crewship-firewall.service
          # creates it the same way and starts after this unit.
          ExecStartPre = "${pkgs.coreutils}/bin/mkdir -p -m 0755 /run/sshd";
          ExecStart = "${sshdReloadPkg}/bin/crewship-sshd-reload";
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
