{ callPackage, bun }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedNpmPackage {
  name = "omp";
  runtime = "bun";
  inherit bun;
  # The iMessage bridge and desk import omp's own @oh-my-pi packages by resolving them from the
  # folder of the real omp program (apps/imessage/front.ts, dispatch-policy.ts, bridge.ts, selfheal.ts).
  # bin/omp is a wrapper beside lib/, so without this link that lookup finds no node_modules and
  # Bun either fails or downloads the newest packages from npm instead of these pinned ones.
  postInstall = ''ln -s lib/node_modules "$out/node_modules"'';
}
