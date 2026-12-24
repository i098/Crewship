# Agent area: Rex, agent harnesses, usage and token reports, Firstmate timers,
# chat clients, crew board, project databases, Blaze XFS, and agent isolation
# options. Shared by system-manager and home-manager via nix/system/host.nix.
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
        description = ''
          Provision the dedicated unprivileged `agent` system account (home `/srv/agent`,
          no sudo or container groups, one writable work folder) and the `crewship-agent-session`
          sandbox launcher. Start Rex crewmate sessions through that launcher, which copies the crew
          account's harness configuration into the work folder and runs the command as `agent` there.
          Firstmate stays on the crew account: its inbox, reply and message services write its live
          state there.
        '';
      };
      hostWebProxy = mkOption {
        type = types.bool;
        default = false;
        description = ''
          The host sends the `agent` account's web traffic through a local proxy by UID (nftables
          redirect to a local Squid). When true, the launcher drops its `IPAddressDeny=any` filter,
          because that filter runs before the redirect and blocks the proxied connection. When false,
          sessions reach only localhost.
        '';
      };
      workDir = mkOption {
        type = types.str;
        default = "/srv/agent/work";
        description = "Single writable work folder bound into sandboxed agent sessions (mode 0700).";
      };
    };

    packageGuards = {
      enable = mkOption {
        type = types.bool;
        default = true;
        description = ''
          Enforce npm `ignore-scripts=true` with a 3-day `min-release-age` and uv `exclude-newer = "3 days"`
          for the `agent` account only. CI jobs and the crew account get no uv delay, so their locked
          uv installs continue to work.
        '';
      };
    };
  };

  # The 15 agent-area task files are ported to native Nix in nix/system/agents-system.nix and nix/home/agents.nix.
  config = {
    # infinitary.yml (the Infinitary update right) stays a rendered file task: nix/system/base.nix reads its sudoers
    # file from the rendered tree.
    crewship.tasks = [ "infinitary.yml" ];
    # rex.yml is listed with the other ported files in nix/system/host.nix.
    crewship.ported = [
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
