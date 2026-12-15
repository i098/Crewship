{ callPackage, node }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedNpmPackage {
  name = "tasks-axi";
  inherit node;
}
