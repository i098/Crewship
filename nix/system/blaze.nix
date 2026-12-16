# Blaze 0.20261202.1 system package, capped tmpfs store (>= 240 GiB RAM), and offline boot-time toolchain seeding.
# Smaller hosts fail ConditionMemory cleanly on the mount and keep ~/.blaze/store on disk.
{ lib, pkgs, cs, ... }:
let
  b = cs.blaze;
  blazePkg = pkgs.callPackage ../pkgs/blaze.nix { };
  storePath = "${b.home}/.blaze/store";
  toolchainPath = "${b.home}/.blaze/toolchain";
  clangShelfDir = "${toolchainPath}/clang";
  clangSha256 = blazePkg.clangSha256;
  # 16G tmpfs gives headroom above blaze's built-in 12 GiB default GC budget (DEFAULT_MAX_STORE_BYTES).
  mountOptions = "size=16G,nr_inodes=2M,mode=0700,uid=${toString b.uid},nosuid,nodev";
in
{
  config = lib.mkIf b.enable {
    environment.systemPackages = [ blazePkg ];

    systemd.tmpfiles.rules = [
      "d ${b.home}/.blaze 0700 ${toString b.uid} ${b.group} -"
      "d ${toolchainPath} 0700 ${toString b.uid} ${b.group} -"
      "d ${clangShelfDir} 0700 ${toString b.uid} ${b.group} -"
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
      wantedBy = [ "multi-user.target" "system-manager.target" ];
      unitConfig.RequiresMountsFor = storePath;
      serviceConfig = {
        Type = "oneshot";
        RemainAfterExit = true;
        User = toString b.uid;
        Group = b.group;
        NoNewPrivileges = true;
        Environment = "HOME=${b.home}";
        # Shelf files are named by content hash, so copying only missing names is idempotent across boots;
        # the pinned clang shelf is linked directly from the Nix store (clang_shelf.rs follows symlinks).
        ExecStartPre = [
          "${pkgs.coreutils}/bin/cp -r --update=none --no-preserve=mode ${blazePkg}/share/blaze/toolchain/. ${lib.escapeShellArg "${toolchainPath}/"}"
          "${pkgs.coreutils}/bin/ln -sfn ${blazePkg}/share/blaze/clang/${clangSha256} ${lib.escapeShellArg "${clangShelfDir}/${clangSha256}"}"
        ];
        ExecStart = "${blazePkg}/bin/blaze warm-toolchain --offline";
      };
    };
  };
}
