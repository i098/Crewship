{ callPackage, stdenv }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "obscura";
  autoPatchelf = true; extraBuildInputs = [ stdenv.cc.cc.lib ]; mainProgram = "obscura";
}
