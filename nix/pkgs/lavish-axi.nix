{ callPackage, bun }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedNpmPackage {
  name = "lavish-axi";
  inherit bun;
}
