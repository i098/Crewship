{ stdenvNoCC, python3, fm-text-card }:
stdenvNoCC.mkDerivation {
  pname = "fm-usage-brief";
  version = "1";
  src = ../../blueprint/maintenance/fm-usage-brief;
  dontUnpack = true;
  buildInputs = [ python3 ];
  # omp and Chrome stay host tools. The script loads fm-text-card from its own directory.
  installPhase = ''
    install -D $src $out/bin/fm-usage-brief
    substituteInPlace $out/bin/fm-usage-brief --replace-fail \
      'os.path.join(os.path.dirname(os.path.realpath(__file__)), "fm-text-card")' \
      '"${fm-text-card}/libexec/fm-text-card"'
    patchShebangs $out/bin/fm-usage-brief
  '';
  meta.mainProgram = "fm-usage-brief";
}
