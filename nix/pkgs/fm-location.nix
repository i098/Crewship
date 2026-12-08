{ lib, stdenvNoCC, makeWrapper, curl, python3, coreutils }:
stdenvNoCC.mkDerivation {
  pname = "fm-location";
  version = "1";
  src = ../../apps/imessage/fm-location;
  dontUnpack = true;
  nativeBuildInputs = [ makeWrapper ];
  installPhase = ''
    install -D $src $out/libexec/fm-location
    patchShebangs $out/libexec/fm-location
    makeWrapper $out/libexec/fm-location $out/bin/fm-location \
      --prefix PATH : ${lib.makeBinPath [ curl python3 coreutils ]}
  '';
  meta.mainProgram = "fm-location";
}
