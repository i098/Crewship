# Agent area: Rex, agent harnesses, usage and token reports, Firstmate timers,
# chat clients, crew board, project databases, Blaze XFS, and SCR-581 lockdown
# fixes 2 and 9. Shared by system-manager and home-manager via nix/system/host.nix.
{ lib, ... }:
let
  inherit (lib) mkOption types;
in
{
  options.crewship.lockdown = {
    agentUser = {
      enable = mkOption {
        type = types.bool;
        default = true;
        description = "SCR-581 fix 2: run agent sessions as an unprivileged agent user with no sudo and one work folder.";
      };
      user = mkOption {
        type = types.str;
        default = "agent";
        description = "Account name for sandboxed agent sessions.";
      };
      home = mkOption {
        type = types.str;
        default = "/srv/agent";
        description = "Home directory for the agent user.";
      };
      workDir = mkOption {
        type = types.str;
        default = "/srv/agent/work";
        description = "Single writable work folder bound into sandboxed agent sessions (mode 0700).";
      };
      extraBindPaths = mkOption {
        type = types.listOf types.str;
        default = [ ];
        description = "Optional extra paths bound into sandboxed agent sessions.";
      };
    };

    packageGuards = {
      enable = mkOption {
        type = types.bool;
        default = true;
        description = "SCR-581 fix 9: enforce npm ignore-scripts with a 3-day release cooldown and uv exclude-newer of 3 days.";
      };
      npmIgnoreScripts = mkOption {
        type = types.bool;
        default = true;
        description = "Set ignore-scripts=true in the managed npm configuration.";
      };
      npmMinReleaseAgeDays = mkOption {
        type = types.ints.unsigned;
        default = 3;
        description = "Minimum npm package release age in days (npm 11.10+ min-release-age).";
      };
      uvExcludeNewer = mkOption {
        type = types.str;
        default = "3 days";
        description = "Minimum uv package release age in /etc/uv/uv.toml (uv 0.9.17+ relative exclude-newer).";
      };
    };
  };

  config = {
    # infinitary.yml (the Infinitary update right) stays a rendered file task: nix/system/base.nix reads its sudoers
    # file from the rendered tree.
    crewship.tasks = [ "infinitary.yml" ];
    crewship.ported = [
      "rex.yml"
      "chat.yml"
      "agents.yml"
      "usage.yml"
      "token_suggestions.yml"
      "browser_prune.yml"
      "firstmate.yml"
      "dead_man_switch.yml"
      "gh_webhook.yml"
      "token_accel.yml"
      "gh_replies.yml"
      "github_board.yml"
      "board.yml"
      "project_databases.yml"
      "blaze_xfs.yml"
    ];
  };
}
