# Prebuilt Blaze 0.20261105.4 (x86-64 Linux) packaged with its pinned nightly-2026-10-27 Rust
# toolchain (laid out to match blaze-cargo/src/toolchain/own.rs) and standard-library source
# archive ($out/share/blaze/library) for offline execution on worker hosts until upstream ships
# a newer complete x86-64 Linux release (indexable-inc/blaze#3407, #3588).
{
  lib,
  stdenv,
  fetchurl,
  autoPatchelfHook,
  coreutils,
  zlib,
}:
let
  version = "0.20261105.4";
  toolchainDate = "2026-10-27";
  toolchainName = "nightly-${toolchainDate}-x86_64-unknown-linux-gnu";
  libraryDigest = "7583968753f8b40892d4906a9627af6870a73eb90525c9f0712cd843cc621691";

  blazeTarball = fetchurl {
    url = "https://github.com/indexable-inc/blaze/releases/download/v${version}/blaze-v${version}-x86_64-unknown-linux-gnu.tar.gz";
    hash = "sha256-qLjzs2tzl2cdOlvPc55eFAfllB7iNFqvXcKwho1E2OY=";
  };

  # Standard-library source archive compiled by Blaze 0.20261105.4 (blaze-cargo/src/toolchain/library.rs).
  libraryTarball = fetchurl {
    url = "https://github.com/indexable-inc/blaze/releases/download/v${version}/library-${libraryDigest}.tar.xz";
    hash = "sha256-QKE+DWbIr9uGrqs65snUdHfJ+pphefM5JKkMsv02yA8=";
  };

  # Pinned nightly-2026-10-27 Rust toolchain components and channel manifest checked by
  # blaze-cargo/src/toolchain/own.rs (whole() / complete()).
  channelManifest = fetchurl {
    url = "https://static.rust-lang.org/dist/${toolchainDate}/channel-rust-nightly.toml";
    hash = "sha256-NPPZvwRkCgguVhMQ8/JYhGOX9M9korz+vOqW6/GOJXI=";
  };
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
in
stdenv.mkDerivation {
  pname = "blaze-offline";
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
    mkdir -p "$TMPDIR/blaze" "$TMPDIR/stage" "$out/bin" "$out/libexec" "$out/share/blaze/toolchains/${toolchainName}"

    tar -xzf "${blazeTarball}" -C "$TMPDIR/blaze" --strip-components=1
    install -m 0755 "$TMPDIR/blaze/blaze" "$out/libexec/blaze"
    install -m 0755 "$TMPDIR/blaze/blaze-engine" "$out/libexec/blaze-engine"

    # Keep Blaze's per-checkout target directory under <root>/build/<name>-<sha256[:32]> so
    # FICLONE stays on the XFS cache even when ~/.cargo/config.toml sets a tmpfs target-dir,
    # parallel worktrees stay isolated, BLAZE_HOME is honored, and blaze cache gc collects them.
    cat > "$out/bin/blaze" <<EOF
    #!${stdenv.shell}
    if [ -z "\''${CARGO_TARGET_DIR:-}" ]; then
      blaze_root="\''${BLAZE_HOME:-\''${XDG_CACHE_HOME:-\$HOME/.cache}/blaze}"
      checkout="\$(git rev-parse --show-toplevel 2>/dev/null || pwd -P)"
      name="\$(printf '%s' "\$(${coreutils}/bin/basename "\$checkout")" | ${coreutils}/bin/tr -c 'A-Za-z0-9._-' '-')"
      hash="\$(printf '%s' "\$checkout" | ${coreutils}/bin/sha256sum | ${coreutils}/bin/cut -c1-32)"
      export CARGO_TARGET_DIR="\$blaze_root/build/\$name-\$hash"
    fi
    exec "$out/libexec/blaze" "\$@"
    EOF
    chmod 0755 "$out/bin/blaze"

    tar -xJf "${libraryTarball}" -C "$out/share/blaze"
    test -f "$out/share/blaze/library/DIGEST"

    tar -xJf "${rustcTarball}" -C "$TMPDIR/stage"
    tar -xJf "${cargoTarball}" -C "$TMPDIR/stage"
    tar -xJf "${rustStdTarball}" -C "$TMPDIR/stage"
    tar -xJf "${rustStdWasmTarball}" -C "$TMPDIR/stage"
    patchShebangs "$TMPDIR/stage"

    tc_out="$out/share/blaze/toolchains/${toolchainName}"
    "$TMPDIR/stage"/rustc-nightly-x86_64-unknown-linux-gnu/install.sh --prefix="$tc_out" --disable-ldconfig
    "$TMPDIR/stage"/cargo-nightly-x86_64-unknown-linux-gnu/install.sh --prefix="$tc_out" --disable-ldconfig
    "$TMPDIR/stage"/rust-std-nightly-x86_64-unknown-linux-gnu/install.sh --prefix="$tc_out" --disable-ldconfig
    "$TMPDIR/stage"/rust-std-nightly-wasm32-wasip1/install.sh --prefix="$tc_out" --disable-ldconfig

    # Write the channel manifest and rustup component names expected by blaze-cargo/src/toolchain/own.rs.
    install -m 0644 "${channelManifest}" "$tc_out/lib/rustlib/multirust-channel-manifest.toml"
    cat > "$tc_out/lib/rustlib/components" <<'EOF'
    rustc-x86_64-unknown-linux-gnu
    cargo-x86_64-unknown-linux-gnu
    rust-std-x86_64-unknown-linux-gnu
    rust-std-wasm32-wasip1
    EOF
    runHook postInstall
  '';

  passthru = {
    inherit toolchainName libraryDigest;
  };

  meta = {
    description = "Blaze incremental Rust compiler, builder, runner, and tester";
    homepage = "https://github.com/indexable-inc/blaze";
    platforms = [ "x86_64-linux" ];
    mainProgram = "blaze";
  };
}
