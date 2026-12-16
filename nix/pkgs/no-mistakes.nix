{ callPackage }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "no-mistakes";
  wrapTrustEnv = true;
}
