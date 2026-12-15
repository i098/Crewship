# Pinned spectrum-ts and tz-lookup dependencies for the iMessage bridge
# (blueprint/ansible/tasks/imessage.yml).
{ lib, stdenvNoCC, fetchurl, gnutar }:
let
  pins = (builtins.fromJSON (builtins.readFile ./pins.json)).tools;
  spectrum = fetchurl {
    url = pins."spectrum-ts".url;
    sha256 = pins."spectrum-ts".sha256;
  };
  tzLookup = fetchurl {
    url = pins."tz-lookup".url;
    sha256 = pins."tz-lookup".sha256;
  };
in
stdenvNoCC.mkDerivation {
  pname = "imessage-deps";
  version = "${pins."spectrum-ts".version}+tz-${pins."tz-lookup".version}";
  dontUnpack = true;
  nativeBuildInputs = [ gnutar ];
  installPhase = ''
    mkdir -p $out/lib/node_modules/spectrum-ts $out/lib/node_modules/tz-lookup
    tar -xzf ${spectrum} -C $out/lib/node_modules/spectrum-ts --strip-components=1
    tar -xzf ${tzLookup} -C $out/lib/node_modules/tz-lookup --strip-components=1
  '';
  meta.description = "Pinned spectrum-ts and tz-lookup packages for apps/imessage";
}
