{ fetchurl, stdenvNoCC, gnutar }:
let
  src = fetchurl {
    url = "https://github.com/VictorTaelin/OptMem/archive/1fb164cf39028047781f72ac3bb1e5a691c1dcb0.tar.gz";
    sha256 = "7b4aa566c3e6811dfc870cf7b3be5902b5c6d8a3e9793232cab33cade5291eda";
  };
in
stdenvNoCC.mkDerivation {
  pname = "optmem";
  version = "1fb164cf";
  inherit src;
  dontUnpack = true;
  nativeBuildInputs = [ gnutar ];
  installPhase = ''
    mkdir -p "$out/bin"
    tar -xzf "$src" -C "$TMPDIR"
    install -Dm755 "$TMPDIR"/OptMem-*/memo "$out/bin/memo"
  '';
}
