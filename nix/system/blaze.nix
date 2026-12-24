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
  # Resolve ~/.cache symlinks (e.g. /srv/crew-cache/...) instead of using systemd-tmpfiles,
  # which rejects non-directory symlinks under a user home.
  mountRamXfs = pkgs.writeShellScript "infinitary-blaze-mount-ram-xfs" ''
    set -eu
    home_cache=${lib.escapeShellArg "${b.home}/.cache"}
    cache_dir=${lib.escapeShellArg cachePath}
    img=${lib.escapeShellArg ramImagePath}
    if [ ! -e "$home_cache" ] && [ ! -L "$home_cache" ]; then
      ${pkgs.coreutils}/bin/install -d -m 0755 -o ${lib.escapeShellArg (toString b.uid)} -g ${lib.escapeShellArg b.group} "$home_cache"
    fi
    ${pkgs.coreutils}/bin/mkdir -p "$cache_dir"
    real_cache="$(${pkgs.coreutils}/bin/readlink -f "$cache_dir")"
    if [ "$(${pkgs.util-linux}/bin/findmnt -n -o FSTYPE --mountpoint "$real_cache" 2>/dev/null || true)" != "xfs" ]; then
      ${pkgs.coreutils}/bin/rm -f "$img"
      ${pkgs.coreutils}/bin/truncate -s 16G "$img"
      ${pkgs.xfsprogs}/bin/mkfs.xfs -q -m reflink=1,crc=1 "$img"
      ${pkgs.util-linux}/bin/mount -o loop,nosuid,nodev "$img" "$real_cache"
    fi
    ${pkgs.coreutils}/bin/chown ${lib.escapeShellArg "${toString b.uid}:${b.group}"} "$real_cache"
    ${pkgs.coreutils}/bin/chmod 0700 "$real_cache"
    ${pkgs.coreutils}/bin/install -m 0644 -o ${lib.escapeShellArg (toString b.uid)} -g ${lib.escapeShellArg b.group} ${gcSettingsFile} "$real_cache/gc.json"
  '';

  unmountRamXfs = pkgs.writeShellScript "infinitary-blaze-unmount-ram-xfs" ''
    set -eu
    cache_dir=${lib.escapeShellArg cachePath}
    img=${lib.escapeShellArg ramImagePath}
    real_cache="$(${pkgs.coreutils}/bin/readlink -f "$cache_dir" 2>/dev/null || printf '%s' "$cache_dir")"
    if ${pkgs.util-linux}/bin/findmnt -n --mountpoint "$real_cache" >/dev/null 2>&1; then
      ${pkgs.util-linux}/bin/umount "$real_cache"
    fi
    ${pkgs.coreutils}/bin/rm -f "$img"
  '';

  seedBlazeToolchain = pkgs.writeShellScript "infinitary-blaze-seed-toolchain" ''
    set -eu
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
      enable = !staged;
      description = "Hourly Blaze cache prune timer (Crewship managed)";
      wantedBy = [ "timers.target" ] ++ switchWanted;
      timerConfig = {
        OnCalendar = "hourly";
        RandomizedDelaySec = "5m";
        Persistent = true;
      };
    };
  };
}
