# Prebuilt Blaze 0.20261105.4 (x86-64 Linux) packaged with its pinned nightly-2026-10-27 Rust
# toolchain (including rust-src and wasm32-wasip1) for offline execution on worker hosts until
# upstream ships a newer complete x86-64 Linux release (indexable-inc/blaze#3407, #3588).
{
  lib,
  stdenv,
  fetchurl,
  autoPatchelfHook,
  zlib,
}:
let
  version = "0.20261105.4";
  toolchainDate = "2026-10-27";
  toolchainName = "nightly-${toolchainDate}-x86_64-unknown-linux-gnu";

  blazeTarball = fetchurl {
    url = "https://github.com/indexable-inc/blaze/releases/download/v${version}/blaze-v${version}-x86_64-unknown-linux-gnu.tar.gz";
    hash = "sha256-qLjzs2tzl2cdOlvPc55eFAfllB7iNFqvXcKwho1E2OY=";
  };

  # Pinned nightly-2026-10-27 Rust toolchain components required offline by Blaze 0.20261105.4.
  rustcTarball = fetchurl {
    url = "https://static.rust-lang.org/dist/${toolchainDate}/rustc-nightly-x86_64-unknown-linux-gnu.tar.xz";
    hash = "sha256-IzZP8+cg5n0AjTTii8Dh6pjpwrg4N4KCSN0cBH7EkF8=";
  };
  cargoTarball = fetchurl {
    url = "https://static.rust-lang.org/dist/${toolchainDate}/cargo-nightly-x86_64-unknown-linux-gnu.tar.xz";
    hash = "sha256-t0HLWw8dddg7UkEqhWWxP89pr+9uc9ex1X0Vw8LTJ+w=";
  };
  rustStdTarball = fetchurl {
    url = "https://static.rust-lang.org/dist/${toolchainDate}/rust-std-nightly-x86_64-unknown-linux-gnu.tar.xz";
    hash = "sha256-PEMEL/Hx1nsqgZLr80Od4ZZHiehEBEzJODFx56sdcdM=";
  };
  rustStdWasmTarball = fetchurl {
    url = "https://static.rust-lang.org/dist/${toolchainDate}/rust-std-nightly-wasm32-wasip1.tar.xz";
    hash = "sha256-9DKDl3fz1ptoEW07F1CXhWvZCF8m9401+ZDx3jhHvq0=";
  };
  rustSrcTarball = fetchurl {
    url = "https://static.rust-lang.org/dist/${toolchainDate}/rust-src-nightly.tar.xz";
    hash = "sha256-qTcC31WT9F/lSbOOxYnTP1A/qZZsG7/ZM/+Ni0mXcmw=";
  };
in
stdenv.mkDerivation {
  pname = "blaze";
  inherit version;

  dontUnpack = true;
  dontStrip = true;

  nativeBuildInputs = [
    autoPatchelfHook
  ];

  buildInputs = [
    stdenv.cc.cc.lib
    zlib
  ];

  installPhase = ''
    runHook preInstall
    mkdir -p "$TMPDIR/blaze" "$TMPDIR/stage" "$out/bin" "$out/share/blaze/toolchains/${toolchainName}"

    tar -xzf "${blazeTarball}" -C "$TMPDIR/blaze" --strip-components=1
    install -m 0755 "$TMPDIR/blaze/blaze" "$out/bin/blaze"
    install -m 0755 "$TMPDIR/blaze/blaze-engine" "$out/bin/blaze-engine"

    tar -xJf "${rustcTarball}" -C "$TMPDIR/stage"
    tar -xJf "${cargoTarball}" -C "$TMPDIR/stage"
    tar -xJf "${rustStdTarball}" -C "$TMPDIR/stage"
    tar -xJf "${rustStdWasmTarball}" -C "$TMPDIR/stage"
    tar -xJf "${rustSrcTarball}" -C "$TMPDIR/stage"
    patchShebangs "$TMPDIR/stage"

    tc_out="$out/share/blaze/toolchains/${toolchainName}"
    "$TMPDIR/stage"/rustc-nightly-x86_64-unknown-linux-gnu/install.sh --prefix="$tc_out" --disable-ldconfig
    "$TMPDIR/stage"/cargo-nightly-x86_64-unknown-linux-gnu/install.sh --prefix="$tc_out" --disable-ldconfig
    "$TMPDIR/stage"/rust-std-nightly-x86_64-unknown-linux-gnu/install.sh --prefix="$tc_out" --disable-ldconfig
    "$TMPDIR/stage"/rust-std-nightly-wasm32-wasip1/install.sh --prefix="$tc_out" --disable-ldconfig
    "$TMPDIR/stage"/rust-src-nightly/install.sh --prefix="$tc_out" --disable-ldconfig
    runHook postInstall
  '';

  passthru = {
    inherit toolchainName;
  };

  meta = {
    description = "Blaze incremental Rust compiler, builder, runner, and tester";
    homepage = "https://github.com/indexable-inc/blaze";
    platforms = [ "x86_64-linux" ];
    mainProgram = "blaze";
  };
}
