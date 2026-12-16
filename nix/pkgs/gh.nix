{ callPackage }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "gh";
  wrapTrustEnv = true;
}
