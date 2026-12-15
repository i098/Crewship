# Pinned Koncreet host-hardening tool with Crewship's ubuntu-26.04 patch applied atomically.
{ lib, stdenvNoCC, fetchurl, gnutar, patch, callPackage }:
let
  pin = (callPackage ./lib/mk-pinned.nix { }).pins.koncreet;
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
    if patch --dry-run --batch -d $out/lib/koncreet -p1 < ${ubuntuPatch} >/dev/null 2>&1; then
      patch --batch -d $out/lib/koncreet -p1 < ${ubuntuPatch}
      printf 'applied\n' > $out/lib/koncreet/patch-outcome
    elif patch --dry-run --reverse --batch -d $out/lib/koncreet -p1 < ${ubuntuPatch} >/dev/null 2>&1; then
      printf 'already-upstream\n' > $out/lib/koncreet/patch-outcome
    else
      printf 'skipped-inapplicable\n' > $out/lib/koncreet/patch-outcome
    fi
    chmod 0755 $out/lib/koncreet/koncreet
    ln -s $out/lib/koncreet/koncreet $out/bin/koncreet
  '';
  meta = {
    description = "Pinned Koncreet host-hardening script";
    mainProgram = "koncreet";
  };
}
