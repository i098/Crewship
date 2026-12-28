{ lib, stdenvNoCC, makeWrapper, git, python3 }:
stdenvNoCC.mkDerivation {
  pname = "ponytail-review";
  version = "2";
  src = ../../blueprint/maintenance/ponytail-review;
  dontUnpack = true;
  buildInputs = [ python3 ];
  nativeBuildInputs = [ makeWrapper ];
  installPhase = ''
    install -D $src $out/libexec/ponytail-review
    patchShebangs $out/libexec/ponytail-review
    makeWrapper $out/libexec/ponytail-review $out/bin/ponytail-review \
      --prefix PATH : ${lib.makeBinPath [ git ]}
  '';
  meta.mainProgram = "ponytail-review";
}
