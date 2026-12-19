# Pinned sentrux binary plus its matching release grammars and standard plugin
# configs (so sentrux never downloads unverified grammars at run time).
{ lib, stdenvNoCC, fetchurl, gnutar, autoPatchelfHook, gtk3, glib, gdk-pixbuf, cairo, pango, atk, openssl, stdenv, callPackage }:
let
  pins = (callPackage ./lib/mk-pinned.nix { }).pins;
  binPin = pins.sentrux;
  gramPin = pins."sentrux-grammars";
  binary = fetchurl {
    url = binPin.url;
    sha256 = binPin.sha256;
  };
  grammars = fetchurl {
    url = gramPin.url;
    sha256 = gramPin.sha256;
  };
in
stdenvNoCC.mkDerivation {
  pname = "sentrux";
  version = binPin.version;
  dontUnpack = true;
  nativeBuildInputs = [ gnutar autoPatchelfHook ];
  buildInputs = [ gtk3 glib gdk-pixbuf cairo pango atk openssl stdenv.cc.cc.lib ];
  installPhase = ''
    install -Dm755 ${binary} $out/bin/sentrux
    mkdir -p $out/share/sentrux/grammars
    tar -xzf ${grammars} -C $out/share/sentrux/grammars
  '';
  # sentrux looks for plugin.toml and queries/tags.scm beside each grammar.
  # The release tarball ships only the grammar libraries, so ask the pinned
  # binary for its embedded standard plugin configs after autoPatchelf.
  doInstallCheck = true;
  installCheckPhase = ''
    runHook preInstallCheck
    mkdir -p "$TMPDIR/.sentrux"
    touch "$TMPDIR/.sentrux/telemetry_opt_out"
    HOME=$TMPDIR SENTRUX_SKIP_GRAMMAR_DOWNLOAD=1 DO_NOT_TRACK=1 \
      $out/bin/sentrux plugin add-standard
    for grammar_dir in "$out"/share/sentrux/grammars/*; do
      [ -d "$grammar_dir" ] || continue
      lang=$(basename "$grammar_dir")
      plugin="$TMPDIR/.sentrux/plugins/$lang"
      install -Dm644 "$plugin/plugin.toml" "$grammar_dir/plugin.toml"
      install -Dm644 "$plugin/queries/tags.scm" "$grammar_dir/queries/tags.scm"
    done
    runHook postInstallCheck
  '';
  meta = {
    description = "Pinned sentrux architecture quality gate, grammars and plugins";
    mainProgram = "sentrux";
  };
}
