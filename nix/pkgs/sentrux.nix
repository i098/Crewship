# Pinned sentrux binary plus its matching release grammars (so sentrux never
# downloads unverified grammars at run time).
{ lib, stdenvNoCC, fetchurl, gnutar, autoPatchelfHook, gtk3, glib, gdk-pixbuf, cairo, pango, atk, openssl, stdenv, callPackage }:
let
  pins = (callPackage ./lib/mk-pinned.nix { }).pins;
  binPin = pins.sentrux;
  gramPin = pins."sentrux-grammars";
  binary = fetchurl {
    url = binPin.url;
    sha256 = binPin.sha256;
  };
  grammars = fetchurl {
    url = gramPin.url;
    sha256 = gramPin.sha256;
  };
in
stdenvNoCC.mkDerivation {
  pname = "sentrux";
  version = binPin.version;
  dontUnpack = true;
  nativeBuildInputs = [ gnutar autoPatchelfHook ];
  buildInputs = [ gtk3 glib gdk-pixbuf cairo pango atk openssl stdenv.cc.cc.lib ];
  installPhase = ''
    install -Dm755 ${binary} $out/bin/sentrux
    mkdir -p $out/share/sentrux/grammars
    tar -xzf ${grammars} -C $out/share/sentrux/grammars
  '';
  meta = {
    description = "Pinned sentrux architecture quality gate and release grammars";
    mainProgram = "sentrux";
  };
}
