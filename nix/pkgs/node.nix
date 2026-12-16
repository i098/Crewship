# Pinned Node.js release wrapped with the emSign-free CA bundle and OpenSSL CA flags.
{ lib, stdenvNoCC, fetchurl, gnutar, xz, autoPatchelfHook, makeWrapper, stdenv, ca-bundle, callPackage }:
let
  pin = (callPackage ./lib/mk-pinned.nix { }).pins.node;
in
stdenvNoCC.mkDerivation {
  pname = "node";
  version = pin.version;
  src = fetchurl {
    url = pin.url;
    sha256 = pin.sha256;
  };
  nativeBuildInputs = [ gnutar xz autoPatchelfHook makeWrapper ];
  buildInputs = [ stdenv.cc.cc.lib ];
  unpackPhase = ''
    mkdir -p source
    tar -xJf "$src" -C source --strip-components=1
  '';
  installPhase = ''
    mkdir -p $out/share/node $out/bin
    cp -a source/. $out/share/node/
    for cmd in node npm npx; do
      makeWrapper "$out/share/node/bin/$cmd" "$out/bin/$cmd" \
        --set SSL_CERT_FILE "${ca-bundle}/etc/ssl/certs/ca-bundle.crt" \
        --suffix NODE_OPTIONS " " "--no-use-system-ca --no-use-bundled-ca --use-openssl-ca"
    done
  '';
  meta = {
    description = "Pinned Node.js release (${pin.version}) with emSign-free CA trust";
    mainProgram = "node";
  };
}
