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

  # Blaze's Linux C compiler probe opens bin/clang-23 with openat2(RESOLVE_BENEATH) under HOME,
  # which rejects symlinks pointing outside HOME into /nix/store (EXDEV). Stage a real directory
  # copy preserving execute bits and internal relative links, then publish via atomic rename.
  stageClangShelf = pkgs.writeShellScript "infinitary-blaze-stage-clang" ''
    set -eu
    dest=${lib.escapeShellArg "${clangShelfDir}/${clangSha256}"}
    if [ -d "$dest" ] && [ ! -L "$dest" ] && [ -x "$dest/bin/clang-23" ]; then
      exit 0
    fi
    if [ -L "$dest" ]; then
      ${pkgs.coreutils}/bin/rm -f "$dest"
    fi
    stage="$(${pkgs.coreutils}/bin/mktemp -d ${lib.escapeShellArg "${clangShelfDir}/.stage-${clangSha256}.XXXXXX"})"
    trap '${pkgs.coreutils}/bin/rm -rf "$stage"' EXIT
    ${pkgs.coreutils}/bin/cp -a ${lib.escapeShellArg "${blazePkg}/share/blaze/clang/${clangSha256}/."} "$stage/"
    ${pkgs.coreutils}/bin/chmod -R u+w "$stage"
    ${pkgs.coreutils}/bin/mv -T "$stage" "$dest"
    trap - EXIT
  '';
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
        # the clang shelf is copied into place via atomic rename so RESOLVE_BENEATH probes stay under HOME.
        ExecStartPre = [
          "${pkgs.coreutils}/bin/cp -r --update=none --no-preserve=mode ${blazePkg}/share/blaze/toolchain/. ${lib.escapeShellArg "${toolchainPath}/"}"
          "${stageClangShelf}"
        ];
        ExecStart = "${blazePkg}/bin/blaze warm-toolchain --offline";
      };
    };
  };
}
