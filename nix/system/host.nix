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
  supportedArch = [ "x86_64" "amd64" "aarch64" "arm64" ];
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
      assertion = lib.elem cfg.host.architecture supportedArch;
      message = "crewship.host.architecture ${toString cfg.host.architecture} is not supported; use x86_64 or aarch64";
    }
    {
      assertion = cfg.host.allowUnsupportedOs
        || (cfg.host.distribution == "Ubuntu" && lib.elem cfg.host.distributionVersion supportedUbuntu);
      message = "Crewship targets Ubuntu 24.04 / 26.04; host reports ${cfg.host.distribution} ${cfg.host.distributionVersion}. Set crewship.host.allowUnsupportedOs = true to override.";
    }
  ];

  # Force every assertion before building any derivation, so both system-manager and home-manager fail fast.
  assertValid = value:
    lib.foldl' (acc: a: assert lib.assertMsg a.assertion a.message; acc) value checks;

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
      description = "Ansible task files ported to native Nix; nix/render.py skips reading them.";
    };
    assertions = mkOption {
      type = types.listOf (types.attrsOf types.anything);
      internal = true;
      default = [ ];
      description = "Host contract, architecture, and release assertions evaluated at build time.";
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

  config.crewship.assertions = checks;

  config._module.args.cs = {
    inherit doc on repo assertValid;
    host = cfg.host;
    lockdown = cfg.lockdown;
    # The file tasks of `crewship.tasks` below `root` (minus `exclude`) as <out>/files, and the tasks that
    # stay at run time in <out>/unported.
    render = name: root: exclude: assertValid (pkgs.runCommand "crewship-render-${name}" {
      spec = builtins.toJSON {
        inherit root exclude profileDefaults;
        tasks = lib.unique cfg.tasks;
        ported = lib.unique cfg.ported;
        vars = {
          crewship = doc;
          crewship_repo = "${repo}";
          ansible_facts = {
            architecture = cfg.host.architecture;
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
    } "${python}/bin/python3 ${../render.py} ${repo} $specPath $out");
  };
}
