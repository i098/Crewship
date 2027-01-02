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
          By default (`firstmateIdmap = false`), Firstmate stays on the crew account: its inbox,
          reply and message services write its live state there.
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
      firstmateIdmap = mkOption {
        type = types.bool;
        default = false;
        description = ''
          Share Firstmate's live data folders (`state`, `config`, `data`, and `projects` when
          `shareProjects` is true) between the unprivileged `agent` account and the crew account
          using ID-mapped bind mounts. Backing folders live under a root-owned `0755` parent
          (`/srv/crew-worktrees/agent-firstmate`) outside `workDir`, with each child owned
          `0700 agent:agent`. Crew mounts use `bind,nosuid,nodev,noexec,noatime,nosymfollow` and
          map `999:986` (`agent:agent`) to the crew account's UID and GID. The pinned Firstmate
          checkout is bound read-only into `crewship-agent-session`, keeping `.git/`, `bin/`, and
          `desk-scripts/` outside agent write access.
        '';
      };
      shareProjects = mkOption {
        type = types.bool;
        default = true;
        description = ''
          When `firstmateIdmap` is enabled, also share `projects/` via an ID-mapped bind mount
          so `crewship-db` and `agent` sessions share one live `projects/` tree.
        '';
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

  options.crewship.keySweep = {
    enable = mkOption {
      type = types.bool;
      default = false;
      description = ''
        Install the daily plain-text key sweep service, its timer, `/usr/local/lib/crew-key-sweep`,
        and `/usr/local/share/crew-key-sweep/UNDO`. Defaults to `profiles.agents`.
      '';
    };
    expected = mkOption {
      type = types.listOf types.str;
      default = [ ];
      description = ''
        Known keys of this host in their owner-only places, added to the sweep's `expected.list`.
        Each row is the path regex, rule, owner, group and octal mode, separated by tabs.
      '';
    };
  };

  options.crewship.sentruxPlugins = {
    enable = mkOption {
      type = types.bool;
      default = false;
      description = ''
        Link the configured worker account's `~/.sentrux/plugins` to the active sentrux
        grammar bundle in `profilePath` on switch, boot, and whenever `profilePath` changes.
        Defaults to true when `profiles.agents` is enabled and `infinitary.account` names
        an account other than `user`.
      '';
    };
    account = mkOption {
      type = types.str;
      default = "";
      description = "Account whose `~/.sentrux/plugins` symlink is kept pointed at the active sentrux bundle.";
    };
    profilePath = mkOption {
      type = types.str;
      default = "/nix/var/nix/profiles/agents-tools";
      description = "Nix profile path containing `bin/sentrux` (or `share/sentrux/grammars`).";
    };
  };

  options.crewship.tmpInodeGuard = {
    enable = mkOption {
      type = types.bool;
      default = false;
      description = ''
        Install the `tmp-inode-guard` service, 30-minute timer, `/usr/local/sbin/tmp-inode-guard` link,
        and `/usr/local/share/tmp-inode-guard/UNDO` file to remove unopened `/tmp` entries of closed tasks,
        remove stale throwaway test entries when inode use or an account's block use reaches
        `thresholdPercent`, and warn when an account reaches `warnPercent`. Defaults to `profiles.agents`.
      '';
    };
    thresholdPercent = mkOption {
      type = types.ints.between 1 100;
      default = 60;
      description = "Remove stale throwaway `/tmp` entries when `/tmp` inode use, or an account's block use, reaches this percent.";
    };
    warnPercent = mkOption {
      type = types.ints.between 1 100;
      default = 80;
      description = "Send an Inbox warning when an account uses this percent of its `/tmp` block limit.";
    };
    taskList = mkOption {
      type = types.str;
      default = "/var/lib/infinitary-worker/.config/infinitary/work/task-list.tsv";
      description = ''
        Task list that `push-task-list` sends: key, task id and close time in seconds, 0 while open.
        Only `/tmp` entries of the account that owns this file are matched. Without it, no task entry is removed.
      '';
    };
    ageMinutes = mkOption {
      type = types.ints.positive;
      default = 720;
      description = "Minimum unchanged ctime age in minutes before an entry may be removed.";
    };
  };
}
