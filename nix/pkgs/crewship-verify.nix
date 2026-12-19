{ lib, stdenvNoCC, makeWrapper, python3, coreutils, gnugrep, gnused, iproute2 }:
let
  updateRights = ../../blueprint/maintenance/update-rights/check.sh;
in
stdenvNoCC.mkDerivation {
  pname = "crewship-verify";
  version = "1";
  src = ../../blueprint/maintenance/crewship-verify;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper ];
  # systemctl, ufw, nft and sysctl stay host tools: the unit's PATH has them.
  installPhase = ''
    install -D $src $out/libexec/crewship-verify
    install -D -m 0755 ${updateRights} $out/libexec/update-rights/check.sh
    patchShebangs $out/libexec/crewship-verify
    makeWrapper $out/libexec/crewship-verify $out/bin/crewship-verify \
      --prefix PATH : ${lib.makeBinPath [ python3 coreutils gnugrep gnused iproute2 ]}
  '';
  meta.mainProgram = "crewship-verify";
}
