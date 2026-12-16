{ callPackage, stdenv }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "blaze";
  autoPatchelf = true; extraBuildInputs = [ stdenv.cc.cc.lib ]; mainProgram = "blaze-bin";
}
