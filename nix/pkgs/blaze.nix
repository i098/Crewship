# Blaze 0.20261202.1 built from source with its pinned nightly-2026-10-27 stage-0 Rust toolchain
# and offline-cut v2 toolchain shelf, until upstream ships a complete x86-64 Linux release
# (indexable-inc/blaze#3407, #3588).
{
  lib,
  stdenv,
  fetchurl,
  rustPlatform,
  autoPatchelfHook,
  pkg-config,
  openssl,
  zlib,
}:
let
  version = "0.20261202.1";
  rev = "54a43775fc1b31a513d03dd2ff09cf808e7f32e9";
  toolchainDate = "2026-10-27";

  # Pinned nightly-2026-10-27 stage-0 toolchain hashes from upstream pins/rust.txt.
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

  rustNightly = stdenv.mkDerivation {
    pname = "blaze-stage0-rust-nightly";
    version = toolchainDate;
    dontUnpack = true;
    nativeBuildInputs = [ autoPatchelfHook ];
    buildInputs = [ stdenv.cc.cc.lib zlib openssl ];
    installPhase = ''
      mkdir -p "$TMPDIR/stage" "$out"
      tar -xJf "${rustcTarball}" -C "$TMPDIR/stage"
      tar -xJf "${cargoTarball}" -C "$TMPDIR/stage"
      tar -xJf "${rustStdTarball}" -C "$TMPDIR/stage"
      patchShebangs "$TMPDIR/stage"
      "$TMPDIR/stage"/rustc-nightly-x86_64-unknown-linux-gnu/install.sh --prefix="$out" --disable-ldconfig
      "$TMPDIR/stage"/cargo-nightly-x86_64-unknown-linux-gnu/install.sh --prefix="$out" --disable-ldconfig
      "$TMPDIR/stage"/rust-std-nightly-x86_64-unknown-linux-gnu/install.sh --prefix="$out" --disable-ldconfig
    '';
  };

  libcCrate = fetchurl {
    url = "https://static.crates.io/crates/libc/libc-0.2.191.crate";
    hash = "sha256-Zc2HyabWBTZYCzFq2YVyYQRzClFRyZhF8kkEKO+RJAo=";
  };

  cargoDeps = rustPlatform.importCargoLock {
    lockFile = ../data/blaze-Cargo.lock;
  };
in
stdenv.mkDerivation {
  pname = "blaze";
  inherit version;

  src = fetchurl {
    url = "https://github.com/indexable-inc/blaze/archive/${rev}.tar.gz";
    hash = "sha256-4sbxyyjFr6Z4pqyMzcYBMpxAlTmIlFZBm9Iic7kElcI=";
  };

  nativeBuildInputs = [
    rustNightly
    pkg-config
  ];

  buildInputs = [
    openssl
  ];

  configurePhase = ''
    runHook preConfigure
    export HOME="$TMPDIR/home"
    export CARGO_HOME="$TMPDIR/cargo-home"
    mkdir -p "$HOME" "$CARGO_HOME"
    cat > "$CARGO_HOME/config.toml" <<EOF
    [source.crates-io]
    replace-with = "vendored-sources"

    [source.vendored-sources]
    directory = "${cargoDeps}"
    EOF
    printf '%s\n' "${version}" > crates/blaze-cli/RELEASE
    runHook postConfigure
  '';

  buildPhase = ''
    runHook preBuild
    export BLAZE_RELEASE="${version}"
    export RUSTFLAGS="--cfg blaze_stage0_rustc"
    cargo build --locked --offline --release \
      -p blaze-cli --bin blaze --bin blaze-fact-shim \
      -p blaze-launcher --bin blaze-launcher \
      -p scripts --bin toolchain_cut
    runHook postBuild
  '';

  installPhase = ''
    runHook preInstall
    mkdir -p "$out/bin" "$out/share/blaze/toolchain" "$TMPDIR/crate-cache"
    cp "${libcCrate}" "$TMPDIR/crate-cache/libc-0.2.191.crate"

    install -m 0755 target/release/blaze "$out/bin/blaze"
    install -m 0755 target/release/blaze-launcher "$out/bin/blaze-launcher"
    install -m 0755 target/release/blaze-fact-shim "$out/bin/blaze-fact-shim"

    pinned="$(tr -d '[:space:]' < crates/blaze-toolchain/PINNED)"
    ./target/release/toolchain_cut "{\"tree\": \".\", \"targets\": [\"aarch64-apple-darwin\", \"aarch64-unknown-linux-gnu\", \"x86_64-unknown-linux-gnu\", \"wasm64-blaze-wasip1\"], \"registry\": \"$TMPDIR/crate-cache\", \"sources\": \"\", \"shelf\": \"$out/share/blaze/toolchain\", \"write_pin\": false, \"check\": false, \"macro_side\": true, \"fetch\": false}"
    test -f "$out/share/blaze/toolchain/$pinned"
    runHook postInstall
  '';

  meta = {
    description = "Blaze incremental Rust compiler, builder, runner, and tester";
    homepage = "https://github.com/indexable-inc/blaze";
    platforms = [ "x86_64-linux" ];
    mainProgram = "blaze";
  };
}
