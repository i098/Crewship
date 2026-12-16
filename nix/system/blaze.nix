# Blaze 0.20261202.1 system package, capped tmpfs store (>= 240 GiB RAM), and offline boot-time toolchain seeding.
# Smaller hosts fail ConditionMemory cleanly on the mount and keep ~/.blaze/store on disk.
{ lib, pkgs, cs, ... }:
let
  b = cs.blaze;
  blazePkg = pkgs.callPackage ../pkgs/blaze.nix { };
  infinitaryBlazeSeed = pkgs.callPackage ../pkgs/infinitary-blaze-seed.nix { };
  storePath = "${b.home}/.blaze/store";
  mountOptions = "size=${b.storeSize},nr_inodes=2M,mode=0700,uid=${toString b.uid},nosuid,nodev";
  # Systemd unit name escaping for mount points: strip leading '/', escape '-' to \x2d, '/' to '-'.
  # Matches `systemd-escape --path --suffix=mount` (e.g. /home/crew/.blaze/store -> home-crew-.blaze-store.mount).
  escapeSegment = s:
    lib.replaceStrings [ "-" ] [ "\\x2d" ] s;
  mountUnit =
    let
      stripped = lib.removePrefix "/" storePath;
      parts = lib.splitString "/" stripped;
    in
    "${lib.concatMapStringsSep "-" escapeSegment parts}.mount";
in
{
  config = lib.mkIf b.enable {
    environment.systemPackages = [ blazePkg infinitaryBlazeSeed ];

    systemd.tmpfiles.rules = [
      "d ${b.home}/.blaze 0700 ${toString b.uid} ${b.group} -"
    ];

    systemd.mounts = [
      {
        description = "Infinitary Blaze store tmpfs (Crewship managed)";
        what = "tmpfs";
        where = storePath;
        type = "tmpfs";
        options = mountOptions;
        mountConfig.DirectoryMode = "0700";
        unitConfig.ConditionMemory = ">=${b.minMemory}";
        wantedBy = [ "local-fs.target" "system-manager.target" ];
      }
    ];

    systemd.services.infinitary-blaze-seed = {
      description = "Seed Blaze toolchain shelf and warm offline store (Crewship managed)";
      after = [ "local-fs.target" mountUnit ];
      wants = [ mountUnit ];
      wantedBy = [ "multi-user.target" "system-manager.target" ];
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        User = toString b.uid;
        Group = b.group;
        NoNewPrivileges = true;
        ExecStart = lib.concatStringsSep " " [
          "${infinitaryBlazeSeed}/bin/infinitary-blaze-seed"
          "--home"
          (lib.escapeShellArg b.home)
          "--shelf"
          "${blazePkg}/share/blaze/toolchain"
          "--blaze"
          "${blazePkg}/bin/blaze"
          "--store-max-gb"
          (toString b.storeMaxGb)
        ];
      };
    };
  };
}
