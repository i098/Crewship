{
  lib,
  pkgs,
  stdenv,
  stdenvNoCC,
  fetchurl,
  autoPatchelfHook,
  coreutils,
  zlib,
}:
let
  tools = (builtins.fromJSON (builtins.readFile ./pins.json)).tools;
  pin = tools.blaze;
  offlinePin = tools.blaze-offline;
  sourceVersion = "0.20261105.4";
  patchedBlaze =
    assert lib.assertMsg (pin.version == sourceVersion)
      "blaze ${pin.version} has no vendored patch set; the vendored source is ${sourceVersion}";
    assert lib.assertMsg (offlinePin.version == sourceVersion)
      "blaze-offline ${offlinePin.version} has no patched source; the vendored patch set is ${sourceVersion}";
    import ./blaze-x86_64-linux/blaze.nix { inherit pkgs; };

  toolchainDate = "2026-10-27";
  toolchainName = "nightly-${toolchainDate}-x86_64-unknown-linux-gnu";

  libraryTarball =
    assert lib.assertMsg (offlinePin ? library)
      "blaze-offline ${offlinePin.version} publishes no standard-library archive; package its native-compiler layout first";
    fetchurl { inherit (offlinePin.library) url sha256; };
  libraryDigest = lib.removeSuffix ".tar.xz" (lib.removePrefix "library-" offlinePin.library.asset);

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

  offlineBlaze = stdenv.mkDerivation {
    pname = "blaze-offline";
    version = sourceVersion;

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
      mkdir -p "$TMPDIR/stage" "$out/bin" "$out/libexec" "$out/share/blaze/toolchains/${toolchainName}"

      ln -s ${patchedBlaze}/bin/.blaze-wrapped "$out/libexec/blaze"
      ln -s ${patchedBlaze}/bin/blaze-engine "$out/libexec/blaze-engine"
      install -m 0755 ${../../blueprint/maintenance/blaze-output-lock} "$out/libexec/blaze-output-lock"
      install -m 0755 ${../../blueprint/maintenance/blaze-private-scope} "$out/libexec/blaze-private-scope"

      cat > "$out/bin/blaze" <<EOF
      #!${stdenv.shell}
      if [ -z "\''${BLAZE_HOME-}" ] && [ "\$EUID" != 0 ] && [ -O / ] && [ -w / ]; then
        export BLAZE_HOME=/blaze
      fi
      target_arg=
      want_target=
      for arg in "\$@"; do
        if [ -n "\$want_target" ]; then
          target_arg="\$arg"
          want_target=
          continue
        fi
        case "\$arg" in
          --target-dir) want_target=1 ;;
          --target-dir=*) target_arg="\''${arg#--target-dir=}" ;;
        esac
      done
      if [ -z "\$target_arg" ] && [ -z "\''${CARGO_TARGET_DIR:-}" ]; then
        blaze_root="\''${BLAZE_HOME:-\''${XDG_CACHE_HOME:-\$HOME/.cache}/blaze}"
        checkout="\$(git rev-parse --show-toplevel 2>/dev/null || pwd -P)"
        name="\$(printf '%s' "\$(${coreutils}/bin/basename "\$checkout")" | ${coreutils}/bin/tr -c 'A-Za-z0-9._-' '-')"
        hash="\$(printf '%s' "\$checkout" | ${coreutils}/bin/sha256sum | ${coreutils}/bin/cut -c1-32)"
        export CARGO_TARGET_DIR="\$blaze_root/build/\$name-\$hash"
      fi
      target="\''${target_arg:-\''${CARGO_TARGET_DIR:-}}"
      case "\''${1-}" in
        build | test | check | run | bench)
          if [ -n "\$target" ]; then
            exec "$out/libexec/blaze-private-scope" "\$1" "$out/libexec/blaze-output-lock" "\$target" "$out/libexec/blaze" "\$@"
          fi
          exec "$out/libexec/blaze-private-scope" "\$1" "$out/libexec/blaze" "\$@"
          ;;
        serve | stop)
          exec "$out/libexec/blaze-private-scope" "\$1" "$out/libexec/blaze" "\$@"
          ;;
      esac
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
  };
in
stdenvNoCC.mkDerivation {
  pname = "blaze";
  version = sourceVersion;

  dontUnpack = true;
  dontBuild = true;

  installPhase = ''
    runHook preInstall
    mkdir -p "$out/bin"
    ln -s ${patchedBlaze}/bin/.blaze-wrapped "$out/bin/blaze-bin"
    ln -s ${patchedBlaze}/bin/blaze "$out/bin/blaze"
    ln -s ${patchedBlaze}/bin/blaze-engine "$out/bin/blaze-engine"
    runHook postInstall
  '';

  passthru = {
    patched = patchedBlaze;
    offline = offlineBlaze;
  };

  meta = {
    description = "Patched Blaze release (${sourceVersion})";
    platforms = [ "x86_64-linux" ];
    mainProgram = "blaze-bin";
  };
}
