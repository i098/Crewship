# Pinned sgrep semantic search CLI (https://github.com/context-dot-dev/sgrep),
# built from its pinned commit archive with rustPlatform against Cargo.lock.
{ lib, rustPlatform, fetchurl, pkg-config, zstd, callPackage }:
let
  pin = (callPackage ./lib/mk-pinned.nix { }).pins.sgrep;
in
rustPlatform.buildRustPackage {
  pname = "sgrep";
  version = pin.version;
  src = fetchurl {
    url = pin.url;
    sha256 = pin.sha256;
  };
  cargoLock.lockFile = ./locks/sgrep.Cargo.lock;
  nativeBuildInputs = [ pkg-config ];
  buildInputs = [ zstd ];
  doCheck = false;
  meta = {
    description = "Pinned sgrep local semantic search CLI (${pin.version})";
    mainProgram = "sgrep";
  };
}
