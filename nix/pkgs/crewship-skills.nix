# Packaged Crewship public skills, omp rules, global agent instructions, and
# compact-adviser extension source (blueprint/ansible/tasks/agents.yml).
{ lib, stdenvNoCC }:
stdenvNoCC.mkDerivation {
  pname = "crewship-skills";
  version = "1";
  src = lib.fileset.toSource {
    root = ../../blueprint;
    fileset = lib.fileset.unions [
      ../../blueprint/skills/public
      ../../blueprint/rules/public
      ../../blueprint/config/AGENTS.md
      ../../blueprint/config/api-anything-skill.md
      ../../blueprint/config/omp-compact-adviser.ts
    ];
  };
  installPhase = ''
    mkdir -p $out/share/crewship
    cp -r skills rules config $out/share/crewship/
  '';
  meta.description = "Crewship public agent skills, omp rules, and global instructions";
}
