# Blaze 0.20261105.4 system package, RAM-backed XFS (reflink=1) cache (>= 240 GiB RAM),
# offline boot-time toolchain link, and periodic cache pruning timer.
# Smaller hosts fail ConditionMemory cleanly on the RAM mount and keep ~/.cache/blaze on disk.
{ lib, pkgs, cs, ... }:
let
  b = cs.blaze;
  dataDir = cs.doc.data_dir;
  runnerUp = cs.doc.runner_up or { };
  blazeXfsMount = runnerUp.blaze_xfs_mount or "";
  blazePkg = (pkgs.callPackage ../pkgs/blaze.nix { }).offline;
  toolchainName = blazePkg.toolchainName;
  toolchainsDir = "${b.home}/.blaze/toolchains";
  ramBackingDir = "/run/infinitary-blaze-ram";
  ramImagePath = "${ramBackingDir}/cache.xfs";

  outputGuard = pkgs.writeShellScript "infinitary-blaze-output-guard" ''
    exec ${pkgs.python3}/bin/python3 ${../../blueprint/maintenance/blaze-output-guard} "$@"
  '';
  outputGuardArgs =
    [
      "--max-bytes"
      (toString b.outputMaxBytes)
      "--max-age-minutes"
      (toString b.outputMaxAgeMinutes)
      "--cache-root"
      b.cacheMount
      "--cache-root"
      "${b.home}/.cache/blaze"
      "--cache-root"
      "${b.home}/.blaze"
      "--scan-root"
      "/tmp"
      "--scan-root"
      "/var/tmp"
      "--scan-root"
      "/dev/shm"
    ]
    ++ lib.optionals (dataDir != "") [ "--scan-root" "${dataDir}/tmp" ]
    ++ lib.optionals (blazeXfsMount != "") [ "--scan-root" "${blazeXfsMount}/targets" ];

  # Blaze 0.20261105.4's default collector levels assume >= 30 GiB free (comfortable 30 GiB,
  # floor 20 GiB), which puts a 16 GiB RAM cache at full pressure immediately. Size levels to
  # the 16 GiB XFS volume (4 GiB comfortable free, 2 GiB floor, 80% dedicated share).
  gcSettingsFile = pkgs.writeText "infinitary-blaze-gc.json" (builtins.toJSON {
    comfortable_percent = 25;
    comfortable_gib = 4;
    floor_percent = 12;
    floor_gib = 2;
    share_percent = 80;
    auto = true;
  });

  # Blaze 0.20261105.4 requires FICLONE reflinks on ~/.cache/blaze, which bare tmpfs does not
  # support (EOPNOTSUPP). Format a 16 GiB sparse XFS (reflink=1) image inside a 17 GiB tmpfs
  # (1 GiB headroom for sparse metadata) and loopback-mount it at ~/.cache/blaze on boot.
  # The helper runs as root on a path the account controls; it explains how it never follows
  # an account symlink.
  ramXfs = pkgs.writeShellScript "infinitary-blaze-ram-xfs" ''
    export PATH=${lib.makeBinPath [ pkgs.coreutils pkgs.gawk pkgs.getent pkgs.gnugrep pkgs.util-linux pkgs.xfsprogs ]}
    exec ${pkgs.bash}/bin/bash ${../../blueprint/maintenance/infinitary-blaze-ram-xfs} "$@"
  '';
  mountRamXfs = lib.escapeShellArgs [ ramXfs "mount" b.cacheMount (toString b.uid) b.group ramImagePath gcSettingsFile ];
  unmountRamXfs = lib.escapeShellArgs [ ramXfs "unmount" b.cacheMount ramImagePath ];

  seedBlazeToolchain = pkgs.writeShellScript "infinitary-blaze-seed-toolchain" ''
    set -eu
    if ${pkgs.util-linux}/bin/mountpoint -q ${lib.escapeShellArg b.cacheMount}; then
      ${pkgs.coreutils}/bin/mkdir -p -m 0700 ${lib.escapeShellArg "${b.home}/.cache"}
      cache_link=${lib.escapeShellArg "${b.home}/.cache/blaze"}
      if [ -L "$cache_link" ] || [ ! -e "$cache_link" ]; then
        ${pkgs.coreutils}/bin/ln -sfn ${lib.escapeShellArg b.cacheMount} "$cache_link"
      fi
    fi
    ${pkgs.coreutils}/bin/mkdir -p -m 0700 ${lib.escapeShellArg "${b.home}/.blaze"} ${lib.escapeShellArg toolchainsDir}
    ${pkgs.coreutils}/bin/ln -sfn ${blazePkg}/share/blaze/toolchains/${toolchainName} ${lib.escapeShellArg "${toolchainsDir}/${toolchainName}"}
  '';

  # Respect cs.doc.start_services (CONTRIBUTING.md): when false, disable the units for
  # system-manager so switches never start, stop, or restart them (especially ram-xfs ExecStop),
  # and let agents-system.nix stage their unit files and boot .wants links via systemd.packages.
  staged = !cs.doc.start_services;
  switchWanted = lib.optionals (!staged) [ "system-manager.target" ];
