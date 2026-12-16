# Blaze 0.20261202.1 built from source with its pinned nightly-2026-10-27 stage-0 Rust toolchain,
# offline-cut v2 toolchain shelf, and pinned LLVM 23.1.4 x86-64 Linux clang shelf, until upstream
# ships a complete x86-64 Linux release (indexable-inc/blaze#3407, #3588).
{
  lib,
  stdenv,
  fetchurl,
  rustPlatform,
  autoPatchelfHook,
  openssl,
  zlib,
}:
let
  version = "0.20261202.1";
  rev = "54a43775fc1b31a513d03dd2ff09cf808e7f32e9";
  toolchainDate = "2026-10-27";
  clangSha256 = "25d814fda50d5fb0084b42be09605d8b1595d49d5e2e03a3345d7e112ff6f9f3";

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

  # Pinned LLVM 23.1.4 x86-64 Linux archive from upstream pins/clang.json (used offline by
  # `blaze warm-toolchain --offline` and native C build scripts).
  llvmTarball = fetchurl {
    url = "https://github.com/llvm/llvm-project/releases/download/llvmorg-23.1.4/LLVM-23.1.4-Linux-X64.tar.xz";
    hash = "sha256-JdgU/aUNX7AIS0K+CWBdixWV1J1eLgOjNF1+ES/2+fM=";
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
  ];

  # Keep upstream clang binaries unmodified so their SHA-256 matches pins/clang.json.
  dontStrip = true;

  postPatch = ''
    substituteInPlace pins/clang.json \
      --replace-fail '"x86_64-unknown-linux-gnu": null' '"x86_64-unknown-linux-gnu": "linux-host"'
  '';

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
    mkdir -p "$out/bin" "$out/share/blaze/toolchain" "$out/share/blaze/clang/${clangSha256}" "$TMPDIR/crate-cache"
    cp "${libcCrate}" "$TMPDIR/crate-cache/libc-0.2.191.crate"

    install -m 0755 target/release/blaze "$out/bin/blaze"
    install -m 0755 target/release/blaze-launcher "$out/bin/blaze-launcher"
    install -m 0755 target/release/blaze-fact-shim "$out/bin/blaze-fact-shim"

    pinned="$(tr -d '[:space:]' < crates/blaze-toolchain/PINNED)"
    ./target/release/toolchain_cut "{\"tree\": \".\", \"targets\": [\"aarch64-apple-darwin\", \"aarch64-unknown-linux-gnu\", \"x86_64-unknown-linux-gnu\", \"wasm64-blaze-wasip1\"], \"registry\": \"$TMPDIR/crate-cache\", \"sources\": \"\", \"shelf\": \"$out/share/blaze/toolchain\", \"write_pin\": false, \"check\": false, \"macro_side\": true, \"fetch\": false}"
    test -f "$out/share/blaze/toolchain/$pinned"

    # Extract only SHELF_MEMBERS_LINUX required by blaze_build_script::toolchain::shelf_members_for.
    tar -xJf "${llvmTarball}" -C "$out/share/blaze/clang/${clangSha256}" --strip-components=1 \
      LLVM-23.1.4-Linux-X64/bin/clang \
      LLVM-23.1.4-Linux-X64/bin/clang++ \
      LLVM-23.1.4-Linux-X64/bin/clang-23 \
      LLVM-23.1.4-Linux-X64/bin/lld \
      LLVM-23.1.4-Linux-X64/bin/llvm-ar \
      LLVM-23.1.4-Linux-X64/bin/llvm-nm \
      LLVM-23.1.4-Linux-X64/lib/clang
    runHook postInstall
  '';

  passthru = {
    inherit clangSha256;
  };

  meta = {
    description = "Blaze incremental Rust compiler, builder, runner, and tester";
    homepage = "https://github.com/indexable-inc/blaze";
    platforms = [ "x86_64-linux" ];
    mainProgram = "blaze";
  };
}
