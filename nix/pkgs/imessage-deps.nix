# Pinned spectrum-ts and tz-lookup dependency tree for the iMessage bridge
# (blueprint/ansible/tasks/imessage.yml), unpacked from nix/pkgs/locks/npm/imessage-deps.json.
{ lib, stdenvNoCC, fetchurl, gnutar, callPackage }:
let
  pins = (callPackage ./lib/mk-pinned.nix { }).pins;
  lock = builtins.fromJSON (builtins.readFile ./locks/npm/imessage-deps.json);
  unpackAll = lib.concatMapStringsSep "\n" (p:
    let
      tb = fetchurl {
        url = p.url;
        hash = p.hash;
      };
    in ''
      mkdir -p "$out/lib/${p.path}"
      tar -xzf "${tb}" -C "$out/lib/${p.path}" --strip-components=1
    ''
  ) lock.packages;
in
stdenvNoCC.mkDerivation {
  pname = "imessage-deps";
  version = "${pins."spectrum-ts".version}+tz-${pins."tz-lookup".version}";
  dontUnpack = true;
  nativeBuildInputs = [ gnutar ];
  installPhase = ''
    mkdir -p "$out/lib"
    ${unpackAll}
  '';
  meta.description = "Pinned spectrum-ts and tz-lookup dependency tree for apps/imessage";
}
