# Packaged omp-as-pi wrapper and no-mistakes pi adapter check
# (blueprint/config/omp-as-pi/, blueprint/ansible/tasks/agents.yml).
{ lib, stdenvNoCC, makeWrapper, curl, coreutils, gnugrep, bash, omp }:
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
    # No Nix PATH holds omp (Ansible put it in /usr/local/bin), and verify and the no-mistakes daemon run this
    # script directly, not the wrapper below, so the pinned omp goes into the script itself.
    substituteInPlace $out/libexec/omp-as-pi/omp-as-pi \
      --replace-fail '"''${OMP_AS_PI_OMP:-omp}"' '"''${OMP_AS_PI_OMP:-${omp}/bin/omp}"'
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
