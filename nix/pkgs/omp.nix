{ callPackage, bun }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedNpmPackage {
  name = "omp";
  inherit bun;
}
