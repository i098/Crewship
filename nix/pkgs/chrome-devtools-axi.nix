{ callPackage, node }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedNpmPackage {
  name = "chrome-devtools-axi";
  inherit node;
}
