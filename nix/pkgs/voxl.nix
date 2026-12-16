# Pinned voxl browser-tier server crate (https://github.com/tembo/voxl), built
# from source with rustPlatform against its locked Cargo.lock.
{ lib, rustPlatform, fetchurl, gnutar, pkg-config, clang, libclang, x264, libyuv, libopus, libpulseaudio, libxcb, esbuild, callPackage }:
let
  pin = (callPackage ./lib/mk-pinned.nix { }).pins.voxl;
in
rustPlatform.buildRustPackage {
  pname = "voxl";
  version = pin.version;
  src = fetchurl {
    url = pin.url;
    sha256 = pin.sha256;
  };
  # .crate archives are gzipped tarballs; unpackCmd keeps cargoSetupPostUnpackHook running.
  unpackCmd = ''tar -xzf "$curSrc"'';
  cargoLock.lockFile = ./locks/voxl.Cargo.lock;
  nativeBuildInputs = [ gnutar pkg-config clang esbuild ];
  buildInputs = [ x264 libyuv libopus libpulseaudio libxcb ];
  LIBCLANG_PATH = "${libclang.lib}/lib";
  doCheck = false;
  meta = {
    description = "Pinned voxl browser-tier streaming server (${pin.version})";
    mainProgram = "voxl";
  };
}
