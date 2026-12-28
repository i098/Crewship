{ lib, stdenvNoCC, makeWrapper, git, openssh, jq, coreutils, gnused, gnugrep, findutils, nftables, procps }:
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
    install -D ${../../blueprint/maintenance/crewship-firewall-release} $out/libexec/crewship-firewall-release
    install -D ${../../blueprint/maintenance/crewship-health} $out/libexec/crewship-health
    install -D ${../../blueprint/maintenance/crewship-nixos-switch} $out/libexec/crewship-nixos-switch
    install -D ${../../blueprint/maintenance/crewship-switch-lib.sh} $out/libexec/crewship-switch-lib.sh
    patchShebangs $out/libexec
    makeWrapper $out/libexec/crewship-pull $out/bin/crewship-pull \
      --prefix PATH : ${lib.makeBinPath [ git openssh jq coreutils gnused gnugrep findutils nftables procps ]}
  '';
  meta.mainProgram = "crewship-pull";
}
