# Pinned vision agent skill (https://github.com/kunchenguid/vision) by commit SHA and archive hash.
{ stdenvNoCC, fetchurl, gnutar, callPackage }:
let
  pin = (callPackage ./lib/mk-pinned.nix { }).pins.vision;
in
stdenvNoCC.mkDerivation {
  pname = "vision-skill";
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
    test -f source/skills/vision/SKILL.md
    mkdir -p $out/share/crewship/skills/vision
    cp -a source/skills/vision/. $out/share/crewship/skills/vision/
    printf 'https://github.com/%s.git@%s\n' "${pin.repo}" "${pin.rev}" > $out/share/crewship/skills/vision/.crewship-source
  '';
  meta.description = "Pinned vision agent skill (${pin.rev})";
}
