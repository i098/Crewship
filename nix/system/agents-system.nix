# System-manager half of the agent area:
# - Isolated unprivileged `agent` user (no sudo, one work folder) and `crewship-agent-session` wrapper
# - Agent-scoped npm (ignore-scripts + 3-day min-release-age) and uv (3-day exclude-newer) guards
# - Blaze XFS daemon (`bin/blaze-bin serve`, never restarted on switch), daily clean-up timer, and cargo config seed
{ lib, config, pkgs, cs, ... }:
let
  inherit (cs.doc) user home;
  group = (cs.host or { }).group or user;
  localPkgs = import ../pkgs/lib/local-pkgs.nix pkgs;
  lockdown = config.crewship.lockdown;
  agentCfg = lockdown.agentUser;
  pkgGuard = lockdown.packageGuards;

  agentUser = "agent";
  agentHome = "/srv/agent";

  runnerUp = cs.doc.runner_up or { };
  blazeXfsMount = runnerUp.blaze_xfs_mount or "";
  blazeXfsEnabled = (runnerUp.build_gate or false) && blazeXfsMount != "";
  blazeXfsCargoHome = "${home}/.local/share/crewship/tools/blaze/cargo-home";

  # Pinned harnesses and core tools live in /nix/store, which remains readable under ProtectSystem=strict
  # and ProtectHome=tmpfs, so the sandboxed agent session can launch them directly in its work folder.
  agentSessionPath = lib.makeBinPath [
    localPkgs.omp
    localPkgs.acpx
    localPkgs.rtk
    localPkgs.gh
    localPkgs.bun
    localPkgs.node
    localPkgs.uv
    localPkgs.rex
    pkgs.git
    pkgs.bash
    pkgs.coreutils
    pkgs.python3
    pkgs.ripgrep
    pkgs.jq
  ];

  agentStateHome = "${agentCfg.workDir}/.agent-home";

  agentSessionWrapper = pkgs.writeShellScriptBin "crewship-agent-session" ''
    set -euo pipefail
    if [ "$#" -eq 0 ]; then
      echo "usage: crewship-agent-session <command> [args...]" >&2
      exit 2
    fi
    cmd="$1"
    shift
    if [ "''${cmd#*/}" = "$cmd" ]; then
      resolved="$(PATH=${lib.escapeShellArg "${agentSessionPath}:/usr/bin:/bin"} command -v -- "$cmd" || true)"
      if [ -n "$resolved" ]; then
        cmd="$resolved"
      fi
    fi
    prefix=()
    if [ "$(id -u)" -ne 0 ]; then
      prefix=(sudo --)
    fi
    # Ensure writable harness state directory exists inside the single bound work folder,
    # while /srv/agent/.npmrc and /srv/agent/.config/uv/uv.toml stay outside it, read-only.
    "''${prefix[@]}" install -d -o ${lib.escapeShellArg agentUser} -g ${lib.escapeShellArg agentUser} -m 0700 \
      ${lib.escapeShellArg agentStateHome} \
      ${lib.escapeShellArg "${agentStateHome}/.config"} \
      ${lib.escapeShellArg "${agentStateHome}/.local/share"} \
      ${lib.escapeShellArg "${agentStateHome}/.local/state"} \
      ${lib.escapeShellArg "${agentStateHome}/.cache"}
    exec "''${prefix[@]}" systemd-run \
      --uid=${lib.escapeShellArg agentUser} \
      --gid=${lib.escapeShellArg agentUser} \
      --pty \
      --working-directory=${lib.escapeShellArg agentCfg.workDir} \
      -p ExecSearchPath=${lib.escapeShellArg "${agentSessionPath}:/usr/bin:/bin"} \
      --setenv=HOME=${lib.escapeShellArg agentStateHome} \
      --setenv=XDG_CONFIG_HOME=${lib.escapeShellArg "${agentStateHome}/.config"} \
      --setenv=XDG_DATA_HOME=${lib.escapeShellArg "${agentStateHome}/.local/share"} \
      --setenv=XDG_STATE_HOME=${lib.escapeShellArg "${agentStateHome}/.local/state"} \
      --setenv=XDG_CACHE_HOME=${lib.escapeShellArg "${agentStateHome}/.cache"} \
      --setenv=PATH=${lib.escapeShellArg "${agentSessionPath}:/usr/bin:/bin"} \
      ${lib.optionalString pkgGuard.enable "--setenv=NPM_CONFIG_USERCONFIG=${lib.escapeShellArg "${agentHome}/.npmrc"}"} \
      ${lib.optionalString pkgGuard.enable "--setenv=UV_CONFIG_FILE=${lib.escapeShellArg "${agentHome}/.config/uv/uv.toml"}"} \
      -p NoNewPrivileges=yes \
      -p ProtectSystem=strict \
      -p ProtectHome=tmpfs \
      -p BindPaths=${lib.escapeShellArg agentCfg.workDir} \
      ${lib.optionalString pkgGuard.enable "-p ReadOnlyPaths=${lib.escapeShellArg "${agentHome}/.npmrc"} -p ReadOnlyPaths=${lib.escapeShellArg "${agentHome}/.config/uv/uv.toml"}"} \
      -p PrivateTmp=yes \
      -p IPAddressDeny=any \
      -p IPAddressAllow=localhost \
      -- "$cmd" "$@"
  '';

  blazeCleanBin = pkgs.writeShellScript "crewship-blaze-xfs-clean" (
    builtins.readFile ../../blueprint/maintenance/blaze-xfs-clean
  );

  blazeCargoSetupScript = pkgs.writeShellScript "crewship-blaze-xfs-cargo-setup" ''
    set -euo pipefail
    src="${home}/.cargo/config.toml"
    dest="${blazeXfsCargoHome}/config.toml"
    if [ ! -f "$src" ] || [ -e "$dest" ]; then
      exit 0
    fi
    mkdir -p "${blazeXfsCargoHome}"
    ${pkgs.gnugrep}/bin/grep -Ev '^[[:space:]]*rustc-(workspace-)?wrapper[[:space:]]*=' "$src" > "$dest.tmp" || true
    chmod 0644 "$dest.tmp"
    chown ${lib.escapeShellArg "${user}:${group}"} "$dest.tmp"
    mv -f "$dest.tmp" "$dest"
  '';

  npmrcText = ''
    # Managed by Crewship (Nix): package install guard for the agent account.
    ignore-scripts=true
    min-release-age=3
  '';

  uvTomlText = ''
    # Managed by Crewship (Nix): package release cooldown for the agent account.
    exclude-newer = "3 days"
  '';
