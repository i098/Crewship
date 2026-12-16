# Packaged omp-as-pi wrapper and no-mistakes pi adapter check
# (blueprint/config/omp-as-pi/, blueprint/ansible/tasks/agents.yml).
{ lib, stdenvNoCC, makeWrapper, curl, coreutils, gnugrep, bash }:
stdenvNoCC.mkDerivation {
  pname = "omp-as-pi";
  version = "1";
  src = lib.fileset.toSource {
    root = ../../blueprint/config/omp-as-pi;
    fileset = ../../blueprint/config/omp-as-pi;
  };
  nativeBuildInputs = [ makeWrapper ];
  installPhase = ''
    mkdir -p $out/libexec/omp-as-pi $out/bin
    cp -a . $out/libexec/omp-as-pi/
    chmod 0755 $out/libexec/omp-as-pi/omp-as-pi $out/libexec/omp-as-pi/check-adapter.sh
    patchShebangs $out/libexec/omp-as-pi
    makeWrapper $out/libexec/omp-as-pi/omp-as-pi $out/bin/omp-as-pi \
      --prefix PATH : ${lib.makeBinPath [ bash coreutils gnugrep ]}
    makeWrapper $out/libexec/omp-as-pi/check-adapter.sh $out/bin/omp-as-pi-check-adapter \
      --prefix PATH : ${lib.makeBinPath [ bash curl coreutils gnugrep ]}
  '';
  meta = {
    description = "omp-as-pi wrapper and no-mistakes pi adapter check";
    mainProgram = "omp-as-pi";
  };
}
