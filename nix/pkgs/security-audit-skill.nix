# Pinned security-audit agent skill (https://github.com/cloudflare/security-audit-skill) by commit SHA and archive hash.
{ stdenvNoCC, fetchurl, gnutar, callPackage }:
let
  pin = (callPackage ./lib/mk-pinned.nix { }).pins."security-audit";
in
stdenvNoCC.mkDerivation {
  pname = "security-audit-skill";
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
    test -f source/skills/security-audit/SKILL.md
    mkdir -p $out/share/crewship/skills/security-audit
    cp -a source/skills/security-audit/. $out/share/crewship/skills/security-audit/
    printf 'https://github.com/%s.git@%s\n' "${pin.repo}" "${pin.rev}" > $out/share/crewship/skills/security-audit/.crewship-source
  '';
  meta.description = "Pinned security-audit agent skill (${pin.rev})";
}
