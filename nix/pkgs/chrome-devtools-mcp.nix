{ callPackage, bun }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedNpmPackage {
  name = "chrome-devtools-mcp";
  inherit bun;
}
