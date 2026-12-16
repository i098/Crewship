{ callPackage }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "btop";
  mainProgram = "btop-bin";
}
