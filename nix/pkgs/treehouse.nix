{ callPackage }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "treehouse";
  wrapTrustEnv = true;
}
