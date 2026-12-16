# Host settings and the renderer, shared by the system (system-manager) and home (home-manager) configs.
# `crewship.config` is the `crewship:` document that `.local/host.yml` gives Ansible. The area modules name the
# Ansible task files they still render in `crewship.tasks`, and the task files ported to native Nix in
# `crewship.ported`. `nix/render.py` skips `ported` files and fails golden checks if any unlisted task file appears.
{ lib, config, pkgs, ... }:
let
  inherit (lib) mkOption types;
  cfg = config.crewship;
  # blueprint/config/default.yml profiles; render.py fails the build when they drift.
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
  memoryCapsOn = (((cfg.config.fleet or { }).memory_caps or { }).enabled or false);
  memoryCaps = memoryCapsLib.compute {
    memtotal_mb = cfg.facts.memtotal_mb or null;
    swaptotal_mb = cfg.facts.swaptotal_mb or null;
  };
  startServices = doc.start_services or true;
  rendered = import ./render-manifest.nix { inherit lib doc; };
  supportedUbuntu = [ "24.04" "26.04" ];
  archMap = { x86_64 = "x86_64"; amd64 = "x86_64"; aarch64 = "aarch64"; arm64 = "aarch64"; };
  normalizedArch = archMap.${cfg.host.architecture} or cfg.host.architecture;
  canonicalPathRe = "^/([A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+$";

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
      assertion = cfg.host.allowUnsupportedOs
        || (cfg.host.distribution == "Ubuntu" && lib.elem cfg.host.distributionVersion supportedUbuntu);
      message = "Crewship targets Ubuntu 24.04 / 26.04; host reports ${cfg.host.distribution} ${cfg.host.distributionVersion}. Set crewship.host.allowUnsupportedOs = true to override.";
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
      message = "crewship.config.fleet.memory_caps needs more than ${toString memoryCaps.reserveMiB} MiB of RAM for the host plus 1 GiB for the account; this host has ${toString memoryCaps.memTotalMiB} MiB (crewship.facts.memtotal_mb)";
    }
    {
      assertion = !memoryCapsOn || memoryCaps.swapKnown;
      message = "crewship.config.fleet.memory_caps needs crewship.facts.swaptotal_mb";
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
      assertion = !cfg.blaze.enable || cfg.blaze.storeMaxGb > 0;
      message = "crewship.blaze.storeMaxGb must be a positive integer (got ${toString cfg.blaze.storeMaxGb})";
    }
  ];
  repo = lib.fileset.toSource {
    root = ../..;
    fileset = lib.fileset.unions [ ../../blueprint ../../apps ../../tools ../../scripts ../../docs/validation-postmortems.md ];
  };
  python = pkgs.python3.withPackages (p: [ p.jinja2 p.pyyaml ]);
  caBundle = pkgs.callPackage ../pkgs/ca-bundle.nix { };
  callPkg = lib.callPackageWith (pkgs // { ca-bundle = caBundle; callPackage = callPkg; });
in
{
  imports = [ ./agents.nix ./ci.nix ./edge.nix ./messaging.nix ./desktop.nix ./guards.nix ];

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
        description = "Allow building on a distribution or release outside Ubuntu 24.04 / 26.04.";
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
        default = true;
        description = "Install Blaze 0.20261202.1, mount its capped tmpfs store on hosts meeting minMemory, and seed toolchain records offline at boot.";
      };
      home = mkOption {
        type = types.str;
        default = doc.home;
        description = "Home directory of the crew-session account whose ~/.blaze/store and ~/.blaze/toolchain are managed.";
      };
      uid = mkOption {
        type = types.int;
        default = cfg.host.uid;
        description = "Numeric UID of the crew-session account owning the Blaze store tmpfs and running the boot seed service.";
      };
      group = mkOption {
        type = types.str;
        default = cfg.host.group;
        description = "Primary group of the crew-session account owning the Blaze store and toolchain directories.";
      };
      storeSize = mkOption {
        type = types.str;
        default = "16G";
        description = "Size cap passed to the ~/.blaze/store tmpfs mount options.";
      };
      storeMaxGb = mkOption {
        type = types.int;
        default = 12;
        description = "BLAZE_STORE_MAX_GB budget for built-in blaze gc (12 GiB evicts from 85% down to 75% inside the 16 GiB tmpfs).";
      };
      minMemory = mkOption {
        type = types.str;
        default = "240G";
        description = "Minimum host RAM for systemd ConditionMemory=>= on the Blaze store tmpfs mount.";
      };
    };
    facts = mkOption {
      type = types.attrsOf types.anything;
      default = { };
      description = "Ansible facts still read by unported templates: architecture, processor_vcpus, memtotal_mb, swaptotal_mb, distribution_release.";
    };
    vars = mkOption {
      type = types.attrsOf types.anything;
      default = { };
      description = "Extra variables, like Ansible extra vars: run-time results such as crewship_latest (the pinned releases).";
    };
    rendered = mkOption {
      type = types.str;
      internal = true;
      description = "The rendered tree of this config (system or home), for the golden checks.";
    };
    renderedHomeEntries = mkOption {
      type = types.listOf types.str;
      internal = true;
      description = "Top-level home entries from the checked-in render manifest, used instead of reading the rendered tree at evaluation time.";
    };
    renderedSystemEtc = mkOption {
      type = types.listOf types.str;
      internal = true;
      description = "Non-systemd /etc files from the checked-in render manifest, used instead of reading the rendered tree at evaluation time.";
    };
    tasks = mkOption {
      type = types.listOf types.str;
      default = [ ];
      description = "The site.yml task files the renderer still applies; area modules add theirs.";
    };
    ported = mkOption {
      type = types.listOf types.str;
      default = [ ];
      description = "Ansible task files ported to native Nix; nix/render.py skips their own tasks while still walking unported nested imports.";
    };
  };

  config.crewship.ported = [
    "preflight.yml"
    "account.yml"
    "packages.yml"
    "syslog.yml"
    "tools.yml"
    "verify.yml"
    "retired.yml"
    "nvim.yml"
    "btop.yml"
    "omp_models.yml"
    "rex.yml"
    "memory_caps.yml"
    "instagram_dm.yml"
  ];

  config.assertions = checks;
  config.crewship.renderedHomeEntries = rendered.homeEntries;
  config.crewship.renderedSystemEtc = rendered.systemEtc;

  config._module.args.cs = {
    inherit doc on repo callPkg;
    renderedHomeEntries = rendered.homeEntries;
    renderedSystemEtc = rendered.systemEtc;
    vars = cfg.vars;
    host = cfg.host // { architecture = normalizedArch; };
    lockdown = cfg.lockdown;
    rustRamDisk = cfg.rustRamDisk;
    mkLink = name: target:
      lib.mkForce (pkgs.runCommand "link-${name}" { } "ln -s ${lib.escapeShellArg target} $out");
    blaze = cfg.blaze;
    # The file tasks of `crewship.tasks` below `root` (minus `exclude`) as <out>/files, and the tasks that
    # stay at run time in <out>/unported.
    render = name: root: exclude: pkgs.runCommand "crewship-render-${name}" {
      spec = builtins.toJSON {
        inherit root exclude profileDefaults;
        tasks = lib.unique cfg.tasks;
        ported = lib.unique cfg.ported;
        vars = {
          crewship = doc;
          crewship_repo = "${repo}";
          ansible_facts = {
            architecture = normalizedArch;
            distribution = cfg.host.distribution;
            distribution_version = cfg.host.distributionVersion;
            user_id = doc.user;
          } // cfg.facts;
          ansible_managed = "Crewship managed (Nix)";
          crewship_group = cfg.host.group;
          crewship_user_uid = toString cfg.host.uid;
          crewship_account_ready = true;
          # A switch removes the files of the old generation itself, so no retired asset is left to find.
          crewship_retired_found.existing = [ ];
        } // cfg.vars;
      };
      passAsFile = [ "spec" ];
    } "${python}/bin/python3 ${../render.py} ${repo} $specPath $out";
  };
}
