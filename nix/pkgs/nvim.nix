# Pinned Neovim release keeping its complete runtime tree.
{ lib, stdenvNoCC, fetchurl, gnutar, autoPatchelfHook, stdenv }:
let
  pin = (builtins.fromJSON (builtins.readFile ./pins.json)).tools.nvim;
in
stdenvNoCC.mkDerivation {
  pname = "nvim";
  version = pin.version;
  src = fetchurl {
    url = pin.url;
    sha256 = pin.sha256;
  };
  nativeBuildInputs = [ gnutar autoPatchelfHook ];
  buildInputs = [ stdenv.cc.cc.lib ];
  unpackPhase = ''
    mkdir -p source
    tar -xzf "$src" -C source --strip-components=1
  '';
  installPhase = ''
    mkdir -p $out/share/nvim-tree $out/bin
    cp -a source/. $out/share/nvim-tree/
    ln -s $out/share/nvim-tree/bin/nvim $out/bin/nvim
  '';
  meta = {
    description = "Pinned Neovim release (${pin.version})";
    mainProgram = "nvim";
  };
}
