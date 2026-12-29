{ callPackage, makeWrapper, python3 }:
(callPackage ./lib/mk-pinned.nix { }).mkPinnedBinary {
  name = "fallow";
  extraNativeBuildInputs = [ makeWrapper ];
  postInstall = ''
    mv "$out/bin/fallow" "$out/bin/.fallow-wrapped"
    makeWrapper ${python3}/bin/python3 "$out/bin/fallow" \
      --add-flags "-I ${../../blueprint/maintenance/fallow.py} $out/bin/.fallow-wrapped"
  '';
}
