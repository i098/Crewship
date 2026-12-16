{ callPackage }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "cloudflared";
  wrapTrustEnv = true;
}
