# System-manager half of the agent area:
# - SCR-581 fix 2: dedicated unprivileged `agent` user (no sudo, one work folder) and systemd-run sandbox wrapper
# - SCR-581 fix 9: npm ignore-scripts + min-release-age=3 and /etc/uv/uv.toml exclude-newer = "3 days"
# - blaze_xfs.yml: Blaze XFS daemon, daily clean-up timer, and one-time cargo config setup unit
{ lib, config, pkgs, cs, ... }:
let
  inherit (cs.doc) user home;
  localPkgs = import ../pkgs/lib/local-pkgs.nix pkgs;
  lockdown = config.crewship.lockdown;
  agentCfg = lockdown.agentUser;
  pkgGuard = lockdown.packageGuards;

  runnerUp = cs.doc.runner_up or { };
  blazeXfsMount = runnerUp.blaze_xfs_mount or "";
  blazeXfsEnabled = (runnerUp.build_gate or false) && blazeXfsMount != "";
  blazeXfsCargoHome = "${home}/.local/share/crewship/tools/blaze/cargo-home";

  bindFlags = lib.concatMapStringsSep " "
    (p: "-p BindPaths=${lib.escapeShellArg p}")
    ([ agentCfg.workDir ] ++ agentCfg.extraBindPaths);

  # SCR-581 fix 2: runs any agent command as the unprivileged agent user with strict systemd sandboxing.
  agentSessionWrapper = pkgs.writeShellScriptBin "crewship-agent-session" ''
    set -euo pipefail
    if [ "$#" -eq 0 ]; then
      echo "usage: crewship-agent-session <command> [args...]" >&2
      exit 2
    fi
    exec systemd-run \
      --uid=${lib.escapeShellArg agentCfg.user} \
      --gid=${lib.escapeShellArg agentCfg.user} \
      --pty \
      -p NoNewPrivileges=yes \
      -p ProtectSystem=strict \
      -p ProtectHome=tmpfs \
      ${bindFlags} \
      -p PrivateTmp=yes \
      -p IPAddressDeny=any \
      -p IPAddressAllow=localhost \
      -- "$@"
  '';

  blazeCleanBin = pkgs.writeShellScript "crewship-blaze-xfs-clean" (
    builtins.readFile ../../blueprint/maintenance/blaze-xfs-clean
  );

  blazeCargoSetupScript = pkgs.writeShellScript "crewship-blaze-xfs-cargo-setup" ''
    set -euo pipefail
    dest="${blazeXfsCargoHome}/config.toml"
    src="${home}/.cargo/config.toml"
    mkdir -p "${blazeXfsCargoHome}"
    if [ -f "$src" ]; then
      ${pkgs.gnugrep}/bin/grep -Ev '^[[:space:]]*rustc-(workspace-)?wrapper[[:space:]]*=' "$src" > "$dest.tmp" || true
    else
      : > "$dest.tmp"
    fi
    chmod 0644 "$dest.tmp"
    chown ${lib.escapeShellArg "${user}:${user}"} "$dest.tmp"
    mv -f "$dest.tmp" "$dest"
  '';

  npmrcText = lib.concatStringsSep "\n" (
    [ "# Managed by Crewship (Nix): SCR-581 package install guard." ]
    ++ lib.optional pkgGuard.npmIgnoreScripts "ignore-scripts=true"
    ++ [ "min-release-age=${toString pkgGuard.npmMinReleaseAgeDays}" "" ]
  );
