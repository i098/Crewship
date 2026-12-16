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
  };
  doc = docDefaults // cfg.config // {
    profiles = profileDefaults // (cfg.config.profiles or { });
    browser_prune = docDefaults.browser_prune // (cfg.config.browser_prune or { });
    firstmate = docDefaults.firstmate // (cfg.config.firstmate or { });
    desktop = docDefaults.desktop // (cfg.config.desktop or { });
  };
  on = name: (doc.profiles.${name} or false);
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
        || (builtins.match canonicalPathRe cfg.rustRamDisk.mountPoint != null && cfg.rustRamDisk.mountPoint != "/");
      message = "crewship.rustRamDisk.mountPoint must be a canonical non-root absolute path (got ${toString cfg.rustRamDisk.mountPoint})";
    }
    {
      assertion = !cfg.rustRamDisk.enable || (builtins.isString cfg.rustRamDisk.owner && cfg.rustRamDisk.owner != "");
      message = "crewship.rustRamDisk.owner must be a non-empty string";
    }
    {
      assertion = !cfg.rustRamDisk.enable || (builtins.isString cfg.rustRamDisk.group && cfg.rustRamDisk.group != "");
      message = "crewship.rustRamDisk.group must be a non-empty string";
    }
    {
      assertion = !cfg.rustRamDisk.enable || cfg.rustRamDisk.uid > 0;
      message = "crewship.rustRamDisk.uid must be a positive non-root integer (got ${toString cfg.rustRamDisk.uid})";
    }
    {
      assertion = !cfg.rustRamDisk.enable || cfg.rustRamDisk.gid == null || cfg.rustRamDisk.gid > 0;
      message = "crewship.rustRamDisk.gid must be null or a positive non-root integer";
    }
    {
      assertion = !cfg.rustRamDisk.enable || (cfg.rustRamDisk.ageMinutes > 0 && cfg.rustRamDisk.incrementalMinutes > 0);
      message = "crewship.rustRamDisk.ageMinutes and incrementalMinutes must be positive";
    }
    {
      assertion = !cfg.rustRamDisk.enable
        || (cfg.rustRamDisk.lowPercent >= 0 && cfg.rustRamDisk.lowPercent < cfg.rustRamDisk.highPercent && cfg.rustRamDisk.highPercent <= 100);
      message = "crewship.rustRamDisk requires 0 <= lowPercent < highPercent <= 100";
    }
  ];

  repo = lib.fileset.toSource {
    root = ../..;
    fileset = lib.fileset.unions [ ../../blueprint ../../apps ../../tools ../../scripts ../../docs/validation-postmortems.md ];
  };
  python = pkgs.python3.withPackages (p: [ p.jinja2 p.pyyaml ]);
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
      inodes = mkOption {
        type = types.str;
        default = "2M";
        description = "Inode limit (nr_inodes) passed to tmpfs mount options.";
      };
      minMemory = mkOption {
        type = types.str;
        default = "240G";
        description = "Minimum host RAM for systemd ConditionMemory=>= (240G matches 256 GB hosts reporting ~247 GiB).";
      };
      owner = mkOption {
        type = types.str;
        default = doc.user;
        description = "Account owning the tmpfs and running the prune service.";
      };
      group = mkOption {
        type = types.str;
        default = cfg.host.group;
        description = "Primary group owning the tmpfs and running the prune service.";
      };
      uid = mkOption {
        type = types.int;
        default = cfg.host.uid;
        description = "Numeric UID passed to the tmpfs mount uid= option.";
      };
      gid = mkOption {
        type = types.nullOr types.int;
        default = null;
        description = "Optional numeric GID passed to the tmpfs mount gid= option.";
      };
      ageMinutes = mkOption {
        type = types.int;
        default = 1440;
        description = "Prune build files untouched for this many minutes.";
      };
      incrementalMinutes = mkOption {
        type = types.int;
        default = 360;
        description = "Prune incremental/ entries untouched for this many minutes.";
      };
      highPercent = mkOption {
        type = types.int;
        default = 80;
        description = "Start pressure pruning at or above this tmpfs usage percent.";
      };
      lowPercent = mkOption {
        type = types.int;
        default = 60;
        description = "Prune oldest files down to this tmpfs usage percent.";
      };
    };
    facts = mkOption {
      type = types.attrsOf types.anything;
      default = { };
      description = "Ansible facts still read by unported templates: architecture, processor_vcpus, memtotal_mb, distribution_release.";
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
  ];

  config.assertions = checks;

  config._module.args.cs = {
    inherit doc on repo;
    host = cfg.host // { architecture = normalizedArch; };
    lockdown = cfg.lockdown;
    rustRamDisk = cfg.rustRamDisk;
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
