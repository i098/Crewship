{ lib, stdenvNoCC, makeWrapper, python3, util-linux }:
stdenvNoCC.mkDerivation {
  pname = "infinitary-rust-prune";
  version = "1";
  src = ../../blueprint/maintenance/infinitary-rust-prune;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper ];
  installPhase = ''
    install -D $src $out/libexec/infinitary-rust-prune
    patchShebangs $out/libexec/infinitary-rust-prune
    makeWrapper $out/libexec/infinitary-rust-prune $out/bin/infinitary-rust-prune \
      --prefix PATH : ${lib.makeBinPath [ python3 util-linux ]}
  '';
  meta.mainProgram = "infinitary-rust-prune";
}
