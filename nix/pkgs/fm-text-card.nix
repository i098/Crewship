{ lib, stdenvNoCC, makeWrapper, python3, fm-imessage }:
stdenvNoCC.mkDerivation {
  pname = "fm-text-card";
  version = "1";
  src = ../../blueprint/maintenance/fm-text-card;
  dontUnpack = true;
  buildInputs = [ python3 ];
  nativeBuildInputs = [ makeWrapper ];
  # Headless Chrome is not packaged here: the script reads CHROME or finds one on PATH.
  installPhase = ''
    install -D $src $out/libexec/fm-text-card
    patchShebangs $out/libexec/fm-text-card
    makeWrapper $out/libexec/fm-text-card $out/bin/fm-text-card \
      --prefix PATH : ${lib.makeBinPath [ fm-imessage ]}
  '';
  meta.mainProgram = "fm-text-card";
}
