{ callPackage, bun }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedNpmPackage {
  name = "tasks-axi";
  inherit bun;
}
