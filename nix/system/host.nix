# Host settings, shared by the system (system-manager) and home (home-manager) configs.
# `crewship.config` is the `crewship:` document of `.local/host.yml`.
{ lib, config, pkgs, ... }:
let
  inherit (lib) mkOption types;
  cfg = config.crewship;
  # blueprint/config/default.yml profiles.
  profileDefaults = {
    agents = true; development = false; sgrep = false; firstmate = true; docker = false; tailscale = false;
    desktop = false; fleet_guards = false; project_databases = false; jj = false; fdu = false; vphone = false;
    fleet_browsers = false; chat = false; gateway = false; forgejo = false;
  };
  docDefaults = {
    schema_version = 1;
    user = "crew";
    home = "/home/crew";
    workspace = "/home/crew/Dev";
    data_dir = "";
    start_services = true;
    enable_linger = true;
    profiles = profileDefaults;
    browser_prune = { enabled = true; idle_seconds = 7200; poll_seconds = 300; max_gap_seconds = 900; };
    firstmate = { url = "https://github.com/kunchenguid/firstmate.git"; backend = "rex"; };
    desktop = { display = 1; novnc_port = 6080; geometry = "1440x900"; };
    infinitary = { account = ""; };
  };
  doc = docDefaults // cfg.config // {
    profiles = profileDefaults // (cfg.config.profiles or { });
    browser_prune = docDefaults.browser_prune // (cfg.config.browser_prune or { });
    firstmate = docDefaults.firstmate // (cfg.config.firstmate or { });
    desktop = docDefaults.desktop // (cfg.config.desktop or { });
    infinitary = docDefaults.infinitary // (cfg.config.infinitary or { });
  };
  on = name: (doc.profiles.${name} or false);
  memoryCapsLib = import ./memory-caps-lib.nix { inherit lib; };
  memoryCapsOn = (((cfg.config.fleet or { }).memory_caps or { }).enabled or true);
  memoryCaps = memoryCapsLib.compute {
    memtotal_mb = cfg.facts.memtotal_mb or null;
    swaptotal_mb = cfg.facts.swaptotal_mb or null;
    levels = (cfg.config.fleet or { }).memory_caps or { };
  };
  startServices = doc.start_services or true;
  supportedUbuntu = [ "24.04" "26.04" ];
  archMap = { x86_64 = "x86_64"; amd64 = "x86_64"; aarch64 = "aarch64"; arm64 = "aarch64"; };
  normalizedArch = archMap.${cfg.host.architecture} or cfg.host.architecture;
  imessageDoc = if builtins.isAttrs (doc.imessage or null) then doc.imessage else { };
  canonicalPathRe = "^/([A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+$";
  credNameRe = "^[A-Za-z0-9][A-Za-z0-9_.-]*$";
  # nix/system/nixos.nix sets the distribution: a NixOS host has no /usr/bin or /usr/sbin, and its admin group is wheel.
  nixos = cfg.host.distribution == "NixOS";
  sw = "/run/current-system/sw/bin";

  checks = [
    {
      assertion = (doc.schema_version or 1) == 1;
      message = "crewship.config.schema_version must be 1";
    }
    {
      assertion = builtins.isString doc.user && doc.user != "";
      message = "crewship.config.user must be a non-empty string";
    }
    {
      assertion = builtins.isString doc.home && lib.hasPrefix "/" doc.home && !(lib.elem doc.home [ "/" "/root" "/home" ]);
      message = "crewship.config.home must be an absolute path and not /, /root, or /home (got ${toString doc.home})";
    }
    {
      assertion = builtins.isString doc.workspace && lib.hasPrefix "/" doc.workspace;
      message = "crewship.config.workspace must be an absolute path (got ${toString doc.workspace})";
    }
    {
      assertion = builtins.isAttrs (cfg.config.profiles or { });
      message = "crewship.config.profiles must be an attribute set";
    }
    {
      assertion = builtins.isAttrs (cfg.config.browser_prune or { });
      message = "crewship.config.browser_prune must be an attribute set";
    }
    {
      assertion = builtins.isAttrs (cfg.config.firstmate or { });
      message = "crewship.config.firstmate must be an attribute set";
    }
    {
      assertion = builtins.isAttrs (cfg.config.desktop or { });
      message = "crewship.config.desktop must be an attribute set";
    }
    {
      assertion = builtins.isAttrs (cfg.config.infinitary or { });
      message = "crewship.config.infinitary must be an attribute set";
    }
    {
      assertion = !(cfg.config ? rex) || builtins.isAttrs cfg.config.rex;
      message = "crewship.config.rex must be an attribute set";
    }
    {
      assertion =
        let rex = if builtins.isAttrs (doc.rex or null) then doc.rex else { }; in
        !(rex ? channel) || rex.channel == "stable";
      message = "crewship.config.rex.channel must be stable";
    }
    {
      assertion =
        let rex = if builtins.isAttrs (doc.rex or null) then doc.rex else { }; in
        !(rex ? tailnet_hostname)
        || (builtins.isString rex.tailnet_hostname
            && builtins.match "^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$" rex.tailnet_hostname != null);
      message = "crewship.config.rex.tailnet_hostname must be a lowercase DNS label";
    }
    {
      assertion = builtins.isAttrs (cfg.config.fleet or { });
      message = "crewship.config.fleet must be an attribute set";
    }
    {
      assertion =
        let account = doc.infinitary.account or ""; in
        builtins.isString account
        && (account == "" || builtins.match "^[a-z_][a-z0-9_-]{0,31}$" account != null);
      message = "crewship.config.infinitary.account must be empty or a valid account name";
    }
    {
      assertion = doc.data_dir != "auto";
      message = "crewship.config.data_dir: set the resolved path (\"\" for none), not auto";
    }
    {
      assertion = doc.data_dir == "" || builtins.match canonicalPathRe doc.data_dir != null;
      message = "crewship.config.data_dir must be empty or a canonical absolute path (got ${toString doc.data_dir})";
    }
    {
      assertion = cfg.host.uid > 0;
      message = "crewship.host.uid must be a positive non-root integer (got ${toString cfg.host.uid})";
    }
    {
      assertion = builtins.isString cfg.host.group && cfg.host.group != "";
      message = "crewship.host.group must be a non-empty string";
    }
    {
      assertion = archMap ? ${cfg.host.architecture};
      message = "crewship.host.architecture ${toString cfg.host.architecture} is not supported; use x86_64 or aarch64";
    }
    {
      assertion = cfg.host.allowUnsupportedOs || nixos
        || (cfg.host.distribution == "Ubuntu" && lib.elem cfg.host.distributionVersion supportedUbuntu);
      message = "Crewship targets NixOS and Ubuntu 24.04 / 26.04; host reports ${cfg.host.distribution} ${cfg.host.distributionVersion}. Set crewship.host.allowUnsupportedOs = true to override.";
    }
    {
      assertion = !cfg.rustRamDisk.enable
        || builtins.match canonicalPathRe cfg.rustRamDisk.mountPoint != null;
      message = "crewship.rustRamDisk.mountPoint must be a canonical non-root absolute path (got ${toString cfg.rustRamDisk.mountPoint})";
    }
    {
      assertion = !cfg.rustRamDisk.enable || cfg.rustRamDisk.uid > 0;
      message = "crewship.rustRamDisk.uid must be a positive non-root integer (got ${toString cfg.rustRamDisk.uid})";
    }
    {
      assertion = !memoryCapsOn || memoryCaps.enoughRam;
      message = "crewship.config.fleet.memory_caps needs more than ${toString memoryCaps.reserveMiB} MiB of RAM for the host reserve plus 1 GiB for crew runs; this host has ${toString memoryCaps.memTotalMiB} MiB (crewship.facts.memtotal_mb)";
    }
    {
      assertion = !memoryCapsOn || memoryCaps.swapKnown;
      message = "crewship.config.fleet.memory_caps needs crewship.facts.swaptotal_mb";
    }
    {
      assertion = !memoryCapsOn || !memoryCaps.enoughRam || memoryCapsLib.levelsOk memoryCaps;
      message = "crewship.config.fleet.memory_caps needs earlyoom_kill_mib (${toString memoryCaps.earlyoomKillMiB}) <= earlyoom_mib (${toString memoryCaps.earlyoomTriggerMiB}) < RAM (${toString memoryCaps.memTotalMiB} MiB)";
    }
    {
      assertion = !cfg.blaze.enable
        || (builtins.match canonicalPathRe cfg.blaze.home != null && !(lib.elem cfg.blaze.home [ "/" "/root" "/home" ]));
      message = "crewship.blaze.home must be a canonical non-root absolute path (got ${toString cfg.blaze.home})";
    }
    {
      assertion = !cfg.blaze.enable || cfg.blaze.uid > 0;
      message = "crewship.blaze.uid must be a positive non-root integer (got ${toString cfg.blaze.uid})";
    }
    {
      assertion = !cfg.blaze.enable || (builtins.isString cfg.blaze.group && cfg.blaze.group != "");
      message = "crewship.blaze.group must be a non-empty string";
    }
    {
      assertion = !cfg.blaze.enable
        || (builtins.match canonicalPathRe cfg.blaze.cacheMount != null
            && !(lib.elem cfg.blaze.cacheMount [ "/" "/root" "/home" "/tmp" "/var" "/var/tmp" "/dev/shm" ])
            && cfg.blaze.cacheMount != cfg.blaze.home
            && !(lib.hasPrefix "${cfg.blaze.home}/" cfg.blaze.cacheMount));
      message = "crewship.blaze.cacheMount must be a canonical root-owned path outside crewship.blaze.home (got ${toString cfg.blaze.cacheMount})";
    }
    {
      assertion =
        builtins.isString cfg.imessage.credentialName
        && builtins.match credNameRe cfg.imessage.credentialName != null
        && !(lib.hasInfix ".." cfg.imessage.credentialName);
      message = "crewship.imessage.credentialName must be a valid systemd credential name (got ${toString cfg.imessage.credentialName})";
    }
    {
      assertion =
        builtins.isString cfg.imessage.credentialFile
        && builtins.match canonicalPathRe cfg.imessage.credentialFile != null
        && !(lib.elem ".." (lib.splitString "/" cfg.imessage.credentialFile));
      message = "crewship.imessage.credentialFile must be a canonical absolute path without '..' (got ${toString cfg.imessage.credentialFile})";
    }
    {
      assertion = cfg.imessage.port >= 1024 && cfg.imessage.port <= 65535;
      message = "crewship.imessage.port must be between 1024 and 65535 (got ${toString cfg.imessage.port})";
    }
    {
      assertion =
        cfg.imessage.alertRelayCmd == null
        || (builtins.isString cfg.imessage.alertRelayCmd
            && !(lib.hasInfix "\n" cfg.imessage.alertRelayCmd)
            && !(lib.hasInfix "\r" cfg.imessage.alertRelayCmd)
            && builtins.match "[ \t]*" cfg.imessage.alertRelayCmd == null);
      message = "crewship.imessage.alertRelayCmd must be null or a non-empty single-line command";
    }
  ];
  repo = lib.fileset.toSource {
    root = ../..;
    fileset = lib.fileset.unions [ ../../blueprint ../../apps ../../tools ../../scripts ../../docs/validation-postmortems.md ];
  };
  caBundle = pkgs.callPackage ../pkgs/ca-bundle.nix { };
  callPkg = lib.callPackageWith (pkgs // { ca-bundle = caBundle; callPackage = callPkg; });
in
{
  imports = [ ./agents.nix ./ci.nix ./edge.nix ];

  options.crewship = {
    config = mkOption {
      type = types.attrsOf types.anything;
      default = { };
      description = "The host's `crewship:` document, merged over blueprint/config/default.yml.";
    };
    host = {
      uid = mkOption {
        type = types.int;
        default = cfg.config.uid or 1000;
        description = "Numeric UID of the Crewship account (replaces runtime `id -u` probe).";
      };
      group = mkOption {
        type = types.str;
        default = cfg.config.group or doc.user;
        description = "Primary group of the Crewship account (replaces runtime `id -gn` probe).";
      };
      architecture = mkOption {
        type = types.str;
        default = cfg.facts.architecture or "x86_64";
        description = "Host CPU architecture: x86_64/amd64 or aarch64/arm64.";
      };
      distribution = mkOption {
        type = types.str;
        default = cfg.facts.distribution or "Ubuntu";
        description = "Host Linux distribution name.";
      };
      distributionVersion = mkOption {
        type = types.str;
        default = cfg.facts.distribution_version or (
          if (cfg.facts.distribution_release or "noble") == "resolute" then "26.04" else "24.04"
        );
        description = "Host distribution version (24.04 or 26.04 for Ubuntu).";
      };
      allowUnsupportedOs = mkOption {
        type = types.bool;
        default = false;
        description = "Allow building on a distribution or release outside NixOS and Ubuntu 24.04 / 26.04.";
      };
      dataMount = mkOption {
        type = types.str;
        default = doc.data_dir;
        description = "Mountpoint backing crewship.config.data_dir when bounded syslog is enabled.";
      };
      userSudo = mkOption {
        type = types.bool;
        default = false;
        description = "Grant sudo group membership to the Crewship account when explicitly requested.";
      };
      manageProfilePath = mkOption {
        type = types.bool;
        default = true;
        description = "Manage shell PATH and environment variables via home-manager.";
      };
      sshPorts = mkOption {
        type = types.listOf types.port;
        default = [ 22 ];
        description = "SSH TCP ports to allow in the host firewall (never probed from sshd -T at apply time).";
      };
      tailnetAddress = mkOption {
        type = types.nullOr types.str;
        default = null;
        description = "This host's Tailscale IPv4 or IPv6 address (for listener-watch, mac_ssh, and optional sshd ListenAddress).";
      };
      tailnetHost = mkOption {
        type = types.nullOr types.str;
        default = null;
        description = "This host's Tailscale MagicDNS hostname (for publishing voxl over tailscale serve).";
      };
    };
    lockdown = {
      privateHomeAndTokens = mkOption {
        type = types.bool;
        default = true;
        description = "Enforce mode 0700 on the account home and token directories.";
      };
      sysctl = mkOption {
        type = types.bool;
        default = true;
        description = "Enforce fs.suid_dumpable=0 and log_martians=1 via sysctl.";
      };
      ciJitRunners = mkOption {
        type = types.bool;
        default = true;
        description = "Run one-job JIT CI runners under per-repository ci-* system users with no sudo.";
      };
      serviceSandbox = mkOption {
        type = types.bool;
        default = true;
        description = "Run CI services under dedicated svc-* system users with the systemd sandbox block.";
      };
      encryptedCredentialsDir = mkOption {
        type = types.str;
        default = "/etc/credstore.encrypted";
        description = "Directory holding systemd-creds encrypted credential files.";
      };
      firewall = {
        enable = mkOption {
          type = types.bool;
          default = startServices;
          description = "Install and load the boot-persisted nftables host firewall.";
        };
        sshOnTailnetOnly = mkOption {
          type = types.bool;
          default = false;
          description = "Restrict inbound SSH accepts to tailscale0 only (requires profiles.tailscale).";
        };
        listenerWatch = {
          enable = mkOption {
            type = types.bool;
            default = startServices;
            description = "Run the 5-minute root listener-watch timer (SCR-581 fix 4) that alerts on unexpected listening sockets.";
          };
          extraAllowedPatterns = mkOption {
            type = types.listOf types.str;
            default = [ ];
            description = "Additional extended regex patterns permitted by crewship-listen-watch.";
          };
        };
      };
      sshd = {
        enable = mkOption {
          type = types.bool;
          default = startServices;
          description = "Write hardened OpenSSH daemon settings (SCR-581 fix 11) to /etc/ssh/sshd_config.d/00-crewship-hardening.conf.";
        };
        passwordAuthentication = mkOption {
          type = types.bool;
          default = false;
          description = "OpenSSH PasswordAuthentication setting.";
        };
        kbdInteractiveAuthentication = mkOption {
          type = types.bool;
          default = false;
          description = "OpenSSH KbdInteractiveAuthentication setting.";
        };
        permitRootLogin = mkOption {
          type = types.enum [ "no" "prohibit-password" "yes" ];
          default = "no";
          description = "OpenSSH PermitRootLogin setting.";
        };
        x11Forwarding = mkOption {
          type = types.bool;
          default = false;
          description = "OpenSSH X11Forwarding setting.";
        };
        allowAgentForwarding = mkOption {
          type = types.bool;
          default = false;
          description = "OpenSSH AllowAgentForwarding setting.";
        };
        allowTcpForwarding = mkOption {
          type = types.nullOr (types.enum [ "yes" "no" "all" "local" "remote" ]);
          default = null;
          description = "Optional OpenSSH AllowTcpForwarding setting (null leaves sshd default so local tunnels like noVNC work unless locked down).";
        };
        maxAuthTries = mkOption {
          type = types.ints.positive;
          default = 3;
          description = "OpenSSH MaxAuthTries setting.";
        };
        loginGraceTime = mkOption {
          type = types.ints.positive;
          default = 30;
          description = "OpenSSH LoginGraceTime in seconds.";
        };
        listenAddress = mkOption {
          type = types.nullOr types.str;
          default = null;
          description = "Optional OpenSSH ListenAddress (for example crewship.host.tailnetAddress for tailnet-only SSH).";
        };
        ports = mkOption {
          type = types.listOf types.port;
          default = cfg.host.sshPorts;
          description = "SSH ports configured in 00-crewship-hardening.conf (defaults to crewship.host.sshPorts).";
        };
      };
    };
    rustRamDisk = {
      enable = mkOption {
        type = types.bool;
        default = true;
        description = "Mount a capped tmpfs for Rust builds and prune it hourly on hosts meeting minMemory.";
      };
      mountPoint = mkOption {
        type = types.str;
        default = "/var/cache/infinitary-rust-build";
        description = "Mount point for the Rust build tmpfs.";
      };
      size = mkOption {
        type = types.str;
        default = "24G";
        description = "Size cap passed to tmpfs mount options.";
      };
      minMemory = mkOption {
        type = types.str;
        default = "240G";
        description = "Minimum host RAM for systemd ConditionMemory=>= (240G matches 256 GB hosts reporting ~247 GiB).";
      };
      uid = mkOption {
        type = types.int;
        default = cfg.host.uid;
        description = "Numeric UID of the crew-session account owning the tmpfs and running the prune service.";
      };
    };
    blaze = {
      enable = mkOption {
        type = types.bool;
        default = normalizedArch == "x86_64";
        description = "Install Blaze 0.20261105.4, mount a 16 GiB RAM-backed XFS (reflink=1) cache on hosts meeting minMemory, link the offline toolchain at boot, and prune old Blaze build outputs while enforcing a hard output size cap every minute.";
      };
      outputMaxBytes = mkOption {
        type = types.int;
        default = 32 * 1024 * 1024 * 1024;
        description = "Maximum total bytes of prunable Blaze build outputs per account; the guard removes the oldest unused outputs until the total fits.";
      };
      outputMaxAgeMinutes = mkOption {
        type = types.int;
        default = 720;
        description = "Age in minutes after which unused Blaze build outputs are pruned.";
      };
      home = mkOption {
        type = types.str;
        default = doc.home;
        description = "Home directory of the crew-session account whose ~/.cache/blaze and ~/.blaze/toolchains are managed.";
      };
      uid = mkOption {
        type = types.int;
        default = cfg.host.uid;
        description = "Numeric UID of the crew-session account owning the Blaze cache and running the boot seed and prune services.";
      };
      group = mkOption {
        type = types.str;
        default = cfg.host.group;
        description = "Primary group of the crew-session account owning the Blaze cache and toolchain directories.";
      };
      minMemory = mkOption {
        type = types.str;
        default = "240G";
        description = "Minimum host RAM for systemd ConditionMemory=>= on the Blaze RAM-backed XFS cache.";
      };
      cacheMount = mkOption {
        type = types.str;
        default = "/var/cache/infinitary-blaze";
        description = "Root-owned mount point outside crewship.blaze.home for the loopback XFS Blaze cache.";
      };
    };
    imessage = {
      credentialName = mkOption {
        type = types.str;
        default = imessageDoc.credential_name or "photon-project-secret";
        description = "Systemd encrypted credential name loaded by the iMessage bridge slot unit.";
      };
      credentialFile = mkOption {
        type = types.str;
        default = imessageDoc.credential_file or "${doc.home}/.config/credstore.encrypted/${cfg.imessage.credentialName}.cred";
        description = "Path to the encrypted systemd user credential file holding the Photon project secret.";
      };
      port = mkOption {
        type = types.ints.between 1024 65535;
        default = imessageDoc.port or 8765;
        description = "Loopback TCP port served by the active iMessage bridge slot and probed by health checks.";
      };
      alertRelayCmd = mkOption {
        type = types.nullOr types.str;
        default = imessageDoc.alert_relay_cmd or null;
        description = "Optional out-of-band alert relay command passed as FM_IMESSAGE_ALERT_RELAY_CMD.";
      };
    };
    facts = mkOption {
      type = types.attrsOf types.anything;
      default = { };
      description = "Facts read from the host when its flake is written: architecture, processor_vcpus, memtotal_mb, swaptotal_mb, distribution_release.";
    };
    vars = mkOption {
      type = types.attrsOf types.anything;
      default = { };
      description = "Extra host variables, such as path overrides (crewship_runner_up_state_dir, crewship_docker_data_root).";
    };
  };

  config.assertions = checks;

  config._module.args.cs = {
    inherit doc on repo callPkg nixos;
    paths =
      if nixos then { bash = "${sw}/bash"; nologin = "${sw}/nologin"; systemctl = "${sw}/systemctl"; systemdCreds = "${sw}/systemd-creds"; sudoGroup = "wheel"; }
      else { bash = "/bin/bash"; nologin = "/usr/sbin/nologin"; systemctl = "/usr/bin/systemctl"; systemdCreds = "/usr/bin/systemd-creds"; sudoGroup = "sudo"; };
    vars = cfg.vars;
    host = cfg.host // { architecture = normalizedArch; };
    lockdown = cfg.lockdown;
    rustRamDisk = cfg.rustRamDisk;
    mkLink = name: target:
      lib.mkForce (pkgs.runCommand "link-${name}" { } "ln -s ${lib.escapeShellArg target} $out");
    blaze = cfg.blaze;
    imessage = cfg.imessage;
  };
}
