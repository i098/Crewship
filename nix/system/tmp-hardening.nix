# Host hardening for writable temporary directories and core dumps: /tmp as tmpfs with
# nosuid,nodev,noexec, /var/tmp as a nosuid,nodev,noexec bind mount, and fs.suid_dumpable=0.
# Shared by Crewship Nix hosts (system-manager) and standalone NixOS hosts that import this file.
{ config, lib, ... }:
let
  inherit (lib) mkOption types optionalString;
  cfg = config.crewship.lockdown.tmpMounts;
  memoryCapsLib = import ./memory-caps-lib.nix { inherit lib; };
  hostFacts = config.crewship.facts or { };
  memoryCaps = memoryCapsLib.compute {
    memtotal_mb = hostFacts.memtotal_mb or null;
    swaptotal_mb = hostFacts.swaptotal_mb or null;
  };
  memoryCapsOn = ((((config.crewship.config or { }).fleet or { }).memory_caps or { }).enabled or true);
  tmpSize = if memoryCapsOn && memoryCaps.enoughRam then "${toString memoryCaps.tmpfsMaxMiB}M" else "50%";
  tmpOptions = "mode=1777,strictatime,nosuid,nodev"
    + optionalString cfg.tmpNoexec ",noexec"
    + ",size=${tmpSize},nr_inodes=1m,x-systemd.graceful-option=usrquota"
    + ",x-systemd.graceful-option=usrquota_block_hardlimit=${cfg.blockHardlimit}";
  # A bind mount inherits none of the source filesystem's mount flags, so nosuid,nodev,noexec
  # must be repeated on the bind itself.
  varTmpOptions = "bind,nosuid,nodev"
    + optionalString cfg.varTmpNoexec ",noexec";
in
{
  options.crewship.lockdown.tmpMounts = {
    enable = mkOption {
      type = types.bool;
      default = true;
      description = "Mount /tmp as tmpfs with a per-user block hard limit, mount /var/tmp hard, and set fs.suid_dumpable=0.";
    };
    blockHardlimit = mkOption {
      type = types.str;
      default = "32g";
      description = "Per-user tmpfs block hard limit for /tmp, such as 32g or 512m.";
    };
    tmpNoexec = mkOption {
      type = types.bool;
      default = true;
      description = ''
        Mount /tmp as tmpfs with noexec. Set false on hosts that run binaries or sandbox homes
        from /tmp (the agents profile does); /tmp stays executable and keeps the block hard limit.
      '';
    };
    varTmpNoexec = mkOption {
      type = types.bool;
      default = true;
      description = "Bind-mount /var/tmp with noexec, nosuid and nodev.";
    };
  };

  config = lib.mkIf cfg.enable {
    systemd.mounts =
      [
        {
          description = "Temporary Directory /tmp (Crewship managed)";
          what = "tmpfs";
          where = "/tmp";
          type = "tmpfs";
          options = tmpOptions;
          unitConfig = {
            ConditionPathIsSymbolicLink = "!/tmp";
            DefaultDependencies = false;
            Conflicts = "umount.target";
            Before = "local-fs.target umount.target";
            After = "swap.target";
          };
          wantedBy = [ "local-fs.target" "system-manager.target" ];
        }
      ]
      ++ [
        {
          description = "Harden /var/tmp mount flags (Crewship managed)";
          what = "/var/tmp";
          where = "/var/tmp";
          type = "none";
          options = varTmpOptions;
          unitConfig = {
            DefaultDependencies = false;
            After = "local-fs-pre.target";
            Before = "local-fs.target umount.target";
            Conflicts = "umount.target";
          };
          wantedBy = [ "local-fs.target" "system-manager.target" ];
        }
      ];

    # NixOS hosts apply this through boot.kernel.sysctl. system-manager hosts ignore boot.* and
    # load fs.suid_dumpable=0 from base.nix's 98-crew-harden-2.conf instead.
    boot.kernel.sysctl."fs.suid_dumpable" = 0;
  };
}
