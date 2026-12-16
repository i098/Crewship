# Capped tmpfs for Rust builds and hourly prune timer, gated on hosts with >= 240 GiB RAM.
# Smaller hosts fail ConditionMemory cleanly and keep Rust builds on disk.
{ lib, pkgs, cs, ... }:
let
  r = cs.rustRamDisk;
  infinitaryRustPrune = pkgs.callPackage ../pkgs/infinitary-rust-prune.nix { };
  mountOptions = "size=${r.size},nr_inodes=2M,mode=0700,uid=${toString r.uid},nosuid,nodev";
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

    systemd.services.infinitary-rust-prune = {
      description = "Prune Infinitary Rust build tmpfs (Crewship managed)";
      unitConfig = {
        ConditionMemory = ">=${r.minMemory}";
        ConditionPathIsMountPoint = r.mountPoint;
        RequiresMountsFor = r.mountPoint;
      };
      serviceConfig = {
        Type = "oneshot";
        User = toString r.uid;
        Nice = 10;
        MemoryMax = "512M";
        ProtectSystem = "strict";
        ReadWritePaths = r.mountPoint;
        NoNewPrivileges = true;
        ExecStart = "${infinitaryRustPrune}/bin/infinitary-rust-prune --mount ${lib.escapeShellArg r.mountPoint}";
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
