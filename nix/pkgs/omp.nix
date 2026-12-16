{ callPackage, bun }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedNpmPackage {
  name = "omp";
  runtime = "bun";
  inherit bun;
}
