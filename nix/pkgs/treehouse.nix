{ callPackage }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "treehouse";
  autoPatchelf = true;
  wrapTrustEnv = true;
}
