# Host hardening for writable temporary directories and core dumps: /tmp as tmpfs with
# nosuid,nodev,noexec, /var/tmp as a nosuid,nodev,noexec bind mount, and fs.suid_dumpable=0.
# Shared by Crewship Nix hosts (system-manager) and standalone NixOS hosts that import this file.
{ config, lib, pkgs, ... }:
let
  inherit (lib) mkOption types optionalString;
  cfg = config.crewship.lockdown.tmpMounts;
  memoryCapsLib = import ./memory-caps-lib.nix { inherit lib; };
  hostFacts = config.crewship.facts or { };
  memoryCaps = memoryCapsLib.compute {
    memtotal_mb = hostFacts.memtotal_mb or null;
    swaptotal_mb = hostFacts.swaptotal_mb or null;
    levels = memoryCapsDoc;
  };
  memoryCapsDoc = (((config.crewship.config or { }).fleet or { }).memory_caps or { });
  memoryCapsOn = memoryCapsDoc.enabled or true;
  tmpSize = if memoryCapsOn && memoryCaps.enoughRam then "${toString memoryCaps.tmpfsMaxMiB}M" else "50%%";
  tmpOptions = "mode=1777,strictatime,nosuid,nodev"
    + optionalString cfg.tmpNoexec ",noexec"
    + ",size=${tmpSize},nr_inodes=1m,x-systemd.graceful-option=usrquota"
    + ",x-systemd.graceful-option=usrquota_block_hardlimit=${cfg.blockHardlimit}";
  # A bind mount inherits none of the source filesystem's mount flags, so nosuid,nodev,noexec
  # must be repeated on the bind itself.
  varTmpOptions = "bind,nosuid,nodev"
    + optionalString cfg.varTmpNoexec ",noexec";
  limitMatch = builtins.match "^([1-9][0-9]*)([kKmMgGtT])$" cfg.blockHardlimit;
  setquotaLimit =
    if limitMatch == null then
      throw "crewship.lockdown.tmpMounts.blockHardlimit must match <positive-integer><k|m|g|t>, got ${cfg.blockHardlimit}"
    else
      "${builtins.elemAt limitMatch 0}${lib.toUpper (builtins.elemAt limitMatch 1)}";
  tmpQuotaScript = pkgs.writeShellScript "crewship-tmp-quota" ''
    set -eu

    if ! ${pkgs.gawk}/bin/awk '
      $5 == "/tmp" {
        found = 0
        for (i = 6; i <= NF; i++) {
          if ($i == "-") {
            if ($(i + 1) == "tmpfs") {
              split($(i + 3), opts, ",")
              for (j in opts) {
                if (opts[j] == "usrquota") found = 1
              }
            }
            break
          }
        }
      }
      END { exit (found ? 0 : 1) }
    ' /proc/self/mountinfo; then
      exit 0
    fi

    apply_uid() {
      uid="$1"
      case "$uid" in
        ""|0|*[!0-9]*) return 0 ;;
      esac
      ${pkgs.quota}/bin/setquota -u "$uid" ${setquotaLimit} ${setquotaLimit} 0 0 /tmp
    }

    if [ "$#" -eq 1 ] && [ "$1" = "--active" ]; then
      status=0
      for dir in /run/user/[0-9]*; do
        [ -d "$dir" ] || continue
        if ! apply_uid "''${dir##*/}"; then
          status=1
        fi
      done
      exit "$status"
    fi

    for uid in "$@"; do
      apply_uid "$uid"
    done
  '';
  userRuntimeDirDropIn = pkgs.writeText "60-crewship-tmp-quota.conf" ''
    [Service]
    ExecStartPost=-${tmpQuotaScript} %i
  '';
  tmpQuotaUnits = pkgs.runCommand "crewship-tmp-quota-units" { } ''
    mkdir -p $out/lib/systemd/system/user-runtime-dir@.service.d
    cp ${userRuntimeDirDropIn} $out/lib/systemd/system/user-runtime-dir@.service.d/60-crewship-tmp-quota.conf
  '';
in
{
  options.crewship.lockdown.tmpMounts = {
    enable = mkOption {
      type = types.bool;
      default = true;
      description = "Mount /tmp as tmpfs with a per-user block hard limit, mount /var/tmp hard, and set fs.suid_dumpable=0.";
    };
    tmpEnable = mkOption {
      type = types.bool;
      default = cfg.enable;
      description = "Manage /tmp as tmpfs with usrquota_block_hardlimit and reapply it after systemd user-runtime-dir runs.";
    };
    varTmpEnable = mkOption {
      type = types.bool;
      default = cfg.enable;
      description = "Bind-mount /var/tmp with hardened mount flags.";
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

  config = lib.mkMerge [
    {
      assertions = lib.optional cfg.tmpEnable {
        assertion = limitMatch != null;
        message = "crewship.lockdown.tmpMounts.blockHardlimit must match <positive-integer><k|m|g|t> (got ${toString cfg.blockHardlimit})";
      };
    }
    (lib.mkIf cfg.tmpEnable {
      systemd.mounts = [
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
            X-StopOnRemoval = false;
          };
          wantedBy = [ "local-fs.target" "system-manager.target" ];
        }
      ];
      systemd.packages = [ tmpQuotaUnits ];
      systemd.services.crewship-tmp-quota = {
        description = "Reapply /tmp per-user block hard limit for active sessions (Crewship managed)";
        after = [ "tmp.mount" ];
        wantedBy = [ "multi-user.target" "system-manager.target" ];
        restartTriggers = [ tmpQuotaScript ];
        serviceConfig = {
          Type = "oneshot";
          ExecStart = "${tmpQuotaScript} --active";
        };
      };
    })
    (lib.mkIf cfg.varTmpEnable {
      systemd.mounts = [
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
    })
    (lib.mkIf (cfg.enable || cfg.tmpEnable || cfg.varTmpEnable) {
      # NixOS hosts apply this through boot.kernel.sysctl. system-manager hosts ignore boot.* and
      # load fs.suid_dumpable=0 from base.nix's 98-crew-harden-2.conf instead.
      boot.kernel.sysctl."fs.suid_dumpable" = 0;
    })
  ];
}
