{ callPackage, node }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedNpmPackage {
  name = "tla-ts";
  inherit node;
  postInstall = ''
    ln -s tla "$out/bin/tla-ts"
  '';
}
