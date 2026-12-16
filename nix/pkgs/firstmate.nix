# Pinned Firstmate checkout (https://github.com/kunchenguid/firstmate) by commit SHA
# and archive hash in nix/pkgs/pins.json, with Crewship's carried patch layer
# (blueprint/patches/firstmate/*.patch) applied via scripts/firstmate-patch-layer.sh.
{ lib, stdenvNoCC, fetchurl, gnutar, git, bash, callPackage }:
let
  pin = (callPackage ./lib/mk-pinned.nix { }).pins.firstmate;
  patchesDir = ../../blueprint/patches/firstmate;
  patchLayer = ../../scripts/firstmate-patch-layer.sh;
in
stdenvNoCC.mkDerivation {
  pname = "firstmate";
  version = pin.version;
  src = fetchurl {
    url = pin.url;
    sha256 = pin.sha256;
  };
  nativeBuildInputs = [ gnutar git bash ];
  unpackPhase = ''
    mkdir -p source
    tar -xzf "$src" -C source --strip-components=1
  '';
  buildPhase = ''
    cd source
    git init -q -b main
    git config user.name "Crewship Nix"
    git config user.email "crewship@localhost"
    git add -A
    git commit -q -m "firstmate ${pin.rev}"
    bash ${patchLayer} apply "$PWD" HEAD ${patchesDir}
    rm -rf .git
  '';
  installPhase = ''
    mkdir -p $out/share/crewship/firstmate
    cp -a . $out/share/crewship/firstmate/
    printf '%s\n' "${pin.rev}" > $out/share/crewship/firstmate/.crewship-sha
  '';
  meta.description = "Pinned Firstmate source with Crewship patch layer (${pin.rev})";
}
