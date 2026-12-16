# Capped tmpfs for Rust builds and hourly prune timer, gated on hosts with >= 240 GiB RAM.
# Smaller hosts fail ConditionMemory cleanly and keep Rust builds on disk.
{ lib, pkgs, utils, cs, ... }:
let
  r = cs.rustRamDisk;
  mountUnit = "${utils.escapeSystemdPath r.mountPoint}.mount";
  infinitaryRustPrune = pkgs.callPackage ../pkgs/infinitary-rust-prune.nix { };
  mountOptions = lib.concatStringsSep "," (
    [
      "size=${r.size}"
      "nr_inodes=${r.inodes}"
      "mode=0700"
      "uid=${toString r.uid}"
    ]
    ++ lib.optionals (r.gid != null) [ "gid=${toString r.gid}" ]
    ++ [ "nosuid" "nodev" ]
  );
  initScript = pkgs.writeShellScript "infinitary-rust-build-init" ''
    set -eu
    PATH=/usr/sbin:/usr/bin:/sbin:/bin:${pkgs.coreutils}/bin
    chown ${lib.escapeShellArg "${r.owner}:${r.group}"} ${lib.escapeShellArg r.mountPoint}
    chmod 0700 ${lib.escapeShellArg r.mountPoint}
    install -d -m 0700 -o ${lib.escapeShellArg r.owner} -g ${lib.escapeShellArg r.group} ${lib.escapeShellArg "${r.mountPoint}/target"}
  '';
in
{
  config = lib.mkIf r.enable {
    systemd.mounts = [
      {
        description = "Infinitary Rust build tmpfs (Crewship managed)";
        what = "tmpfs";
        where = r.mountPoint;
        type = "tmpfs";
        options = mountOptions;
        mountConfig.DirectoryMode = "0700";
        unitConfig.ConditionMemory = ">=${r.minMemory}";
        wantedBy = [ "local-fs.target" "system-manager.target" ];
      }
    ];

    systemd.services.infinitary-rust-build-init = {
      description = "Ensure ownership and target directory on Infinitary Rust build tmpfs (Crewship managed)";
      after = [ mountUnit ];
      requires = [ mountUnit ];
      wantedBy = [ "system-manager.target" ];
      unitConfig = {
        ConditionMemory = ">=${r.minMemory}";
        ConditionPathIsMountPoint = r.mountPoint;
      };
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        ExecStart = "${initScript}";
      };
    };

    systemd.services.infinitary-rust-prune = {
      description = "Prune Infinitary Rust build tmpfs (Crewship managed)";
      unitConfig = {
        ConditionMemory = ">=${r.minMemory}";
        ConditionPathIsMountPoint = r.mountPoint;
        RequiresMountsFor = r.mountPoint;
      };
      serviceConfig = {
        Type = "oneshot";
        User = r.owner;
        Group = r.group;
        Nice = 10;
        MemoryMax = "512M";
        ProtectSystem = "strict";
        ReadWritePaths = r.mountPoint;
        NoNewPrivileges = true;
        ExecStart = lib.concatStringsSep " " [
          "${infinitaryRustPrune}/bin/infinitary-rust-prune"
          "--mount"
          (lib.escapeShellArg r.mountPoint)
          "--age-minutes"
          (toString r.ageMinutes)
          "--incremental-minutes"
          (toString r.incrementalMinutes)
          "--high-percent"
          (toString r.highPercent)
          "--low-percent"
          (toString r.lowPercent)
        ];
      };
    };

    systemd.timers.infinitary-rust-prune = {
      description = "Prune Infinitary Rust build tmpfs hourly (Crewship managed)";
      wantedBy = [ "timers.target" ];
      unitConfig.ConditionMemory = ">=${r.minMemory}";
      timerConfig = {
        OnCalendar = "hourly";
        RandomizedDelaySec = "120";
        Persistent = false;
      };
    };
  };
}
