{ callPackage, stdenv }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "rustup-init";
  autoPatchelf = true; extraBuildInputs = [ stdenv.cc.cc.lib ]; wrapTrustEnv = true;
}
