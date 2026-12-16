# Pinned sgrep semantic search CLI (https://github.com/context-dot-dev/sgrep),
# built from its pinned commit archive with rustPlatform against Cargo.lock.
{ lib, rustPlatform, fetchurl, linkFarm, pkg-config, zstd, callPackage }:
let
  pin = (callPackage ./lib/mk-pinned.nix { }).pins.sgrep;
  # tree-sitter-language-pack 1.21.0 fetches parser-sources-1.21.0.tar.zst and its .sha256 sidecar
  # during cargo build unless TSLP_SOURCE_BUNDLE_URL points to a local file:// bundle.
  tslpVersion = "1.21.0";
  tslpArchive = fetchurl {
    url = "https://github.com/xberg-io/tree-sitter-language-pack/releases/download/v${tslpVersion}/parser-sources-${tslpVersion}.tar.zst";
    sha256 = "dd34a501dd698c41447d41948f0c3c1132089ecffe0eb60dd5974853b4cfd0bf";
  };
  tslpSha = fetchurl {
    url = "https://github.com/xberg-io/tree-sitter-language-pack/releases/download/v${tslpVersion}/parser-sources-${tslpVersion}.tar.zst.sha256";
    sha256 = "41392a89897fc67fe4089d85a35293bbbfd21f4e177ebd6f31a755854d1c6c44";
  };
  tslpBundle = linkFarm "tslp-parser-sources-${tslpVersion}" [
    { name = "parser-sources-${tslpVersion}.tar.zst"; path = tslpArchive; }
    { name = "parser-sources-${tslpVersion}.tar.zst.sha256"; path = tslpSha; }
  ];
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
  TSLP_SOURCE_BUNDLE_URL = "file://${tslpBundle}/parser-sources-${tslpVersion}.tar.zst";
  doCheck = false;
  meta = {
    description = "Pinned sgrep local semantic search CLI (${pin.version})";
    mainProgram = "sgrep";
  };
}