in
{
  config = lib.mkIf b.enable {
    environment.systemPackages = [ blazePkg ];

    systemd.mounts = [
      {
        enable = !staged;
        description = "Infinitary Blaze RAM backing tmpfs (Crewship managed)";
        what = "tmpfs";
        where = ramBackingDir;
        type = "tmpfs";
        options = "size=17G,mode=0700,nosuid,nodev";
        mountConfig.DirectoryMode = "0700";
        unitConfig.ConditionMemory = ">=${b.minMemory}";
        wantedBy = if staged then [ "multi-user.target" ] else [ "local-fs.target" "system-manager.target" ];
      }
    ];

    systemd.services.infinitary-blaze-ram-xfs = {
      enable = !staged;
      description = "Mount 16 GiB RAM-backed XFS (reflink=1) Blaze cache (Crewship managed)";
      wantedBy = if staged then [ "multi-user.target" ] else [ "local-fs.target" "system-manager.target" ];
      after = [ "systemd-tmpfiles-setup.service" ];
      unitConfig = {
        ConditionMemory = ">=${b.minMemory}";
        RequiresMountsFor = ramBackingDir;
      };
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${mountRamXfs}";
        ExecStop = "${unmountRamXfs}";
      };
    };

    systemd.services.infinitary-blaze-seed = {
      enable = !staged;
      description = "Link pinned Blaze Rust toolchain and verify offline readiness (Crewship managed)";
      wantedBy = if staged then [ "multi-user.target" ] else [ "multi-user.target" "system-manager.target" ];
      after = [ "infinitary-blaze-ram-xfs.service" ];
      wants = [ "infinitary-blaze-ram-xfs.service" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        User = toString b.uid;
        Group = b.group;
        NoNewPrivileges = true;
        Environment = "HOME=${b.home}";
        ExecStartPre = "${seedBlazeToolchain}";
        ExecStart = "${blazePkg}/bin/blaze toolchain --json";
      };
    };

    systemd.services.infinitary-blaze-prune = {
      enable = !staged;
      description = "Prune old Blaze build outputs and enforce the Blaze output size cap (Crewship managed)";
      after = [ "infinitary-blaze-seed.service" ];
      restartIfChanged = false;
      serviceConfig = {
        Type = "oneshot";
        User = toString b.uid;
        Group = b.group;
        NoNewPrivileges = true;
        Environment = "HOME=${b.home}";
        ExecStart = lib.escapeShellArgs ([ outputGuard ] ++ outputGuardArgs);
        TimeoutStartSec = "30min";
        Nice = 10;
        IOSchedulingClass = "idle";
      };
    };

    systemd.timers.infinitary-blaze-prune = {
      enable = !staged;
      description = "Minutely Blaze output prune and size cap timer (Crewship managed)";
      wantedBy = [ "timers.target" ] ++ switchWanted;
      timerConfig = {
        OnCalendar = "minutely";
        AccuracySec = "5s";
        RandomizedDelaySec = "5s";
        Persistent = true;
      };
    };
  };
}
