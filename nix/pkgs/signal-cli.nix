{ callPackage, stdenv, zlib }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "signal-cli";
  autoPatchelf = true; extraBuildInputs = [ zlib stdenv.cc.cc.lib ]; wrapTrustEnv = true;
}
