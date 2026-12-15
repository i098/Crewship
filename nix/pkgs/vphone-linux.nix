# Pinned vphone-linux release source (https://github.com/YahiaAngelo/vphone-linux).
{ lib, stdenvNoCC, fetchurl, gnutar, callPackage }:
let
  pin = (callPackage ./lib/mk-pinned.nix { }).pins."vphone-linux";
in
stdenvNoCC.mkDerivation {
  pname = "vphone-linux";
  version = pin.version;
  src = fetchurl {
    url = pin.url;
    sha256 = pin.sha256;
  };
  nativeBuildInputs = [ gnutar ];
  unpackPhase = ''
    mkdir -p source
    tar -xzf "$src" -C source --strip-components=1
  '';
  installPhase = ''
    mkdir -p $out/share/crewship/vphone-linux
    cp -a source/. $out/share/crewship/vphone-linux/
  '';
  meta.description = "Pinned vphone-linux release source (${pin.version})";
}
