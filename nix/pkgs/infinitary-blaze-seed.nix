{ lib, stdenvNoCC, makeWrapper, python3, util-linux }:
stdenvNoCC.mkDerivation {
  pname = "infinitary-blaze-seed";
  version = "1";
  src = ../../blueprint/maintenance/infinitary-blaze-seed;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper ];
  installPhase = ''
    install -D $src $out/libexec/infinitary-blaze-seed
    patchShebangs $out/libexec/infinitary-blaze-seed
    makeWrapper $out/libexec/infinitary-blaze-seed $out/bin/infinitary-blaze-seed \
      --prefix PATH : ${lib.makeBinPath [ python3 util-linux ]}
  '';
  meta.mainProgram = "infinitary-blaze-seed";
}
