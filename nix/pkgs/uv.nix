{ callPackage, stdenv }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "uv";
  autoPatchelf = true; extraBuildInputs = [ stdenv.cc.cc.lib ]; wrapTrustEnv = true; mainProgram = "uv";
}
