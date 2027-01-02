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
  agentUid = 999;
  agentGid = 986;
  crewUid = cs.host.uid;
  crewGid = cs.host.gid or cs.host.uid;

  normalizePath = p:
    let trimmed = lib.removeSuffix "/" p; in
    if trimmed == "" then "/" else trimmed;
  firstmateDir = "${cs.doc.workspace}/firstmate";
  firstmateBackingRoot = "/srv/crew-worktrees/agent-firstmate";
  firstmateBackingRootNorm = normalizePath firstmateBackingRoot;
  agentWorkDirNorm = normalizePath agentCfg.workDir;
  firstmateSharedDirs = [ "state" "config" "data" ] ++ lib.optionals agentCfg.shareProjects [ "projects" ];
  firstmateIdmapOn = agentCfg.enable && agentCfg.firstmateIdmap && (cs.on "firstmate");
  firstmateIdmapStaged = firstmateIdmapOn && !cs.doc.start_services;
  # systemd-escape --path replaces '-' with '\x2d' and '/' with '-'.
  escapeMountPath = p:
    "${builtins.replaceStrings [ "-" "/" ] [ "\\x2d" "-" ] (lib.removePrefix "/" p)}.mount";
  firstmateMountUnits = map (d: escapeMountPath "${firstmateDir}/${d}") firstmateSharedDirs;
  firstmateIdmapUnits = [ "crewship-firstmate-mount-dirs.service" ] ++ firstmateMountUnits;
  # Verified on systemd 259 / util-linux 2.41.3: mount -o requires a literal space (not \040, which fails
  # with EINVAL) and u:<fsUid>:<mountUid>:1 g:<fsGid>:<mountGid>:1 so on-disk 999:986 appears as crewUid:crewGid.
  firstmateIdmapMountOptions =
    "bind,nosuid,nodev,noexec,noatime,nosymfollow,X-mount.idmap=u:${toString agentUid}:${toString crewUid}:1 g:${toString agentGid}:${toString crewGid}:1";
  firstmateAgentDir = "/srv/firstmate";
  # Build a read-only Firstmate tree with empty mountpoint dirs for shared folders so
  # systemd-run can bind them onto the root-owned /srv/firstmate target without touching workDir
  # or exposing .git/ or desk-scripts/.
  firstmateAgentRoot = pkgs.runCommand "crewship-firstmate-agent-root" { } ''
    mkdir -p $out
    cp -a ${localPkgs.firstmate}/share/crewship/firstmate/. $out/
    chmod u+w $out
    mkdir -p ${lib.concatMapStringsSep " " (d: ''"$out/${d}"'') firstmateSharedDirs}
  '';
  firstmateMountDirsScript = pkgs.writeShellScript "crewship-firstmate-mount-dirs" ''
    set -euo pipefail
    home_dir=${lib.escapeShellArg home}
    workspace_dir=${lib.escapeShellArg cs.doc.workspace}
    parent=${lib.escapeShellArg firstmateDir}
    for ancestor in "$home_dir" "$workspace_dir"; do
      if [ -L "$ancestor" ]; then
        echo "refusing symlink at $ancestor" >&2
        exit 1
      fi
      if [ ! -d "$ancestor" ]; then
        echo "expected existing directory at $ancestor" >&2
        exit 1
      fi
    done
    if [ -L "$parent" ]; then
      echo "refusing symlink at $parent" >&2
      exit 1
    fi
    if [ -e "$parent" ]; then
      if [ ! -d "$parent" ]; then
        echo "expected directory at $parent" >&2
        exit 1
      fi
      got="$(stat -c '%u:%g' "$parent")"
      if [ "$got" != "${toString crewUid}:${toString crewGid}" ]; then
        echo "expected $parent owner ${toString crewUid}:${toString crewGid}, got $got" >&2
        exit 1
      fi
    else
      ${pkgs.util-linux}/bin/runuser -u ${lib.escapeShellArg user} -- ${pkgs.coreutils}/bin/mkdir -m 0700 "$parent"
    fi
  '';
  firstmateIdmapUndo = pkgs.writeText "crewship-firstmate-idmap-undo" ''
    # Managed by Crewship (Nix): undo steps for Firstmate ID-mapped mounts.
    # 1. Persistent undo (survives system-manager switches):
    #    Set `crewship.lockdown.agentUser.firstmateIdmap = false;` in the host Nix config and switch.
    # 2. Stop Firstmate user units, then unmount each shared folder on the host:
    ${lib.concatMapStringsSep "\n" (d: "umount ${lib.escapeShellArg "${firstmateDir}/${d}"}") firstmateSharedDirs}
    # 3. Clean up empty root:root 0700 mountpoint dirs created by DirectoryMode=0700 (or chown if non-empty):
    ${lib.concatMapStringsSep "\n" (d: "rmdir ${lib.escapeShellArg "${firstmateDir}/${d}"} 2>/dev/null || chown ${lib.escapeShellArg "${user}:${group}"} ${lib.escapeShellArg "${firstmateDir}/${d}"}") firstmateSharedDirs}
    # 4. Backing folders remain intact under ${firstmateBackingRoot}. To copy data back for non-idmap Firstmate:
    ${lib.concatMapStringsSep "\n" (d: "#    cp -aT ${lib.escapeShellArg "${firstmateBackingRoot}/${d}"} ${lib.escapeShellArg "${firstmateDir}/${d}"} && chown -R ${lib.escapeShellArg "${user}:${group}"} ${lib.escapeShellArg "${firstmateDir}/${d}"}") firstmateSharedDirs}
  '';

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

  tmpInodeGuardCfg = config.crewship.tmpInodeGuard;
  tmpInodeGuardStaged = tmpInodeGuardCfg.enable && !cs.doc.start_services;
  tmpInodeGuardUnits = [ "tmp-inode-guard.service" "tmp-inode-guard.timer" ];

  keySweepCfg = config.crewship.keySweep;
  keySweepStaged = keySweepCfg.enable && !cs.doc.start_services;
  keySweepUnits = [
    "crew-key-sweep.service"
    "crew-key-sweep-start.service"
    "crew-key-sweep.timer"
  ];
  keySweepSkipPaths = lib.filter (s: s != "") (lib.splitString "\n" (builtins.readFile ../../blueprint/maintenance/key-sweep/skip.list));
  keySweepDisks = lib.unique ([ "/" agentCfg.workDir ] ++ lib.optional (cs.doc.data_dir != "") cs.doc.data_dir);

  sentruxPluginsCfg = config.crewship.sentruxPlugins;
  sentruxPluginsStaged = sentruxPluginsCfg.enable && !cs.doc.start_services;
  sentruxPluginsUnits = [ "sentrux-plugins-sync.service" "sentrux-plugins-sync.path" ];

  blazeRamStaged = cs.blaze.enable && !cs.doc.start_services;
  blazeRamUnits = [
    "run-infinitary\\x2dblaze\\x2dram.mount"
    "infinitary-blaze-ram-xfs.service"
    "infinitary-blaze-seed.service"
    "infinitary-blaze-prune.service"
    "infinitary-blaze-prune.timer"
  ];

  # system-manager links each top-level entry of systemd.packages directly, so two packages
  # with timers.target.wants collide; merge all staged units into one derivation.
  stagedUnitNames =
    lib.optionals blazeStaged blazeUnits
    ++ lib.optionals tmpInodeGuardStaged tmpInodeGuardUnits
    ++ lib.optionals keySweepStaged keySweepUnits
    ++ lib.optionals sentruxPluginsStaged sentruxPluginsUnits
    ++ lib.optionals blazeRamStaged blazeRamUnits
    ++ lib.optionals firstmateIdmapStaged firstmateIdmapUnits;
  stagedUnits = pkgs.runCommand "crewship-agents-staged-units" { } (
    ''
      d=$out/lib/systemd/system
      mkdir -p $d
    ''
    + lib.concatMapStrings (
      unitName:
      let
        unit = config.systemd.units.${unitName};
        safeName = builtins.replaceStrings [ "\\" ] [ "-" ] unitName;
      in
      ''
        cp ${pkgs.writeText safeName unit.text} "$d"/${lib.escapeShellArg unitName}
      ''
      + lib.concatMapStrings (target: ''
        mkdir -p "$d"/${lib.escapeShellArg "${target}.wants"}
        ln -s ${lib.escapeShellArg "../${unitName}"} "$d"/${lib.escapeShellArg "${target}.wants/${unitName}"}
      '') unit.wantedBy
    ) stagedUnitNames
  );
  tmpInodeGuardBin = pkgs.writeShellScript "tmp-inode-guard" ''
    export PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.findutils pkgs.gnugrep pkgs.gawk pkgs.quota pkgs.util-linux pkgs.python3 pkgs.bash ]}:$PATH
    exec ${pkgs.bash}/bin/bash ${../../blueprint/maintenance/tmp-inode-guard} "$@"
  '';
  tmpInodeGuardUndo = pkgs.writeText "tmp-inode-guard-undo" ''
    # Managed by Crewship (Nix): undo steps for tmp-inode-guard.
    # Persistent undo (survives system-manager switches):
    #   Set `crewship.tmpInodeGuard.enable = false;` in the host Nix config and switch.
    # Immediate stop on the host:
    systemctl disable --now tmp-inode-guard.timer
    # Hand-installed pre-Nix cleanup (only when these paths are not Nix-managed symlinks):
    rm -f /etc/systemd/system/tmp-inode-guard.timer /etc/systemd/system/tmp-inode-guard.service /usr/local/sbin/tmp-inode-guard
    rm -rf /usr/local/share/tmp-inode-guard
    systemctl daemon-reload
  '';
  keySweepLib = pkgs.runCommand "crew-key-sweep-lib" { } ''
    mkdir -p $out
    ln -s ${pkgs.gitleaks}/bin/gitleaks $out/gitleaks
    install -m 755 ${../../blueprint/maintenance/key-sweep/crew-key-sweep.py} $out/crew-key-sweep.py
    install -m 755 ${../../blueprint/maintenance/key-sweep/crew-key-sweep-excludes} $out/crew-key-sweep-excludes
    install -m 755 ${../../blueprint/maintenance/key-sweep/crew-key-sweep-start} $out/crew-key-sweep-start
    install -m 644 ${../../blueprint/maintenance/key-sweep/gitleaks.toml} $out/gitleaks.toml
    install -m 644 ${../../blueprint/maintenance/key-sweep/report.tmpl} $out/report.tmpl
    install -m 644 ${../../blueprint/maintenance/key-sweep/skip.list} $out/skip.list
    install -m 644 ${../../blueprint/maintenance/key-sweep/excludes.rules} $out/excludes.rules
    cat ${../../blueprint/maintenance/key-sweep/expected.list} ${pkgs.writeText "crew-key-sweep-expected" (lib.concatMapStrings (row: "${row}\n") keySweepCfg.expected)} > $out/expected.list
    ${pkgs.python3}/bin/python3 -I $out/crew-key-sweep.py check-lists $out
  '';
  keySweepStart = pkgs.writeShellScript "crew-key-sweep-start" ''
    export PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.systemd pkgs.bash ]}:$PATH
    exec ${pkgs.bash}/bin/bash ${keySweepLib}/crew-key-sweep-start "$@"
  '';
  keySweepUndo = pkgs.writeText "crew-key-sweep-undo" ''
    systemctl disable --now crew-key-sweep.timer
    rm -f /usr/local/lib/crew-key-sweep
    rm -rf /var/lib/crew-key-sweep /usr/local/share/crew-key-sweep /run/systemd/system/crew-key-sweep.service.d
    systemctl daemon-reload
  '';
  sentruxPluginsSyncBin = pkgs.writeShellScript "sentrux-plugins-sync" ''
    export PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.getent pkgs.bash ]}:$PATH
    exec ${pkgs.bash}/bin/bash ${../../blueprint/maintenance/sentrux-plugins-sync} "$@"
  '';
  sentruxPluginsUndo = pkgs.writeText "sentrux-plugins-sync-undo" ''
    # Managed by Crewship (Nix): undo steps for sentrux-plugins-sync.
    # Persistent undo (survives system-manager switches):
    #   Set `crewship.sentruxPlugins.enable = false;` in the host Nix config and switch.
    systemctl disable --now sentrux-plugins-sync.path
    rm -f /etc/systemd/system/sentrux-plugins-sync.path /etc/systemd/system/sentrux-plugins-sync.service /usr/local/sbin/sentrux-plugins-sync
    rm -rf /usr/local/share/sentrux-plugins-sync
    systemctl daemon-reload
    # To restore a backed-up plugins directory for ${sentruxPluginsCfg.account}:
    #   home=$(getent passwd ${lib.escapeShellArg sentruxPluginsCfg.account} | cut -d: -f6)
    #   rm -f "$home/.sentrux/plugins"
    #   mv "$(ls -td "$home/.local/state/crewship"/sentrux-plugins-backup-*/plugins | head -n1)" "$home/.sentrux/plugins"
  '';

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
  # The pinned store tools come first, so a seeded script cannot shadow a harness.
  agentSessionSearchPath = "${agentSessionPath}:${agentStateHome}/.local/bin:/usr/bin:/bin";

  # Harness configuration the launcher copies from the crew account into the agent state folder.
  # The sandbox hides the crew home, so omp, Claude and the managed scripts read their own
  # agent-owned copies inside the work folder. The helper runs as root only to read the crew home,
  # and extracts as the agent account with runuser, so root never writes or chowns inside workDir.
  # Session logs, databases, cloned repositories and Claude's login stay behind; omp's own login
  # comes along, because omp cannot start a session without it.
  agentSeedScript = pkgs.writeShellScript "crewship-agent-seed" ''
    set -euo pipefail
    home=${lib.escapeShellArg home}
    state=${lib.escapeShellArg agentStateHome}
    agent=${lib.escapeShellArg agentUser}
    runuser=${lib.escapeShellArg "${pkgs.util-linux}/bin/runuser"}
    tar=${lib.escapeShellArg "${pkgs.gnutar}/bin/tar"}
    as_agent() { "$runuser" -u "$agent" -- "$@"; }
    copy() { # copy <source folder> <agent folder> [tar --exclude options]
      local src=$1 dest=$2
      shift 2
      [ -d "$src" ] || return 0
      as_agent mkdir -p "$dest"
      "$tar" -C "$src" "$@" -cf - . | as_agent "$tar" -C "$dest" -xf -
    }
    as_agent mkdir -p "$state/.config" "$state/.local/share" "$state/.local/state" "$state/.cache"
    copy "$home/.omp" "$state/.omp" \
      --exclude=./agent/sessions --exclude=./agent/logs --exclude=./agent/state --exclude=./agent/puppeteer
    copy "$home/.no-mistakes" "$state/.no-mistakes" \
      --exclude='./state.sqlite*' --exclude=./repos --exclude=./logs --exclude=./worktrees
    copy "$home/.claude" "$state/.claude" \
      --exclude=./.credentials.json --exclude=./projects --exclude=./todos --exclude=./shell-snapshots \
      --exclude=./statsig --exclude=./history.jsonl --exclude=./file-history
    copy "$home/.agents" "$state/.agents"
    copy "$home/.local/share/crewship" "$state/.local/share/crewship"
    copy "$home/.local/bin" "$state/.local/bin"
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
      resolved="$(PATH=${lib.escapeShellArg agentSessionSearchPath} command -v -- "$cmd" || true)"
      if [ -n "$resolved" ]; then
        cmd="$resolved"
      fi
    fi
    # A command already started by the launcher runs as the agent account: keep it there
    # without asking for sudo, so tools that call the launcher again stay sandboxed.
    if [ "$(id -u)" = "$(id -u ${agentUser} 2>/dev/null || true)" ]; then
      export PATH=${lib.escapeShellArg agentSessionSearchPath}
      exec "$cmd" "$@"
    fi
    prefix=()
    if [ "$(id -u)" -ne 0 ]; then
      prefix=(sudo --)
    fi
    # Copy the crew account's harness config into the agent-owned state folder before the sandbox
    # starts. The crew home is mode 0700, so the source is read by root and extracted as agent.
    "''${prefix[@]}" ${agentSeedScript}
    # With hostWebProxy the host's nftables rules send this uid's web traffic to a local proxy, and
    # IPAddressDeny would block it: systemd's address filter runs before that redirect.
    # Without it the session reaches only localhost.
    # Create writable harness state folders as `agent` INSIDE the sandbox so root never
    # touches paths inside the agent-owned work folder (preventing symlink chown attacks).
    # ProtectSystem=strict makes /var read-only, so cargo in the session could not write its target-dir on the Rust
    # build tmpfs. The leading - lets the session start on a host whose tmpfs is not mounted (ConditionMemory).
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
      --setenv=PATH=${lib.escapeShellArg agentSessionSearchPath} \
      ${lib.optionalString pkgGuard.enable "--setenv=NPM_CONFIG_USERCONFIG=${lib.escapeShellArg "${agentHome}/.npmrc"}"} \
      ${lib.optionalString pkgGuard.enable "--setenv=UV_CONFIG_FILE=${lib.escapeShellArg "${agentHome}/.config/uv/uv.toml"}"} \
      -p NoNewPrivileges=yes \
      -p ProtectSystem=strict \
      -p ProtectHome=tmpfs \
      -p BindPaths=${lib.escapeShellArg agentCfg.workDir} \
      ${lib.optionalString firstmateIdmapOn (
        lib.concatStringsSep " " (
          [ "-p BindReadOnlyPaths=${lib.escapeShellArg "${firstmateAgentRoot}:${firstmateAgentDir}"}" ]
          ++ map (d: "-p BindPaths=${lib.escapeShellArg "${firstmateBackingRoot}/${d}:${firstmateAgentDir}/${d}"}") firstmateSharedDirs
        )
      )} \
      ${lib.optionalString pkgGuard.enable "-p ReadOnlyPaths=${lib.escapeShellArg "${agentHome}/.npmrc"} -p ReadOnlyPaths=${lib.escapeShellArg "${agentHome}/.config/uv/uv.toml"}"} \
      -p PrivateTmp=yes \
      ${lib.optionalString cs.rustRamDisk.enable "-p ReadWritePaths=-${lib.escapeShellArg cs.rustRamDisk.mountPoint}"} \
      ${lib.optionalString (!agentCfg.hostWebProxy) "-p IPAddressDeny=any -p IPAddressAllow=localhost"} \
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
  crewship.tmpInodeGuard.enable = lib.mkDefault (cs.on "agents");
  crewship.keySweep.enable = lib.mkDefault (cs.on "agents");
  crewship.sentruxPlugins.enable = lib.mkDefault (
    (cs.on "agents")
    && ((cs.doc.infinitary.account or "") != "")
    && ((cs.doc.infinitary.account or "") != user)
  );
  crewship.sentruxPlugins.account = lib.mkDefault (cs.doc.infinitary.account or "");

  assertions = [
    {
      assertion = !sentruxPluginsCfg.enable || sentruxPluginsCfg.account != "";
      message = "crewship.sentruxPlugins.account must be non-empty when crewship.sentruxPlugins.enable = true.";
    }
    {
      assertion = !sentruxPluginsCfg.enable || sentruxPluginsCfg.account != user;
      message = "crewship.sentruxPlugins.account must differ from crewship.config.user so it does not conflict with Home Manager.";
    }
    {
      assertion = !sentruxPluginsCfg.enable || lib.hasPrefix "/" sentruxPluginsCfg.profilePath;
      message = "crewship.sentruxPlugins.profilePath must be an absolute path.";
    }
    {
      assertion = !agentCfg.firstmateIdmap || agentCfg.enable;
      message = "crewship.lockdown.agentUser.firstmateIdmap requires crewship.lockdown.agentUser.enable = true.";
    }
    {
      assertion = !agentCfg.firstmateIdmap || (cs.on "firstmate");
      message = "crewship.lockdown.agentUser.firstmateIdmap requires profiles.firstmate = true.";
    }
    {
      assertion = !agentCfg.firstmateIdmap
        || !(firstmateBackingRootNorm == agentWorkDirNorm
          || lib.hasPrefix "${agentWorkDirNorm}/" firstmateBackingRootNorm
          || lib.hasPrefix "${firstmateBackingRootNorm}/" agentWorkDirNorm);
      message = "Firstmate ID-map backing root (${firstmateBackingRootNorm}) and agent-writable workDir (${agentWorkDirNorm}) must not overlap or nest inside each other.";
    }
  ];

  users.groups = lib.mkIf agentCfg.enable {
    ${agentUser} = lib.optionalAttrs firstmateIdmapOn { gid = agentGid; };
  };

  users.users = lib.mkIf agentCfg.enable {
    ${agentUser} = {
      isSystemUser = true;
      group = agentUser;
      home = agentHome;
      createHome = true;
      shell = cs.paths.bash;
      extraGroups = [ ];
    } // lib.optionalAttrs firstmateIdmapOn { uid = agentUid; };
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
    ++ lib.optionals firstmateIdmapOn (
      [
        "d /srv/crew-worktrees 0755 root root -"
        "d ${firstmateBackingRoot} 0755 root root -"
        "d ${firstmateAgentDir} 0755 root root -"
        "d ${firstmateDir} 0700 ${user} ${group} -"
        "d /usr/local/share/crewship-firstmate-idmap 0755 root root -"
        "L+ /usr/local/share/crewship-firstmate-idmap/UNDO - root root - ${firstmateIdmapUndo}"
      ]
      ++ map (d: "d ${firstmateBackingRoot}/${d} 0700 ${agentUser} ${agentUser} -") firstmateSharedDirs
    )
    ++ lib.optionals tmpInodeGuardCfg.enable [
      "L+ /usr/local/sbin/tmp-inode-guard - root root - ${tmpInodeGuardBin}"
      "d /usr/local/share/tmp-inode-guard 0755 root root -"
      "L+ /usr/local/share/tmp-inode-guard/UNDO - root root - ${tmpInodeGuardUndo}"
    ]
    ++ lib.optionals keySweepCfg.enable [
      "L+ /usr/local/lib/crew-key-sweep - root root - ${keySweepLib}"
      "d /usr/local/share/crew-key-sweep 0755 root root -"
      "L+ /usr/local/share/crew-key-sweep/UNDO - root root - ${keySweepUndo}"
    ]
    ++ lib.optionals sentruxPluginsCfg.enable [
      "L+ /usr/local/sbin/sentrux-plugins-sync - root root - ${sentruxPluginsSyncBin}"
      "d /usr/local/share/sentrux-plugins-sync 0755 root root -"
      "L+ /usr/local/share/sentrux-plugins-sync/UNDO - root root - ${sentruxPluginsUndo}"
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

  # Refuse the switch (docs/runner-up.md) before tmpfiles creates folders on the mount:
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

  # Refuse switching when Firstmate ID-map backing paths or parent ownership violate the trust boundary.
  system-manager.preActivationAssertions.crewshipFirstmateIdmap = lib.mkIf firstmateIdmapOn {
    enable = true;
    script = ''
      set -euo pipefail
      backing_root=${lib.escapeShellArg firstmateBackingRoot}
      agent_fm_dir=${lib.escapeShellArg firstmateAgentDir}
      work_dir=${lib.escapeShellArg agentCfg.workDir}
      workspace_dir=${lib.escapeShellArg cs.doc.workspace}
      firstmate_dir=${lib.escapeShellArg firstmateDir}
      backing_root="''${backing_root%/}"
      work_dir="''${work_dir%/}"
      case "$backing_root" in
        "$work_dir"|"$work_dir"/*)
          echo "Firstmate backing root $backing_root must not sit inside agent workDir $work_dir." >&2
          exit 1
          ;;
      esac
      case "$work_dir" in
        "$backing_root"|"$backing_root"/*)
          echo "Agent workDir $work_dir must not sit inside Firstmate backing root $backing_root." >&2
          exit 1
          ;;
      esac
      if id -u ${lib.escapeShellArg agentUser} >/dev/null 2>&1; then
        actual_uid="$(id -u ${lib.escapeShellArg agentUser})"
        actual_gid="$(id -g ${lib.escapeShellArg agentUser})"
        if [ "$actual_uid" != "${toString agentUid}" ] || [ "$actual_gid" != "${toString agentGid}" ]; then
          echo "Expected ${agentUser} UID:GID ${toString agentUid}:${toString agentGid}, got $actual_uid:$actual_gid." >&2
          exit 1
        fi
      fi
      check_dir() {
        local path=$1 want=$2
        if [ -L "$path" ]; then
          echo "Refusing symlink at $path." >&2
          exit 1
        fi
        [ -e "$path" ] || return 0
        if [ ! -d "$path" ]; then
          echo "Expected directory at $path." >&2
          exit 1
        fi
        local got
        got="$(stat -c '%u:%g:%a' "$path")"
        if [ "$got" != "$want" ]; then
          echo "Expected $path owner:mode $want, got $got." >&2
          exit 1
        fi
      }
      check_dir "/srv/crew-worktrees" "0:0:755"
      check_dir "$backing_root" "0:0:755"
      check_dir "$agent_fm_dir" "0:0:755"
      for d in ${lib.concatMapStringsSep " " lib.escapeShellArg firstmateSharedDirs}; do
        check_dir "$backing_root/$d" "${toString agentUid}:${toString agentGid}:700"
      done
      if [ -L "$workspace_dir" ]; then
        echo "Refusing symlink at $workspace_dir." >&2
        exit 1
      fi
      if [ -e "$workspace_dir" ] && [ ! -d "$workspace_dir" ]; then
        echo "Expected directory at $workspace_dir." >&2
        exit 1
      fi
      if [ -L "$firstmate_dir" ]; then
        echo "Refusing symlink at $firstmate_dir." >&2
        exit 1
      fi
      if [ -e "$firstmate_dir" ]; then
        if [ ! -d "$firstmate_dir" ]; then
          echo "Expected directory at $firstmate_dir." >&2
          exit 1
        fi
        got_fm="$(stat -c '%u:%g' "$firstmate_dir")"
        if [ "$got_fm" != "${toString crewUid}:${toString crewGid}" ]; then
          echo "Expected $firstmate_dir owner ${toString crewUid}:${toString crewGid}, got $got_fm." >&2
          exit 1
        fi
      fi
    '';
  };

  systemd.packages = lib.optional (stagedUnitNames != [ ]) stagedUnits;

  systemd.mounts = lib.optionals firstmateIdmapOn (
    map (d: {
      enable = !firstmateIdmapStaged;
      description = "ID-mapped bind mount for Firstmate ${d} (Crewship managed)";
      what = "${firstmateBackingRoot}/${d}";
      where = "${firstmateDir}/${d}";
      type = "none";
      options = firstmateIdmapMountOptions;
      mountConfig.DirectoryMode = "0700";
      requires = [ "crewship-firstmate-mount-dirs.service" ];
      after = [ "crewship-firstmate-mount-dirs.service" ];
      unitConfig.RequiresMountsFor = [ "/srv/crew-worktrees" ];
      # When staged (start_services = false), use multi-user.target instead of local-fs.target:
      # system-manager-units links staged target.wants directories straight from the read-only store,
      # so a staged local-fs.target.wants collides with managed local-fs.target mounts such as rust-ram-disk.
      wantedBy = if firstmateIdmapStaged then [ "multi-user.target" ] else [ "local-fs.target" "system-manager.target" ];
    }) firstmateSharedDirs
  );

  systemd.services = lib.mkMerge [
    (lib.mkIf firstmateIdmapOn {
      crewship-firstmate-mount-dirs = {
        enable = !firstmateIdmapStaged;
        description = "Ensure Firstmate parent directory exists with crew ownership (Crewship managed)";
        after = [ "local-fs-pre.target" ];
        before = firstmateMountUnits;
        unitConfig = {
          DefaultDependencies = false;
          RequiresMountsFor = [ home cs.doc.workspace ];
        };
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${firstmateMountDirsScript}";
        };
      };
    })
    (lib.mkIf blazeXfsEnabled {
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
    })
    (lib.mkIf tmpInodeGuardCfg.enable {
      tmp-inode-guard = {
        enable = !tmpInodeGuardStaged;
        description = "Remove /tmp entries of closed tasks and stale tests, and warn before an account reaches its limit";
        serviceConfig = {
          Type = "oneshot";
          Environment = [
            "THRESHOLD=${toString tmpInodeGuardCfg.thresholdPercent}"
            "AGE_MIN=${toString tmpInodeGuardCfg.ageMinutes}"
            "WARN_PERCENT=${toString tmpInodeGuardCfg.warnPercent}"
            "TASK_LIST=${tmpInodeGuardCfg.taskList}"
            "FM_HOME=${firstmateDir}"
            "ALERT_USER=${cs.doc.user}"
            "HOME=${cs.doc.home}"
          ];
          ExecStart = "${tmpInodeGuardBin}";
          SuccessExitStatus = 75;
          Nice = 10;
          IOSchedulingClass = "idle";
        };
      };
    })
    (lib.mkIf sentruxPluginsCfg.enable {
      sentrux-plugins-sync = {
        enable = !sentruxPluginsStaged;
        description = "Link sentrux plugins to the active profile sentrux bundle (Crewship managed)";
        wantedBy = [ "multi-user.target" ];
        serviceConfig = {
          Type = "oneshot";
          User = sentruxPluginsCfg.account;
          NoNewPrivileges = true;
          ExecStart = lib.escapeShellArgs [
            sentruxPluginsSyncBin
            "--account"
            sentruxPluginsCfg.account
            "--profile"
            sentruxPluginsCfg.profilePath
          ];
        };
      };
    })
    (lib.mkIf keySweepCfg.enable {
      crew-key-sweep = {
        enable = !keySweepStaged;
        description = "Sweep the agents box for plain-text keys (Crewship managed)";
        restartIfChanged = false;
        serviceConfig = {
          Type = "oneshot";
          ExecStart = "${pkgs.python3}/bin/python3 -I ${keySweepLib}/crew-key-sweep.py run";
          SyslogIdentifier = "crew-key-sweep";
          StateDirectory = "crew-key-sweep";
          StateDirectoryMode = "0700";
          UMask = "0077";
          PrivateNetwork = true;
          PrivateTmp = true;
          ProtectSystem = "strict";
          ProtectHome = "read-only";
          NoNewPrivileges = true;
          CapabilityBoundingSet = "CAP_DAC_READ_SEARCH";
          RestrictAddressFamilies = [ "AF_UNIX" ];
          ProtectKernelTunables = true;
          ProtectKernelModules = true;
          ProtectControlGroups = true;
          LimitCORE = 0;
          Environment = "GOMAXPROCS=4";
          Nice = 19;
          IOSchedulingClass = "best-effort";
          IOSchedulingPriority = 7;
          IOReadBandwidthMax = map (disk: "${disk} 100M") keySweepDisks;
          IOReadIOPSMax = map (disk: "${disk} 1000") keySweepDisks;
          TimeoutStartSec = "20h";
          CPUQuota = "400%";
          CPUWeight = 50;
          InaccessiblePaths = map (p: "-${p}") keySweepSkipPaths;
        };
      };
      crew-key-sweep-start = {
        enable = !keySweepStaged;
        description = "Generate key sweep exclusions and start the sweep (Crewship managed)";
        serviceConfig = {
          Type = "oneshot";
          ExecStart = "${keySweepStart}";
          TimeoutStartSec = "2min";
        };
      };
    })
  ];

  systemd.paths = lib.mkIf sentruxPluginsCfg.enable {
    sentrux-plugins-sync = {
      enable = !sentruxPluginsStaged;
      description = "Watch profile for sentrux plugin updates (Crewship managed)";
      wantedBy = if sentruxPluginsStaged then [ "paths.target" ] else [ "paths.target" "system-manager.target" ];
      pathConfig = {
        PathChanged = sentruxPluginsCfg.profilePath;
        Unit = "sentrux-plugins-sync.service";
      };
    };
  };

  systemd.timers = lib.mkMerge [
    (lib.mkIf blazeXfsEnabled {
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
    })
    (lib.mkIf tmpInodeGuardCfg.enable {
      tmp-inode-guard = {
        enable = !tmpInodeGuardStaged;
        description = "Check /tmp inode and block use every 30 minutes";
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnBootSec = "10min";
          OnUnitActiveSec = "30min";
          Unit = "tmp-inode-guard.service";
        };
      };
    })
    (lib.mkIf keySweepCfg.enable {
      crew-key-sweep = {
        enable = !keySweepStaged;
        description = "Sweep the agents box for plain-text keys once a day (Crewship managed)";
        wantedBy = [ "timers.target" ];
        timerConfig = {
          OnCalendar = "daily";
          RandomizedDelaySec = "1h";
          Persistent = true;
          Unit = "crew-key-sweep-start.service";
        };
      };
    })
  ];
}
