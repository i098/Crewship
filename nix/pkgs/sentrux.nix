# Pinned sentrux binary plus its matching release grammars and standard plugin
# configs (so sentrux never downloads unverified grammars at run time).
{ lib, fetchurl, gnutar, autoPatchelfHook, python3, gtk3, glib, gdk-pixbuf, cairo, pango, atk, openssl, stdenv, callPackage }:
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
  vlangPlat = if stdenv.hostPlatform.isAarch64 then "linux-aarch64" else "linux-x86_64";
  vlangRev = "7801a67d0583371265c2b50258ee3641c14dfdaf";
  vlangSrc = fetchurl {
    url = "https://github.com/vlang/v-analyzer/archive/${vlangRev}.tar.gz";
    sha256 = "e7af35afa13bacab7b862ebbaddc2598a39bc77c86065f83fc697944e2a53672";
  };
in
stdenv.mkDerivation {
  pname = "sentrux";
  version = binPin.version;
  dontUnpack = true;
  nativeBuildInputs = [ gnutar autoPatchelfHook python3 ];
  buildInputs = [ gtk3 glib gdk-pixbuf cairo pango atk openssl stdenv.cc.cc.lib ];
  installPhase = ''
    install -Dm755 ${binary} $out/bin/sentrux
    mkdir -p $out/share/sentrux/grammars
    tar -xzf ${grammars} -C $out/share/sentrux/grammars
    vlang_so="$out/share/sentrux/grammars/vlang/grammars/${vlangPlat}.so"
    if [ ! -f "$vlang_so" ]; then
      vlang_tmp="$TMPDIR/vlang-grammar"
      mkdir -p "$vlang_tmp"
      tar -xzf ${vlangSrc} -C "$vlang_tmp" --strip-components=1 "v-analyzer-${vlangRev}/tree_sitter_v"
      "$CC" -shared -fPIC -O2 -w -I "$vlang_tmp/tree_sitter_v/src" "$vlang_tmp/tree_sitter_v/src/parser.c" -o "$vlang_tmp/${vlangPlat}.so"
      install -Dm755 "$vlang_tmp/${vlangPlat}.so" "$vlang_so"
      touch "$TMPDIR/vlang-built"
    fi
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
    vlang_dir="$out/share/sentrux/grammars/vlang"
    vlang_so="$vlang_dir/grammars/${vlangPlat}.so"
    vlang_toml="$vlang_dir/plugin.toml"
    vlang_sha=$(sha256sum "$vlang_so" | cut -d' ' -f1)
    vlang_built=0
    if [ -f "$TMPDIR/vlang-built" ]; then
      vlang_built=1
    fi
    python3 - "$vlang_toml" "${vlangPlat}" "$vlang_sha" "${vlangRev}" "$vlang_built" <<'PY'
    import re
    import sys
    import tomllib
    from pathlib import Path

    toml_path = Path(sys.argv[1])
    plat, so_sha, rev, built = sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5] == "1"
    text = toml_path.read_text(encoding="utf-8")
    data = tomllib.loads(text)

    if built and "grammar" not in data:
        grammar_block = (
            "[grammar]\n"
            'source = "https://github.com/vlang/v-analyzer"\n'
            f'ref = "{rev}"\n'
            'symbol_name = "v"\n'
            "abi_version = 15\n\n"
        )
        text, count = re.subn(r"(?m)^(?=\[queries\][ \t]*$)", grammar_block, text, count=1)
        if count == 0:
            text = text.rstrip() + "\n\n" + grammar_block
        data = tomllib.loads(text)

    if built and plat not in data.get("checksums", {}):
        line = f'{plat} = "{so_sha}"\n'
        text, count = re.subn(r"(?m)^(\[checksums\][ \t]*\n)", r"\1" + line, text, count=1)
        if count == 0:
            text = text.rstrip() + "\n\n[checksums]\n" + line

    if "dot_is_module_separator" not in data.get("semantics", {}):
        line = "dot_is_module_separator = true\n"
        text, count = re.subn(r"(?m)^(\[semantics\][ \t]*\n)", r"\1" + line, text, count=1)
        if count == 0:
            text = text.rstrip() + "\n\n[semantics]\n" + line

    if "directory_is_package" not in data.get("semantics", {}).get("project", {}):
        line = "directory_is_package = true\n"
        text, count = re.subn(r"(?m)^(\[semantics\.project\][ \t]*\n)", r"\1" + line, text, count=1)
        if count == 0:
            text = text.rstrip() + "\n\n[semantics.project]\n" + line

    parsed = tomllib.loads(text)
    assert "grammar" in parsed
    if built:
        assert parsed["checksums"][plat] == so_sha
    assert "dot_is_module_separator" in parsed["semantics"]
    assert "directory_is_package" in parsed["semantics"]["project"]
    toml_path.write_text(text, encoding="utf-8")
    PY
    chmod 0444 "$vlang_toml"
    runHook postInstallCheck
  '';
  meta = {
    description = "Pinned sentrux architecture quality gate, grammars and plugins";
    mainProgram = "sentrux";
  };
}
