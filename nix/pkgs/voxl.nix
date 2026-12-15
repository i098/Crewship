# Pinned voxl browser-tier server crate (https://github.com/tembo/voxl), built
# from source with rustPlatform against its locked Cargo.lock.
{ lib, rustPlatform, fetchurl, pkg-config, clang, libclang, x264, libyuv, libopus, libpulseaudio, xorg, esbuild }:
let
  pin = (builtins.fromJSON (builtins.readFile ./pins.json)).tools.voxl;
in
rustPlatform.buildRustPackage {
  pname = "voxl";
  version = pin.version;
  src = fetchurl {
    url = pin.url;
    sha256 = pin.sha256;
  };
  cargoLock.lockFile = ./locks/voxl.Cargo.lock;
  nativeBuildInputs = [ pkg-config clang esbuild ];
  buildInputs = [ x264 libyuv libopus libpulseaudio xorg.libxcb ];
  LIBCLANG_PATH = "${libclang.lib}/lib";
  doCheck = false;
  meta = {
    description = "Pinned voxl browser-tier streaming server (${pin.version})";
    mainProgram = "voxl";
  };
}
