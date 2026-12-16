# Builds the local pinned package set from nix/pkgs/*.nix for Nix modules.
pkgs:
pkgs.lib.fix (self:
  let
    callPkg = pkgs.lib.callPackageWith (pkgs // self // { callPackage = callPkg; });
  in
  pkgs.lib.mapAttrs' (f: _: {
    name = pkgs.lib.removeSuffix ".nix" f;
    value = callPkg (../. + "/${f}") { };
  }) (pkgs.lib.filterAttrs (f: t: t == "regular" && pkgs.lib.hasSuffix ".nix" f)
    (builtins.readDir ../.))
)
