{ callPackage, stdenv }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "rex";
  autoPatchelf = true; extraBuildInputs = [ stdenv.cc.cc.lib ]; wrapTrustEnv = true;
}
