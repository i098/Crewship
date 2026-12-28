# A full NixOS host from the same modules as a system-manager host (docs/agent-host-move.md#nixos-hosts): the flake's
# nixosModules.default. A host adds its own hardware, boot and system.stateVersion modules and its crewship document.
# One system generation then holds the system and the crew home (home-manager as a NixOS module), so one
# switch-to-configuration switches both and one profile rollback takes both back (blueprint/maintenance/crewship-nixos-switch).
# The area modules write system-manager options; this module gives them their NixOS meaning.
{ home-manager }:
{ config, lib, pkgs, ... }:
let
  inherit (lib) mkOption types;
  cfg = config.crewship;
  user = cfg.config.user or "crew";
  sshd = cfg.lockdown.sshd;
  assertions = lib.filterAttrs (_: a: a.enable) config.system-manager.preActivationAssertions;
in
{
  imports = [ ./base.nix home-manager.nixosModules.home-manager ];

  options = {
    system-manager.allowAnyDistro = mkOption {
      type = types.bool;
      default = true;
      description = "Read by system-manager only; a NixOS host is its own distribution.";
    };
    system-manager.preActivationAssertions = mkOption {
      type = types.attrsOf (types.submodule ({ name, ... }: {
        options = {
          enable = lib.mkEnableOption "the assertion";
          name = mkOption { type = types.str; default = name; };
          script = mkOption { type = types.str; };
        };
      }));
      default = { };
      description = "Checks that refuse a switch; on NixOS they run as system.preSwitchChecks.";
    };
    # NixOS replaces a file it did not link itself on its own, so the system-manager flag changes nothing here.
    environment.etc = mkOption {
      type = types.attrsOf (types.submodule {
        options.replaceExisting = mkOption { type = types.bool; default = false; };
      });
    };
  };

  config = {
    assertions =
      let
        forbidden = lib.filter
          (name: lib.hasPrefix "systemd/user/" name || lib.hasPrefix "systemd/system/" name)
          (lib.attrNames config.environment.etc);
      in
      [
        {
          assertion = forbidden == [ ];
          message = "NixOS hosts must install systemd/user and systemd/system drop-ins through systemd.packages, not environment.etc: ${lib.concatStringsSep ", " forbidden}";
        }
      ];

    crewship.facts = {
      distribution = "NixOS";
      distribution_version = config.system.nixos.release;
    };

    nix.settings.experimental-features = lib.mkDefault [ "nix-command" "flakes" ];

    system.preSwitchChecks = lib.mapAttrs' (_: a: lib.nameValuePair a.name a.script) assertions;

    # The area units are wanted by system-manager.target. Keeping that target on NixOS keeps one unit text for
    # both kinds of host, and crewship-verify and crewship-pull read the same target for health.
    systemd.targets.system-manager = {
      description = "Crewship managed units";
      wantedBy = [ "multi-user.target" ];
    };

    # Ubuntu's ca-certificates.conf does not exist here, so crewship-ca-trust has nothing to do. The system bundle is the
    # one Ubuntu hosts trust, with every emSign and eMudhra root removed (GHSA-6q48-6c7w-9gw2). Not
    # caCertificateBlacklist: it keeps a listed root as a TRUSTED CERTIFICATE with serverAuth rejected, which a TLS stack
    # that reads only the certificate (Go, rustls) still trusts.
    environment.etc = lib.genAttrs [ "ssl/certs/ca-certificates.crt" "ssl/certs/ca-bundle.crt" "pki/tls/certs/ca-bundle.crt" ]
      (_: { source = lib.mkForce "${pkgs.callPackage ../pkgs/ca-bundle.nix { }}/etc/ssl/certs/ca-bundle.crt"; });

    # crewship-firewall is the only host firewall, as it is with UFW stopped on Ubuntu.
    networking.firewall.enable = lib.mkIf cfg.lockdown.firewall.enable (lib.mkDefault false);

    # NixOS's sshd_config has no sshd_config.d include, so the hardening goes into the NixOS sshd settings.
    services.openssh = lib.mkIf sshd.enable {
      enable = lib.mkDefault true;
      ports = sshd.ports;
      listenAddresses = lib.optional (sshd.listenAddress != null) { addr = sshd.listenAddress; };
      settings = {
        PasswordAuthentication = sshd.passwordAuthentication;
        KbdInteractiveAuthentication = sshd.kbdInteractiveAuthentication;
        PermitRootLogin = sshd.permitRootLogin;
        X11Forwarding = sshd.x11Forwarding;
        AllowAgentForwarding = sshd.allowAgentForwarding;
        MaxAuthTries = sshd.maxAuthTries;
        LoginGraceTime = sshd.loginGraceTime;
      } // lib.optionalAttrs (sshd.allowTcpForwarding != null) { AllowTcpForwarding = sshd.allowTcpForwarding; };
    };

    home-manager = {
      useGlobalPkgs = true;
      # The home packages go into the system generation, so a system rollback also takes them back.
      useUserPackages = true;
      users.${user}.imports = [
        ../home/crew.nix
        { crewship = { inherit (cfg) config facts vars; }; }
      ];
    };
  };
}
