{ callPackage, stdenv }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "ratchet";
  autoPatchelf = true;
  extraBuildInputs = [ stdenv.cc.cc.lib ];
}
