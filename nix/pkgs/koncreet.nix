# Pinned Koncreet host-hardening tool with Crewship's ubuntu-26.04 patch applied.
{ lib, stdenvNoCC, fetchurl, gnutar, patch }:
let
  pin = (builtins.fromJSON (builtins.readFile ./pins.json)).tools.koncreet;
  ubuntuPatch = ../../blueprint/patches/koncreet/ubuntu-26.04.patch;
in
stdenvNoCC.mkDerivation {
  pname = "koncreet";
  version = pin.version;
  src = fetchurl {
    url = pin.url;
    sha256 = pin.sha256;
  };
  nativeBuildInputs = [ gnutar patch ];
  unpackPhase = ''
    mkdir -p source
    tar -xzf "$src" -C source
  '';
  installPhase = ''
    mkdir -p $out/lib/koncreet $out/bin
    cp -a source/koncreet/. $out/lib/koncreet/
    if [ -s ${ubuntuPatch} ]; then
      patch -d $out/lib/koncreet -p1 < ${ubuntuPatch} || true
    fi
    chmod 0755 $out/lib/koncreet/koncreet
    ln -s $out/lib/koncreet/koncreet $out/bin/koncreet
  '';
  meta = {
    description = "Pinned Koncreet host-hardening script";
    mainProgram = "koncreet";
  };
}
