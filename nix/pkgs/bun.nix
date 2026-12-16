{ callPackage, stdenv }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "bun";
  autoPatchelf = true; extraBuildInputs = [ stdenv.cc.cc.lib ]; wrapTrustEnv = true;
}
