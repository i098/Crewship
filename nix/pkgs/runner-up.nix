{ callPackage }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "runner-up";
  wrapTrustEnv = true;
}
