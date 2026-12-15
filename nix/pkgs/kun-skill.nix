# Pinned kun agent skill (https://github.com/kunchenguid/kun) by commit SHA and archive hash.
{ lib, stdenvNoCC, fetchurl, gnutar }:
let
  pin = (builtins.fromJSON (builtins.readFile ./pins.json)).tools.kun;
in
stdenvNoCC.mkDerivation {
  pname = "kun-skill";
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
    mkdir -p $out/share/crewship/skills/kun
    cp -a source/. $out/share/crewship/skills/kun/
    printf '%s\n' "${pin.rev}" > $out/share/crewship/skills/kun/.crewship-sha
  '';
  meta.description = "Pinned kun agent skill (${pin.rev})";
}