in
{
  users.groups = lib.mkIf agentCfg.enable {
    ${agentCfg.user} = { };
  };

  users.users = lib.mkIf agentCfg.enable {
    ${agentCfg.user} = {
      isSystemUser = true;
      group = agentCfg.user;
      home = agentCfg.home;
      createHome = true;
      shell = "/bin/bash";
      extraGroups = [ ];
    };
  };

  environment.systemPackages = lib.optionals agentCfg.enable [ agentSessionWrapper ];

  environment.etc =
    lib.optionalAttrs pkgGuard.enable {
      "uv/uv.toml".text = ''
        # Managed by Crewship (Nix): SCR-581 package cooldown guard.
        exclude-newer = ${builtins.toJSON pkgGuard.uvExcludeNewer}
      '';
      "crewship/agent-npmrc".text = npmrcText;
    }
    // lib.optionalAttrs blazeXfsEnabled {
      "crewship/blaze-xfs.env".text = ''
        BLAZE_XFS_MOUNT=${blazeXfsMount}
        BLAZE_HOME=${blazeXfsMount}/blaze-home
        XDG_CACHE_HOME=${blazeXfsMount}/cache
        CARGO_HOME=${blazeXfsCargoHome}
      '';
    };

  systemd.tmpfiles.rules =
    lib.optionals agentCfg.enable [
      "d ${agentCfg.home} 0700 ${agentCfg.user} ${agentCfg.user} -"
      "d ${agentCfg.workDir} 0700 ${agentCfg.user} ${agentCfg.user} -"
    ]
    ++ lib.optionals (agentCfg.enable && pkgGuard.enable) [
      "L+ ${agentCfg.home}/.npmrc - ${agentCfg.user} ${agentCfg.user} - /etc/crewship/agent-npmrc"
    ]
    ++ lib.optionals blazeXfsEnabled [
      "d ${blazeXfsMount}/blaze-home 0755 ${user} ${user} -"
      "d ${blazeXfsMount}/cache 0755 ${user} ${user} -"
      "d ${blazeXfsMount}/targets 0755 ${user} ${user} -"
      "d ${home}/.config/blaze 0755 ${user} ${user} -"
      "d ${blazeXfsCargoHome} 0755 ${user} ${user} -"
      "d ${home}/.cargo/registry 0755 ${user} ${user} -"
      "d ${home}/.cargo/git 0755 ${user} ${user} -"
      "L+ ${blazeXfsCargoHome}/registry - ${user} ${user} - ${home}/.cargo/registry"
      "L+ ${blazeXfsCargoHome}/git - ${user} ${user} - ${home}/.cargo/git"
    ];

  systemd.services = lib.mkIf blazeXfsEnabled {
    crewship-blaze-xfs-cargo-config = {
      description = "Seed Blaze cargo config without rustc wrappers (Crewship managed)";
      wantedBy = [ "multi-user.target" ];
      before = [ "blaze-pinned.service" ];
      unitConfig = {
        ConditionPathExists = "!${blazeXfsCargoHome}/config.toml";
      };
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${blazeCargoSetupScript}";
      };
    };

    # Never restarted on switch: a restart terminates in-flight builds.
    blaze-pinned = {
      description = "Pinned Blaze daemon (Crewship managed)";
      wantedBy = [ "multi-user.target" ];
      after = [ "crewship-blaze-xfs-cargo-config.service" ];
      unitConfig = {
        RequiresMountsFor = blazeXfsMount;
        StartLimitIntervalSec = 900;
        StartLimitBurst = 30;
      };
      serviceConfig = {
        User = user;
        Group = user;
        LimitMEMLOCK = "64M";
        MemoryMax = "32G";
        Environment = [
          "HOME=${home}"
          "BLAZE_STORE_MAX_GB=12"
        ];
        EnvironmentFile = "/etc/crewship/blaze-xfs.env";
        ExecStart = "${localPkgs.blaze}/bin/blaze serve --memory-gb 24";
        Restart = "on-failure";
        RestartSec = "15s";
        TimeoutStopSec = 300;
      };
    };

    crewship-blaze-xfs-clean = {
      description = "Blaze XFS image clean-up (Crewship managed)";
      unitConfig = {
        RequiresMountsFor = blazeXfsMount;
      };
      serviceConfig = {
        Type = "oneshot";
        ExecStart = "${blazeCleanBin} ${blazeXfsMount}";
        TimeoutStartSec = 1800;
        Nice = 19;
        IOSchedulingClass = "idle";
      };
    };
  };

  systemd.timers = lib.mkIf blazeXfsEnabled {
    crewship-blaze-xfs-clean = {
      description = "Blaze XFS image clean-up every day (Crewship managed)";
      wantedBy = [ "timers.target" ];
      timerConfig = {
        OnCalendar = "daily";
        RandomizedDelaySec = "1h";
        Persistent = true;
        Unit = "crewship-blaze-xfs-clean.service";
      };
    };
  };
}
