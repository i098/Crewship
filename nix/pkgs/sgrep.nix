# Pinned sgrep semantic search CLI (https://github.com/context-dot-dev/sgrep),
# built from its pinned commit archive with rustPlatform against Cargo.lock.
{ lib, rustPlatform, fetchurl, linkFarm, pkg-config, zstd, callPackage }:
let
  pin = (callPackage ./lib/mk-pinned.nix { }).pins.sgrep;
  # tree-sitter-language-pack fetches its parser bundle and .sha256 sidecar during cargo build
  # unless TSLP_SOURCE_BUNDLE_URL points to a local file:// bundle pinned in pins.json.
  tslp = pin.tslp_bundle;
  tslpArchive = fetchurl {
    url = tslp.url;
    sha256 = tslp.sha256;
  };
  tslpSha = fetchurl {
    url = tslp.sha256_url;
    sha256 = tslp.sha256_file_sha256;
  };
  tslpBundle = linkFarm "tslp-parser-sources-${tslp.version}" [
    { name = "parser-sources-${tslp.version}.tar.zst"; path = tslpArchive; }
    { name = "parser-sources-${tslp.version}.tar.zst.sha256"; path = tslpSha; }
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
  TSLP_SOURCE_BUNDLE_URL = "file://${tslpBundle}/parser-sources-${tslp.version}.tar.zst";
  doCheck = false;
  meta = {
    description = "Pinned sgrep local semantic search CLI (${pin.version})";
    mainProgram = "sgrep";
  };
}
