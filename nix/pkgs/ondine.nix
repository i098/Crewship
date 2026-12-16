{ callPackage, node }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedNpmPackage {
  name = "ondine";
  inherit node;
}