in
{
  users.groups = lib.mkIf agentCfg.enable {
    ${agentUser} = { };
  };

  users.users = lib.mkIf agentCfg.enable {
    ${agentUser} = {
      isSystemUser = true;
      group = agentUser;
      home = agentHome;
      createHome = true;
      shell = "/bin/bash";
      extraGroups = [ ];
    };
  };

  environment.systemPackages = lib.optionals agentCfg.enable [ agentSessionWrapper ];

  environment.etc =
    lib.optionalAttrs (agentCfg.enable && pkgGuard.enable) {
      "crewship/agent-npmrc".text = npmrcText;
      "crewship/agent-uv.toml".text = uvTomlText;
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
      "d ${agentHome} 0700 ${agentUser} ${agentUser} -"
      "d ${agentCfg.workDir} 0700 ${agentUser} ${agentUser} -"
    ]
    ++ lib.optionals (agentCfg.enable && pkgGuard.enable) [
      "d ${agentHome}/.config 0700 ${agentUser} ${agentUser} -"
      "d ${agentHome}/.config/uv 0700 ${agentUser} ${agentUser} -"
      "L+ ${agentHome}/.npmrc - ${agentUser} ${agentUser} - /etc/crewship/agent-npmrc"
      "L+ ${agentHome}/.config/uv/uv.toml - ${agentUser} ${agentUser} - /etc/crewship/agent-uv.toml"
    ]
    ++ lib.optionals blazeXfsEnabled [
      # Parent directories under home listed explicitly so tmpfiles never creates them as root.
      "d ${home}/.config 0755 ${user} ${group} -"
      "d ${home}/.config/blaze 0755 ${user} ${group} -"
      "d ${home}/.local 0755 ${user} ${group} -"
      "d ${home}/.local/share 0755 ${user} ${group} -"
      "d ${home}/.local/share/crewship 0755 ${user} ${group} -"
      "d ${home}/.local/share/crewship/tools 0755 ${user} ${group} -"
      "d ${home}/.local/share/crewship/tools/blaze 0755 ${user} ${group} -"
      "d ${blazeXfsCargoHome} 0755 ${user} ${group} -"
      "d ${home}/.cargo 0755 ${user} ${group} -"
      "d ${home}/.cargo/registry 0755 ${user} ${group} -"
      "d ${home}/.cargo/git 0755 ${user} ${group} -"
      "d ${blazeXfsMount}/blaze-home 0755 ${user} ${group} -"
      "d ${blazeXfsMount}/cache 0755 ${user} ${group} -"
      "d ${blazeXfsMount}/targets 0755 ${user} ${group} -"
      "L+ ${home}/.config/blaze/xfs.env - ${user} ${group} - /etc/crewship/blaze-xfs.env"
      "L+ ${blazeXfsCargoHome}/registry - ${user} ${group} - ${home}/.cargo/registry"
      "L+ ${blazeXfsCargoHome}/git - ${user} ${group} - ${home}/.cargo/git"
    ];

  systemd.services = lib.mkIf blazeXfsEnabled {
    # Runs only once the account's ~/.cargo/config.toml exists and Blaze's own config is still absent.
    crewship-blaze-xfs-cargo-config = {
      description = "Seed Blaze cargo config without rustc wrappers (Crewship managed)";
      wantedBy = [ "multi-user.target" ];
      before = [ "blaze-pinned.service" ];
      unitConfig = {
        ConditionPathExists = [
          "${home}/.cargo/config.toml"
          "!${blazeXfsCargoHome}/config.toml"
        ];
      };
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${blazeCargoSetupScript}";
      };
    };

    # Never restarted on switch: a restart terminates in-flight builds (docs/runner-up.md).
    blaze-pinned = {
      description = "Pinned Blaze daemon (Crewship managed)";
      wantedBy = [ "multi-user.target" ];
      after = [ "crewship-blaze-xfs-cargo-config.service" ];
      restartIfChanged = false;
      unitConfig = {
        RequiresMountsFor = blazeXfsMount;
        StartLimitIntervalSec = 900;
        StartLimitBurst = 30;
      };
      serviceConfig = {
        User = user;
        Group = group;
        LimitMEMLOCK = "64M";
        MemoryMax = "32G";
        Environment = [
          "HOME=${home}"
          "BLAZE_STORE_MAX_GB=12"
        ];
        EnvironmentFile = "/etc/crewship/blaze-xfs.env";
        ExecStart = "${localPkgs.blaze}/bin/blaze-bin serve --memory-gb 24";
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
