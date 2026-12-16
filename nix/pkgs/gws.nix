{ callPackage }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "gws";
  wrapTrustEnv = true;
}
