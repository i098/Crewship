{ lib, stdenvNoCC, makeWrapper, curl, bun, coreutils }:
stdenvNoCC.mkDerivation {
  pname = "fm-imessage";
  version = "1";
  # clean.ts must sit beside the script: the script finds it through its own real path.
  src = lib.fileset.toSource {
    root = ../../apps/imessage;
    fileset = lib.fileset.unions [ ../../apps/imessage/fm-imessage ../../apps/imessage/clean.ts ];
  };
  nativeBuildInputs = [ makeWrapper ];
  installPhase = ''
    install -D fm-imessage clean.ts -t $out/libexec
    patchShebangs $out/libexec/fm-imessage
    makeWrapper $out/libexec/fm-imessage $out/bin/fm-imessage \
      --prefix PATH : ${lib.makeBinPath [ curl bun coreutils ]}
  '';
  meta.mainProgram = "fm-imessage";
}
