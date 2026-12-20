{ callPackage }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "optmem";
  mainProgram = "memo";
  description = "Pinned OptMem memory tool";
}
