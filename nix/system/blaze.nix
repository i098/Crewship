# Blaze 0.20261105.4 system package, RAM-backed XFS (reflink=1) cache (>= 240 GiB RAM),
# offline boot-time toolchain link, and periodic cache pruning timer.
# Smaller hosts fail ConditionMemory cleanly on the RAM mount and keep ~/.cache/blaze on disk.
{ lib, pkgs, cs, ... }:
let
  b = cs.blaze;
  blazePkg = pkgs.callPackage ../pkgs/blaze-offline.nix { };
  toolchainName = blazePkg.toolchainName;
  toolchainsDir = "${b.home}/.blaze/toolchains";
  cachePath = "${b.home}/.cache/blaze";
  ramBackingDir = "/run/infinitary-blaze-ram";
  ramImagePath = "${ramBackingDir}/cache.xfs";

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
  mountRamXfs = pkgs.writeShellScript "infinitary-blaze-mount-ram-xfs" ''
    set -eu
    cache_dir=${lib.escapeShellArg cachePath}
    img=${lib.escapeShellArg ramImagePath}
    ${pkgs.coreutils}/bin/mkdir -p "$cache_dir"
    if [ "$(${pkgs.util-linux}/bin/findmnt -n -o FSTYPE --mountpoint "$cache_dir" 2>/dev/null || true)" != "xfs" ]; then
      ${pkgs.coreutils}/bin/rm -f "$img"
      ${pkgs.coreutils}/bin/truncate -s 16G "$img"
      ${pkgs.xfsprogs}/bin/mkfs.xfs -q -m reflink=1,crc=1 "$img"
      ${pkgs.util-linux}/bin/mount -o loop,nosuid,nodev "$img" "$cache_dir"
    fi
    ${pkgs.coreutils}/bin/chown ${lib.escapeShellArg "${toString b.uid}:${b.group}"} "$cache_dir"
    ${pkgs.coreutils}/bin/chmod 0700 "$cache_dir"
    ${pkgs.coreutils}/bin/install -m 0644 -o ${lib.escapeShellArg (toString b.uid)} -g ${lib.escapeShellArg b.group} ${gcSettingsFile} "$cache_dir/gc.json"
  '';

  unmountRamXfs = pkgs.writeShellScript "infinitary-blaze-unmount-ram-xfs" ''
    set -eu
    cache_dir=${lib.escapeShellArg cachePath}
    img=${lib.escapeShellArg ramImagePath}
    if ${pkgs.util-linux}/bin/findmnt -n --mountpoint "$cache_dir" >/dev/null 2>&1; then
      ${pkgs.util-linux}/bin/umount "$cache_dir"
    fi
    ${pkgs.coreutils}/bin/rm -f "$img"
  '';
in
{
  config = lib.mkIf b.enable {
    environment.systemPackages = [ blazePkg ];

    systemd.tmpfiles.rules = [
      "d ${b.home}/.blaze 0700 ${toString b.uid} ${b.group} -"
      "d ${toolchainsDir} 0700 ${toString b.uid} ${b.group} -"
      "d ${b.home}/.cache 0755 ${toString b.uid} ${b.group} -"
      "d ${cachePath} 0700 ${toString b.uid} ${b.group} -"
    ];

    systemd.mounts = [
      {
        description = "Infinitary Blaze RAM backing tmpfs (Crewship managed)";
        what = "tmpfs";
        where = ramBackingDir;
        type = "tmpfs";
        options = "size=17G,mode=0700,nosuid,nodev";
        mountConfig.DirectoryMode = "0700";
        unitConfig.ConditionMemory = ">=${b.minMemory}";
        wantedBy = [ "local-fs.target" "system-manager.target" ];
      }
    ];

    systemd.services.infinitary-blaze-ram-xfs = {
      description = "Mount 16 GiB RAM-backed XFS (reflink=1) Blaze cache (Crewship managed)";
      wantedBy = [ "local-fs.target" "system-manager.target" ];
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
      description = "Link pinned Blaze Rust toolchain and verify offline readiness (Crewship managed)";
      wantedBy = [ "multi-user.target" "system-manager.target" ];
      after = [ "infinitary-blaze-ram-xfs.service" ];
      wants = [ "infinitary-blaze-ram-xfs.service" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        User = toString b.uid;
        Group = b.group;
        NoNewPrivileges = true;
        Environment = "HOME=${b.home}";
        ExecStartPre = "${pkgs.coreutils}/bin/ln -sfn ${blazePkg}/share/blaze/toolchains/${toolchainName} ${lib.escapeShellArg "${toolchainsDir}/${toolchainName}"}";
        ExecStart = "${blazePkg}/bin/blaze toolchain --json";
      };
    };

    systemd.services.infinitary-blaze-prune = {
      description = "Prune stale Blaze cache objects (Crewship managed)";
      after = [ "infinitary-blaze-seed.service" ];
      serviceConfig = {
        Type = "oneshot";
        User = toString b.uid;
        Group = b.group;
        NoNewPrivileges = true;
        Environment = "HOME=${b.home}";
        ExecStart = "${blazePkg}/bin/blaze cache gc";
      };
    };

    systemd.timers.infinitary-blaze-prune = {
      description = "Hourly Blaze cache prune timer (Crewship managed)";
      wantedBy = [ "timers.target" "system-manager.target" ];
      timerConfig = {
        OnCalendar = "hourly";
        RandomizedDelaySec = "5m";
        Persistent = true;
      };
    };
  };
}
