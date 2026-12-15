{ callPackage, node }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedNpmPackage {
  name = "gh-axi";
  inherit node;
}
