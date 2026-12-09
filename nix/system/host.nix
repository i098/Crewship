# Host settings and the renderer, shared by the system (system-manager) and home (home-manager) configs.
# `crewship.config` is the `crewship:` document that `.local/host.yml` gives Ansible. The area modules name the
# Ansible task files they port; nix/render.py applies their file tasks with the playbook's own conditions,
# templates and group_vars, so a unit keeps its Ansible name and text.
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
  # `auto` is resolved by Ansible at run time (tasks/data_dir.yml); Nix cannot look at disks, so the doc names the path.
  doc =
    let d = { user = "crew"; home = "/home/crew"; workspace = "/home/crew/Dev"; data_dir = ""; } // cfg.config;
    in if d.data_dir == "auto" then throw "crewship.config.data_dir: set the path Ansible resolved (\"\" for none), not auto" else d;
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
    facts = mkOption {
      type = types.attrsOf types.anything;
      default = { };
      description = "Ansible facts the templates read: architecture, processor_vcpus, memtotal_mb, distribution_release.";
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
      description = "The site.yml task files this host applies; base.nix and the area modules add theirs.";
    };
  };

  config.crewship.tasks = [ "preflight.yml" "account.yml" "packages.yml" "syslog.yml" "tools.yml" "verify.yml" ];

  config._module.args.cs = {
    inherit doc;
    # The file tasks of `crewship.tasks` below `root` (minus `exclude`) as <out>/files, and the tasks that
    # stay at run time in <out>/unported.
    render = name: root: exclude: pkgs.runCommand "crewship-render-${name}" {
      spec = builtins.toJSON {
        inherit root exclude profileDefaults;
        tasks = lib.unique cfg.tasks;
        vars = {
          crewship = doc;
          crewship_repo = "${repo}";
          ansible_facts = { architecture = "x86_64"; user_id = doc.user; } // cfg.facts;
          ansible_managed = "Crewship managed (Nix)";
          crewship_group = doc.user;
          crewship_account_ready = true;
          # A switch removes the files of the old generation itself, so no retired asset is left to find.
          crewship_retired_found.existing = [ ];
        } // cfg.vars;
      };
      passAsFile = [ "spec" ];
    } "${python}/bin/python3 ${../render.py} ${repo} $specPath $out";
  };
}
