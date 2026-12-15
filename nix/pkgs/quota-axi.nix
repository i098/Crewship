{ callPackage, bun }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedNpmPackage {
  name = "quota-axi";
  inherit bun;
}
