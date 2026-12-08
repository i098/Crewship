{ lib, stdenvNoCC, makeWrapper, git, coreutils, gnused, gnugrep }:
stdenvNoCC.mkDerivation {
  pname = "ponytail-review";
  version = "1";
  src = ../../blueprint/maintenance/ponytail-review;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper ];
  # omp stays a host tool: the script needs it on PATH.
  installPhase = ''
    install -D $src $out/libexec/ponytail-review
    patchShebangs $out/libexec/ponytail-review
    makeWrapper $out/libexec/ponytail-review $out/bin/ponytail-review \
      --prefix PATH : ${lib.makeBinPath [ git coreutils gnused gnugrep ]}
  '';
  meta.mainProgram = "ponytail-review";
}
