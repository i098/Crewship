{ lib, stdenvNoCC, makeWrapper, git, openssh, jq, coreutils, gnused, gnugrep, findutils }:
stdenvNoCC.mkDerivation {
  pname = "crewship-pull";
  version = "1";
  src = ../../blueprint/maintenance/crewship-pull;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper ];
  # nix, systemctl, runuser, getent, docker and rex-crew stay host tools: the unit's PATH has them.
  installPhase = ''
    install -D $src $out/libexec/crewship-pull
    install -D ${../../blueprint/maintenance/crewship-restore-pre-nix-paths} $out/libexec/crewship-restore-pre-nix-paths
    patchShebangs $out/libexec/crewship-pull $out/libexec/crewship-restore-pre-nix-paths
    makeWrapper $out/libexec/crewship-pull $out/bin/crewship-pull \
      --prefix PATH : ${lib.makeBinPath [ git openssh jq coreutils gnused gnugrep findutils ]}
  '';
  meta.mainProgram = "crewship-pull";
}
