# System-manager half of the agent area:
# - Isolated unprivileged `agent` user (no sudo, one work folder) and `crewship-agent-session` wrapper
# - Agent-scoped npm (ignore-scripts + 3-day min-release-age) and uv (3-day exclude-newer) guards
# - Blaze XFS daemon (`bin/blaze-bin serve`, never restarted on switch), daily clean-up timer, and cargo home folders
#   (nix/home/agents.nix seeds the cargo config)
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
  # With start_services false the Blaze units are written with their boot links and nothing starts them (CONTRIBUTING.md).
  # system-manager starts every unit wanted by multi-user.target or timers.target, reload-or-restarts every changed
  # unit it manages and stops every unit it no longer manages at each switch. A timer cannot opt out of that restart (it
  # reads X-RestartIfChanged only from [Service]), so the clean-up units are disabled for system-manager and their text
  # goes in through systemd.packages, which system-manager links but never starts, stops or restarts, with the timer's
  # link in the real timers.target.wants, which only a boot follows. The daemon stays managed, so a switch from
  # start_services true does not stop a running build; its boot link sits in default.target.wants, which system-manager
  # does not start, and restartIfChanged = false keeps a changed daemon running.
  blazeStaged = blazeXfsEnabled && !cs.doc.start_services;
  blazeUnits = [ "crewship-blaze-xfs-clean.service" "crewship-blaze-xfs-clean.timer" ];
  blazeStagedUnits = pkgs.runCommand "crewship-blaze-staged-units" { } (
    ''
      d=$out/lib/systemd/system
      mkdir -p $d
    ''
    + lib.concatMapStrings (
      name:
      let
        unit = config.systemd.units.${name};
      in
      ''
        cp ${pkgs.writeText name unit.text} $d/${name}
      ''
      + lib.concatMapStrings (target: ''
        mkdir -p $d/${target}.wants
        ln -s ../${name} $d/${target}.wants/${name}
      '') unit.wantedBy
    ) blazeUnits
  );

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

  # Harness configuration the launcher copies from the crew account into the agent state folder.
  # The sandbox hides the crew home, so omp, Claude and the managed scripts read their own
  # agent-owned copies inside the work folder. The helper runs as root only to read the crew home,
  # and extracts as the agent account with runuser, so root never writes or chowns inside workDir.
  agentSeedScript = pkgs.writeShellScript "crewship-agent-seed" ''
    set -euo pipefail
    home=${lib.escapeShellArg home}
    state=${lib.escapeShellArg agentStateHome}
    agent=${lib.escapeShellArg agentUser}
    runuser=${lib.escapeShellArg "${pkgs.util-linux}/bin/runuser"}
    tar=${lib.escapeShellArg "${pkgs.gnutar}/bin/tar"}
    as_agent() { "$runuser" -u "$agent" -- "$@"; }
    as_agent mkdir -p "$state/.omp/agent" "$state/.config" "$state/.local/share" "$state/.local/state" "$state/.cache"
    if [ -d "$home/.omp" ]; then
      "$tar" -C "$home/.omp" \
        --exclude='./agent/sessions' --exclude='./agent/logs' \
        --exclude='./agent/state' --exclude='./agent/puppeteer' \
        -cf - . | as_agent "$tar" -C "$state/.omp" -xf -
    fi
    for rel in .no-mistakes .claude .agents .local/share/crewship .local/bin; do
      [ -d "$home/$rel" ] || continue
      as_agent mkdir -p "$state/$(dirname "$rel")" "$state/$rel"
      "$tar" -C "$home/$rel" -cf - . | as_agent "$tar" -C "$state/$rel" -xf -
    done
  '';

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
    # A command already started by the launcher runs as the agent account: keep it there
    # without asking for sudo, so tools that call the launcher again stay sandboxed.
    if [ "$(id -u)" = "$(id -u ${agentUser} 2>/dev/null || true)" ]; then
      export PATH=${lib.escapeShellArg "${agentSessionPath}:/usr/bin:/bin"}
      exec "$cmd" "$@"
    fi
    prefix=()
    if [ "$(id -u)" -ne 0 ]; then
      prefix=(sudo --)
    fi
    # Copy the crew account's harness config into the agent-owned state folder before the sandbox
    # starts. The crew home is mode 0700, so the source is read by root and extracted as agent.
    "''${prefix[@]}" ${agentSeedScript}
    # No IPAddressDeny=any on the unit: SCR-1176's nftables rules redirect this uid's port 80/443
    # traffic to the local Squid proxy, and systemd's address filter runs before that redirect.
    # The host firewall, not the unit, limits what the agent account can reach.
    # Create writable harness state folders as `agent` INSIDE the sandbox so root never
    # touches paths inside the agent-owned work folder (preventing symlink chown attacks).
    exec "''${prefix[@]}" systemd-run \
      --uid=${lib.escapeShellArg agentUser} \
      --gid=${lib.escapeShellArg agentUser} \
      --pty \
      --expand-environment=no \
      --working-directory=${lib.escapeShellArg agentCfg.workDir} \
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
      -- ${pkgs.bash}/bin/bash -c '
        set -euo pipefail
        umask 077
        mkdir -p "$HOME/.config" "$HOME/.local/share" "$HOME/.local/state" "$HOME/.cache"
        exec "$@"
      ' -- "$cmd" "$@"
  '';

  blazeCleanBin = pkgs.writeShellScript "crewship-blaze-xfs-clean" (
    builtins.readFile ../../blueprint/maintenance/blaze-xfs-clean
  );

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
      # base.nix lists ~/.config, ~/.local, ~/.local/share and ~/.local/share/crewship with a mode it sets only on
      # creation; a second line here for one of them would win and reset the person's mode at each boot and switch.
      "d ${home}/.config/blaze 0755 ${user} ${group} -"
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

  # Like the Ansible apply's assert (docs/runner-up.md), refuse the switch before tmpfiles creates folders on the mount:
  # RequiresMountsFor alone passes when nothing is mounted there.
  system-manager.preActivationAssertions.crewshipBlazeXfsMount = lib.mkIf blazeXfsEnabled {
    enable = true;
    script = ''
      if [ "$(${pkgs.util-linux}/bin/findmnt -n -o FSTYPE --mountpoint ${lib.escapeShellArg blazeXfsMount})" != xfs ]; then
        echo "runner_up.blaze_xfs_mount must be an XFS mount (reflink); see docs/runner-up.md#blaze-on-an-xfs-image."
        exit 1
      fi
    '';
  };

  # Probe IORING_REGISTER_PBUF_RING directly so kernels like Ubuntu 24.04 GA 6.8.0-155 (inverted resv check) fail clearly.
  system-manager.preActivationAssertions.crewshipBlazeIoUring = lib.mkIf blazeXfsEnabled {
    enable = true;
    script = ''
      exec ${pkgs.python3}/bin/python3 ${../../blueprint/maintenance/blaze-uring-check}
    '';
  };

  systemd.packages = lib.optional blazeStaged blazeStagedUnits;

  systemd.services = lib.mkIf blazeXfsEnabled {
    # Never restarted on switch: a restart terminates in-flight builds (docs/runner-up.md).
    blaze-pinned = {
      description = "Pinned Blaze daemon (Crewship managed)";
      wantedBy = [ (if blazeStaged then "default.target" else "multi-user.target") ];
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
        ExecStartPre = "${localPkgs.blaze}/bin/blaze-bin toolchain";
        ExecStart = "${localPkgs.blaze}/bin/blaze-bin serve --memory-gb 24";
        Restart = "on-failure";
        RestartSec = "15s";
        TimeoutStartSec = 300;
        TimeoutStopSec = 300;
      };
    };

    crewship-blaze-xfs-clean = {
      enable = !blazeStaged;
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
      enable = !blazeStaged;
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
